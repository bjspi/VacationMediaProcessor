"""JPG Fix: lossless EXIF rotation and fresh thumbnails for a whole folder."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..core.discovery import discover_media, normalize_root
from ..core.file_access import replacing
from ..core.file_ops import require_unchanged_source
from ..core.file_times import restore_file_times
from ..core.generated_dirs import manifest_dir
from ..core.i18n import tr
from ..core.logging_config import get_logger
from ..core.models import JPEG_EXTENSIONS, AppSettings, MediaItem, MediaKind, Phase, PipelineReport
from ..manifest import write_manifest
from ..tools import maintain_jpeg
from ..tools.validation import validate_media_output
from .apply_item import back_up_source
from .shared import (
    CancelCallback,
    PipelineCancelled,
    PipelineError,
    ProgressCallback,
    discard_working_copy,
    emit,
    make_run_id,
    raise_if_cancelled,
    remove_empty_work_dirs,
    resolve_required_tool,
    run_in_pool,
    work_dir,
)

LOGGER = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class _JpegOutcome:
    """Result of maintaining one JPEG."""

    source: Path
    changed: bool = False
    error: str = ""
    warning: str = ""


def maintain_jpegs(
    root: Path,
    settings: AppSettings,
    callback: ProgressCallback | None = None,
    cancel_callback: CancelCallback | None = None,
) -> PipelineReport:
    """Run the standalone JPEG thumbnail/orientation maintenance workflow."""
    normalized_root = normalize_root(root)
    raise_if_cancelled(cancel_callback)
    _require_tools(settings)
    items = [
        item for item in discover_media(normalized_root, recursive=settings.recursive) if item.suffix in JPEG_EXTENSIONS
    ]
    report = PipelineReport(run_id=make_run_id())
    LOGGER.info("JPEG maintenance run_id=%s root=%s items=%s", report.run_id, normalized_root, len(items))
    emit(
        callback, Phase.DISCOVERY, len(items), len(items), tr("{count} JPEG-Dateien gefunden.").format(count=len(items))
    )
    outcomes = run_in_pool(
        lambda item: _maintain_one(item, settings, report.run_id, cancel_callback),
        items,
        settings.images.parallel_workers,
    )
    try:
        for done, outcome in enumerate(outcomes, start=1):
            _record(report, outcome)
            message = tr("JPG Fix ({done}/{total}): {name}").format(
                done=done, total=len(items), name=outcome.source.name
            )
            emit(callback, Phase.JPEG_MAINTENANCE, done, len(items), message)
        report.cancelled = cancel_callback is not None and cancel_callback()
        emit(callback, Phase.MANIFEST, len(items), len(items), tr("Protokoll wird geschrieben..."))
        manifest_path = manifest_dir(normalized_root) / f"{report.run_id}_jpeg_maintenance.json"
        write_manifest(manifest_path, root=normalized_root, settings=settings, plans=[], report=report)
    finally:
        remove_empty_work_dirs(normalized_root, report.run_id)
    raise_if_cancelled(cancel_callback)
    return report


def _require_tools(settings: AppSettings) -> None:
    """Check that something is enabled and the tools for it are installed."""
    if not settings.images.jpeg_rotate_by_exif and not settings.images.jpeg_rebuild_exif_thumbnail:
        raise PipelineError("No JPEG maintenance option is enabled.")
    if settings.images.jpeg_rotate_by_exif:
        resolve_required_tool("NConvert", settings.tools.xnconvert)
    if settings.images.jpeg_rebuild_exif_thumbnail:
        resolve_required_tool("ExifTool", settings.tools.exiftool)


def _record(report: PipelineReport, outcome: _JpegOutcome) -> None:
    """Merge one outcome into the report."""
    if outcome.changed:
        report.changed += 1
    else:
        report.skipped += 1
    if outcome.error:
        report.errors.append(outcome.error)
    if outcome.warning:
        report.warnings.append(outcome.warning)


def _maintain_one(
    item: MediaItem, settings: AppSettings, run_id: str, cancel_callback: CancelCallback | None
) -> _JpegOutcome:
    """Fix one JPEG in a working copy and replace the original once it is validated."""
    source = item.path
    working_copy = work_dir(item.root, run_id) / item.relative_path
    try:
        raise_if_cancelled(cancel_callback)
        original = source.stat()
        upright = maintain_jpeg(source, working_copy, settings)
        validate_media_output(source, working_copy, settings, MediaKind.IMAGE)
        if not settings.skip_backup:
            back_up_source(source, item.root, run_id)
        restore_file_times(working_copy, original)
        with replacing(source):
            raise_if_cancelled(cancel_callback)
            require_unchanged_source(source, original)
            working_copy.replace(source)
    except PipelineCancelled:
        return _JpegOutcome(source)
    except Exception as exc:
        LOGGER.exception("JPEG maintenance item failed: %s", source)
        return _JpegOutcome(source, error=f"{item.display_path}: {exc}")
    finally:
        discard_working_copy(working_copy)
    warning = (
        "" if upright else f"{item.display_path}: not rotated, as that would lose picture data; EXIF orientation kept."
    )
    return _JpegOutcome(source, changed=True, warning=warning)
