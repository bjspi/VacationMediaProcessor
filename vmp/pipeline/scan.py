"""Scan phase: read metadata in batches and build dry-run plans."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

from ..core.i18n import tr
from ..core.logging_config import get_logger
from ..core.models import (
    AnalysisResult,
    AppSettings,
    Confidence,
    MediaItem,
    MediaKind,
    MediaPlan,
    Phase,
    PlanStatus,
    RawMetadata,
    ResolvedTimestamp,
)
from ..metadata import analyze_item, read_metadata_batch
from ..planner import ReservedNames, build_plans, finish_optional_renames
from ..tools.video import probe_video, transcodable_streams
from .shared import (
    CancelCallback,
    ProgressCallback,
    ScannedCallback,
    emit,
    raise_if_cancelled,
    resolve_required_tool,
)

LOGGER = get_logger(__name__)


def scan_files(
    items: list[MediaItem],
    settings: AppSettings,
    callback: ProgressCallback | None = None,
    scanned_callback: ScannedCallback | None = None,
    cancel_callback: CancelCallback | None = None,
) -> list[MediaPlan]:
    """Read the metadata of files from one or more folders and plan what to do with them.

    ``scanned_callback`` gets each plan as soon as its file was read, in the given order.
    """
    raise_if_cancelled(cancel_callback)
    resolve_required_tool("ExifTool", settings.tools.exiftool)
    if any(item.kind == MediaKind.VIDEO for item in items):
        resolve_required_tool("FFprobe", settings.tools.ffprobe)
    total = len(items)
    batch_size = settings.exiftool_read_batch_size
    batches = [items[start : start + batch_size] for start in range(0, total, batch_size)]
    emit(callback, Phase.METADATA_SCAN, 0, total, _read_message(len(batches), settings.exiftool_parallel_batches))

    plans: list[MediaPlan] = []
    # Targets are reserved once for all files, so previews and the final plan agree.
    reserved = ReservedNames()
    for batch, records in _read_batches(batches, settings, cancel_callback):
        for item in batch:
            raise_if_cancelled(cancel_callback)
            result = _analyze(item, records.get(item.path), settings)
            plans.extend(build_plans([result], settings, reserved=reserved))
            if scanned_callback is not None:
                scanned_callback(plans[-1])
        message = tr("Metadaten werden gelesen ({done}/{total})...").format(done=len(plans), total=total)
        emit(callback, Phase.METADATA_SCAN, len(plans), total, message)
    raise_if_cancelled(cancel_callback)
    finish_optional_renames(plans, settings, reserved)
    emit(callback, Phase.PLANNING, total, total, tr("Plan ist fertig."))
    LOGGER.info("Item scan finished with %s plans", len(plans))
    return plans


def _read_message(batch_count: int, parallel_batches: int) -> str:
    """Return the status text for the start of the metadata scan."""
    return tr("ExifTool liest Metadaten in {count} Batches ({parallel} parallel)...").format(
        count=batch_count, parallel=min(batch_count, parallel_batches)
    )


def _read_batches(
    batches: list[list[MediaItem]], settings: AppSettings, cancel_callback: CancelCallback | None
) -> Iterator[tuple[list[MediaItem], dict[Path, RawMetadata]]]:
    """Read batches in parallel, but yield them in discovery order."""

    def read(batch: list[MediaItem]) -> dict[Path, RawMetadata]:
        raise_if_cancelled(cancel_callback)
        return read_metadata_batch(batch, settings.tools.exiftool)

    with ThreadPoolExecutor(max_workers=settings.exiftool_parallel_batches) as pool:
        yield from zip(batches, pool.map(read, batches), strict=True)


def _analyze(item: MediaItem, metadata: RawMetadata | None, settings: AppSettings) -> AnalysisResult:
    """Interpret the metadata of one file; videos often need FFprobe for the technical part."""
    if metadata is None:
        return _missing_metadata_result(item)
    result = analyze_item(item, metadata, settings.metadata)
    if item.kind == MediaKind.VIDEO and None in (result.width, result.height, result.codec, result.fps):
        _enrich_video_with_ffprobe(result, settings)
    return result


def _missing_metadata_result(item: MediaItem) -> AnalysisResult:
    """Create a skipped result when ExifTool returned no payload."""
    warning = "ExifTool returned no metadata."
    return AnalysisResult(
        item=item,
        metadata=RawMetadata(source_file=str(item.path), tags={}),
        resolved=ResolvedTimestamp(None, None, None, Confidence.LOW, warnings=[warning]),
        status=PlanStatus.SKIP,
        warnings=[warning],
    )


def _enrich_video_with_ffprobe(result: AnalysisResult, settings: AppSettings) -> None:
    """Fill in what the tags did not say about the picture track."""
    try:
        streams = transcodable_streams(probe_video(result.item.path, settings))
    except Exception:
        # Size and frame rate only refine the plan; a broken clip fails when it is applied.
        LOGGER.warning("FFprobe could not read %s", result.item.path, exc_info=True)
        return
    video = next((stream for stream in streams if stream["codec_type"] == "video"), None)
    if video is None:
        return
    result.width = result.width or video.get("width")
    result.height = result.height or video.get("height")
    result.codec = result.codec or video.get("codec_name")
    result.fps = result.fps or _frame_rate(video.get("avg_frame_rate")) or _frame_rate(video.get("r_frame_rate"))


def _frame_rate(value: str | None) -> float | None:
    """Convert FFprobe's rational such as "60000/1001"; an unknown rate is "0/0"."""
    try:
        rate = float(Fraction(value or "0"))
    except (ValueError, ZeroDivisionError):
        return None
    return rate or None
