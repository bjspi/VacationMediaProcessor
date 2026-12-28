"""Process one planned file: convert, back up, write metadata, validate, publish.

The original is only replaced once a complete and validated working copy exists.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock

from ..core.file_access import replacing
from ..core.file_ops import copy_no_replace, move_no_replace, require_unchanged_since_scan, require_unchanged_source
from ..core.file_times import restore_file_times, set_file_times
from ..core.logging_config import get_logger
from ..core.models import (
    HEIF_EXTENSIONS,
    JPEG_EXTENSIONS,
    ApplyItemUpdate,
    ApplyMode,
    AppSettings,
    MediaPlan,
)
from ..metadata.place import place_to_write
from ..tools import embed_gdepth, write_metadata
from ..tools.validation import validate_media_output
from ..tools.video import TranscodeProgress
from .encode import encode_media
from .shared import (
    CancelCallback,
    PipelineCancelled,
    PipelineError,
    VideoNotSmallerError,
    backup_dir,
    discard_working_copy,
    raise_if_cancelled,
    work_dir,
)

LOGGER = get_logger(__name__)

_CLEANUP_MODES = frozenset({ApplyMode.SAMSUNG_CLEANUP, ApplyMode.GPS_CLEANUP})


@dataclass(frozen=True, slots=True)
class ApplyRun:
    """What all items of one apply run share."""

    run_id: str
    settings: AppSettings
    cancel_callback: CancelCallback | None = None
    # Encoding runs in parallel, full-size backup copies one at a time.
    backup_lock: Lock = field(default_factory=Lock)

    @property
    def mode(self) -> ApplyMode:
        """Return the workflow of this run."""
        return self.settings.metadata.apply_mode

    def raise_if_cancelled(self) -> None:
        """Stop at a safe boundary once the user aborted."""
        raise_if_cancelled(self.cancel_callback)


@dataclass(slots=True)
class ApplyOutcome:
    """Result of processing one plan."""

    plan: MediaPlan
    source: Path
    final_path: Path | None = None
    backup_path: Path | None = None
    changed: bool = False
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    original_size: int | None = None
    current_size: int | None = None
    current_modified_ns: int = 0

    def as_item_update(self, run_id: str) -> ApplyItemUpdate:
        """Return a copy that is safe to hand to the GUI thread."""
        return ApplyItemUpdate(
            run_id=run_id,
            source_path=self.source,
            final_path=self.final_path,
            backup_path=self.backup_path,
            changed=self.changed,
            errors=self.errors.copy(),
            original_size=self.original_size,
            current_size=self.current_size,
            current_modified_ns=self.current_modified_ns,
        )


def apply_one_plan(plan: MediaPlan, run: ApplyRun, progress: TranscodeProgress | None = None) -> ApplyOutcome:
    """Apply one plan. Failures are returned in the outcome so one file cannot stop the run."""
    source = plan.analysis.item.path
    name = plan.analysis.item.display_path
    outcome = ApplyOutcome(plan=plan, source=source)
    LOGGER.info(
        "Apply item source=%s final=%s actions=%s",
        source,
        plan.final_path,
        [action.kind.value for action in plan.actions if action.enabled],
    )
    try:
        run.raise_if_cancelled()
        _process(outcome, run, progress)
    except PipelineCancelled:
        LOGGER.info("Apply item cancelled: %s", source)
    except VideoNotSmallerError as exc:
        LOGGER.info("Apply item kept original: %s (%s)", source, exc)
        outcome.warnings.append(f"{name}: {exc}")
    except Exception as exc:
        LOGGER.exception("Apply item failed: %s", source)
        outcome.errors.append(f"{name}: {exc}")
    return outcome


def _process(outcome: ApplyOutcome, run: ApplyRun, progress: TranscodeProgress | None) -> None:
    """Take one item from its original to the published result."""
    source = outcome.source
    final_path = outcome.plan.final_path
    original = source.stat()
    outcome.original_size = original.st_size
    if final_path is None or (run.mode == ApplyMode.RENAME_ONLY and final_path == source):
        return
    require_unchanged_since_scan(outcome.plan.analysis.item, original)
    _check_destination(source, final_path, run.mode)
    if run.mode == ApplyMode.RENAME_ONLY:
        # A rename keeps contents, metadata and dates, so there is nothing to validate.
        _back_up(outcome, run)
        with replacing(source):
            run.raise_if_cancelled()
            require_unchanged_source(source, original)
            move_no_replace(source, final_path)
    else:
        final_path = _rewrite_or_keep_encoding(outcome, final_path, original, run, progress)
    outcome.final_path = final_path
    outcome.changed = True
    current = final_path.stat()
    outcome.current_size, outcome.current_modified_ns = current.st_size, current.st_mtime_ns
    LOGGER.info("Apply item completed: %s", source)


def _check_destination(source: Path, final_path: Path, mode: ApplyMode) -> None:
    """Refuse targets the plan must never produce, before any tool runs."""
    if final_path == source:
        return
    if mode in _CLEANUP_MODES:
        raise PipelineError(f"Cleanup cannot rename the source: {source}")
    if final_path.parent != source.parent and not final_path.parent.resolve().is_relative_to(source.parent.resolve()):
        raise PipelineError(f"Destination is outside the source folder: {final_path}")
    if final_path.exists():
        # Planning is a snapshot; the file may have appeared since.
        raise PipelineError(f"Final path already exists, refusing to overwrite: {final_path}")


def _rewrite_or_keep_encoding(
    outcome: ApplyOutcome,
    final_path: Path,
    original: os.stat_result,
    run: ApplyRun,
    progress: TranscodeProgress | None,
) -> Path:
    """Process one file; returns where the result is.

    A video that would only get larger stays as it is. A corrected time or a place still has
    to get into it, so such a file is written once more without encoding it.
    """
    try:
        _rewrite(outcome, final_path, original, run, progress)
    except VideoNotSmallerError as exc:
        analysis = outcome.plan.analysis
        if not analysis.has_corrected_time and place_to_write(analysis, run.settings.metadata) is None:
            raise
        LOGGER.info("Apply item keeps its encoding: %s (%s)", outcome.source, exc)
        outcome.warnings.append(f"{analysis.item.display_path}: {exc}")
    else:
        return final_path
    final_path = final_path.with_suffix(analysis.item.suffix)
    _check_destination(outcome.source, final_path, run.mode)
    _rewrite(outcome, final_path, original, run, progress, may_encode=False)
    return final_path


def _rewrite(
    outcome: ApplyOutcome,
    final_path: Path,
    original: os.stat_result,
    run: ApplyRun,
    progress: TranscodeProgress | None,
    *,
    may_encode: bool = True,
) -> None:
    """Build the result as a working copy and publish it once it is validated."""
    plan = outcome.plan
    relative = plan.analysis.item.relative_path
    working_copy = work_dir(plan.analysis.item.root, run.run_id) / relative.with_name(
        f"{relative.name}{final_path.suffix}"
    )
    if os.path.lexists(working_copy):
        raise PipelineError(f"Working file already exists: {working_copy}")
    published = False
    try:
        encoded = (
            may_encode
            and run.mode == ApplyMode.FULL_NORMALIZE
            and encode_media(plan, working_copy, run.settings, progress)
        )
        run.raise_if_cancelled()
        _back_up(outcome, run)
        run.raise_if_cancelled()
        if not encoded:
            copy_no_replace(outcome.source, working_copy)
        write_metadata(plan.analysis, working_copy, run.settings, copy_from=outcome.source if encoded else None)
        run.raise_if_cancelled()
        _preserve_depth(plan, working_copy, run.settings)
        validate_media_output(outcome.source, working_copy, run.settings, plan.analysis.item.kind)
        _set_file_dates(plan, working_copy, original, run.settings)
        with replacing(outcome.source):
            run.raise_if_cancelled()
            _publish(outcome, working_copy, final_path, original)
        published = True
    finally:
        if not published:
            discard_working_copy(working_copy)


def _preserve_depth(plan: MediaPlan, output: Path, settings: AppSettings) -> None:
    """Carry an iPhone depth map over to the JPEG when the user asked for it."""
    source = plan.analysis.item.path
    is_heif_to_jpeg = source.suffix.lower() in HEIF_EXTENSIONS and output.suffix.lower() in JPEG_EXTENSIONS
    if not (settings.images.preserve_depth_as_gdepth and plan.analysis.has_depth and is_heif_to_jpeg):
        return
    if not embed_gdepth(source, output, settings):
        raise PipelineError(f"Could not preserve the depth map; original kept: {source}")


def _set_file_dates(plan: MediaPlan, output: Path, original: os.stat_result, settings: AppSettings) -> None:
    """Date the result with its capture time, or like the original when that is unknown or not wanted."""
    resolved = plan.analysis.resolved
    has_capture_time = resolved.local_dt is not None and not resolved.local_date_only
    is_wanted = settings.metadata.apply_mode == ApplyMode.FULL_NORMALIZE and settings.metadata.set_filesystem_dates
    if has_capture_time and is_wanted:
        # Naive on purpose: the file manager should show the capture wall-clock time.
        set_file_times(output, resolved.local_dt.timestamp())
    else:
        restore_file_times(output, original)


def _back_up(outcome: ApplyOutcome, run: ApplyRun) -> None:
    """Copy the original into the backup folder of its own root, unless disabled."""
    if run.settings.skip_backup:
        LOGGER.warning("Backup skipped by user setting for source=%s", outcome.source)
        return
    with run.backup_lock:
        run.raise_if_cancelled()
        outcome.backup_path = back_up_source(outcome.source, outcome.plan.analysis.item.root, run.run_id)


def back_up_source(source: Path, root: Path, run_id: str) -> Path:
    """Copy an original into the backup tree of a run and return the copy's path."""
    target = backup_dir(root, run_id) / source.relative_to(root)
    LOGGER.info("Backing up source %s -> %s", source, target)
    copy_no_replace(source, target)
    return target


def _publish(outcome: ApplyOutcome, output: Path, final_path: Path, original: os.stat_result) -> None:
    """Replace the source, or publish under the new name before removing the source."""
    source = outcome.source
    require_unchanged_source(source, original)
    if final_path == source:
        output.replace(source)
        return
    move_no_replace(output, final_path)
    try:
        # A move across volumes can take long enough for an external edit.
        require_unchanged_source(source, original)
        source.unlink()
    except OSError as exc:
        warning = f"Could not remove replaced original {source}: {exc}"
        LOGGER.warning(warning)
        outcome.warnings.append(warning)
