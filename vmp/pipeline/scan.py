"""Scan phase: discover media, read metadata in batches, and build dry-run plans."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from fractions import Fraction
from math import isfinite
from pathlib import Path

from ..core.discovery import discover_media, normalize_root
from ..core.i18n import tr
from ..core.logging_config import get_logger
from ..core.models import (
    AnalysisResult,
    AppSettings,
    MediaItem,
    MediaKind,
    MediaPlan,
    Phase,
    PlanStatus,
    RawMetadata,
)
from ..metadata import analyze_item, read_metadata_batch
from ..planner import build_plans, finish_optional_renames
from ..tools import probe_video
from .shared import (
    CancelCallback,
    ProgressCallback,
    ResultsCallback,
    _resolve_required_tool,
    emit,
    raise_if_cancelled,
)

LOGGER = get_logger(__name__)


def scan_and_plan(
    root: Path,
    settings: AppSettings,
    callback: ProgressCallback | None = None,
    results_callback: ResultsCallback | None = None,
    cancel_callback: CancelCallback | None = None,
) -> tuple[list[AnalysisResult], list[MediaPlan]]:
    """Discover files, read metadata, analyze timestamps, and build plans."""
    normalized_root = normalize_root(root)
    raise_if_cancelled(cancel_callback)
    LOGGER.info("Starting scan for %s", normalized_root)
    items = discover_media(normalized_root, recursive=settings.recursive)
    LOGGER.info("Discovered %s media files", len(items))
    emit(callback, Phase.DISCOVERY, len(items), len(items), f"Found {len(items)} media files.")
    return scan_items_and_plan(items, settings, callback, results_callback, cancel_callback)


def scan_items_and_plan(
    items: list[MediaItem],
    settings: AppSettings,
    callback: ProgressCallback | None = None,
    results_callback: ResultsCallback | None = None,
    cancel_callback: CancelCallback | None = None,
) -> tuple[list[AnalysisResult], list[MediaPlan]]:
    """Scan and plan an already-discovered, potentially multi-root item list."""
    raise_if_cancelled(cancel_callback)
    _resolve_required_tool("ExifTool", settings.tools.exiftool)
    if any(item.kind == MediaKind.VIDEO for item in items):
        _resolve_required_tool("FFprobe", settings.tools.ffprobe)
    results: list[AnalysisResult] = []
    total = len(items)
    chunk_size = max(1, min(200, int(settings.exiftool_read_batch_size)))
    parallel_batches = max(1, min(8, int(settings.exiftool_parallel_batches)))
    chunks = [items[start : start + chunk_size] for start in range(0, total, chunk_size)]
    plans: list[MediaPlan] = []
    reserved: set[Path] = set()

    def read_batch(chunk: list[MediaItem]) -> dict[Path, RawMetadata]:
        raise_if_cancelled(cancel_callback)
        return read_metadata_batch(chunk, settings.tools.exiftool)

    # map yields in discovery order even when later reads finish first. Reserve
    # each target once, so previews and the returned plan agree across batches.
    parallel = parallel_batches > 1 and len(chunks) > 1
    if chunks:
        emit(
            callback, Phase.METADATA_SCAN, 0, total,
            tr("ExifTool liest Metadaten in {count} Batches ({parallel} parallel)...").format(
                count=len(chunks), parallel=min(len(chunks), parallel_batches)
            ),
        )
    with ThreadPoolExecutor(max_workers=parallel_batches) if parallel else nullcontext() as pool:
        batches = pool.map(read_batch, chunks) if pool else map(read_batch, chunks)
        for chunk, records in zip(chunks, batches, strict=True):
            raise_if_cancelled(cancel_callback)
            batch = _analyze_metadata_chunk(chunk, records, settings, cancel_callback)
            results.extend(batch)
            plans.extend(build_plans(batch, settings, reserved=reserved))
            if results_callback is not None:
                results_callback(results.copy(), plans.copy())
            emit(callback, Phase.METADATA_SCAN, len(results), total, "Metadata scan in progress...")
    raise_if_cancelled(cancel_callback)
    finish_optional_renames(plans, settings, reserved)
    emit(callback, Phase.PLANNING, total, total, "Dry-run plan ready.")
    LOGGER.info("Item scan finished with %s results and %s plans", len(results), len(plans))
    return results, plans


def _analyze_metadata_chunk(
    chunk: list[MediaItem],
    raw_records: dict[Path, RawMetadata],
    settings: AppSettings,
    cancel_callback: CancelCallback | None,
) -> list[AnalysisResult]:
    """Analyze one metadata chunk while preserving discovery order."""
    results: list[AnalysisResult] = []
    for item in chunk:
        raise_if_cancelled(cancel_callback)
        raw = raw_records.get(item.path.resolve())
        if raw is None:
            results.append(_missing_metadata_result(item))
            continue
        result = analyze_item(item, raw, settings.metadata)
        if item.kind == MediaKind.VIDEO and (
            result.width is None
            or result.height is None
            or result.codec is None
            or result.fps is None
        ):
            _enrich_video_with_ffprobe(result, settings)
        results.append(result)
    return results



def _missing_metadata_result(item: MediaItem) -> AnalysisResult:
    """Create a skipped result when ExifTool returned no payload."""
    from ..core.models import Confidence, RawMetadata, ResolvedTimestamp

    return AnalysisResult(
        item=item,
        metadata=RawMetadata(source_file=str(item.path), tags={}),
        resolved=ResolvedTimestamp(None, None, None, Confidence.LOW, "", ["ExifTool returned no metadata."]),
        status=PlanStatus.SKIP,
        warnings=["ExifTool returned no metadata."],
    )



def _enrich_video_with_ffprobe(result: AnalysisResult, settings: AppSettings) -> None:
    """Fill missing video dimensions, codec, and frame rate from FFprobe."""
    try:
        payload = probe_video(result.item.path, settings)
    except Exception:  # noqa: BLE001
        return
    streams = payload.get("streams", [])
    if not isinstance(streams, list):
        return
    for stream in streams:
        if not isinstance(stream, dict) or stream.get("codec_type") != "video":
            continue
        if result.width is None:
            result.width = _safe_int(stream.get("width"))
        if result.height is None:
            result.height = _safe_int(stream.get("height"))
        if result.codec is None and stream.get("codec_name"):
            result.codec = str(stream["codec_name"])
        if result.fps is None:
            result.fps = _safe_frame_rate(
                stream.get("avg_frame_rate"),
                stream.get("r_frame_rate"),
            )
        return



def _safe_int(value: object) -> int | None:
    """Convert an object to int when possible."""
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def _safe_frame_rate(*values: object) -> float | None:
    """Return the first valid positive FFprobe frame-rate value.

    FFprobe normally reports rates as rational strings such as ``60000/1001``.
    Prefer the average rate supplied first, while allowing the raw stream rate
    as a fallback for payloads where ``avg_frame_rate`` is ``0/0`` or missing.
    """
    for value in values:
        if value in (None, ""):
            continue
        try:
            rate = float(Fraction(str(value)))
        except (ValueError, ZeroDivisionError):
            continue
        if rate > 0 and isfinite(rate):
            return rate
    return None


