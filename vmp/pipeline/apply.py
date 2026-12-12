"""Apply phase: execute prepared media plans with backups and manifests."""

from __future__ import annotations

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from dataclasses import dataclass, field
from math import isfinite
from pathlib import Path
from threading import Lock

from ..core.discovery import discover_media, normalize_root
from ..core.file_ops import copy_no_replace, move_no_replace, require_unchanged_source
from ..core.i18n import tr
from ..core.logging_config import (
    add_run_file_handler,
    get_logger,
    remove_run_file_handler,
)
from ..core.models import (
    ActionKind,
    ApplyItemUpdate,
    ApplyMode,
    AppSettings,
    MediaItem,
    MediaKind,
    MediaPlan,
    Phase,
    PipelineReport,
    PlanStatus,
)
from ..manifest import write_before_after_manifests, write_manifest
from ..metadata import read_metadata_batch
from ..planner import (
    crf_for_video,
    effective_video_bucket,
    video_downscale_target,
    video_fps_limit,
)
from ..tools import (
    _set_windows_creation_time,
    convert_image,
    copy_all_metadata,
    embed_gdepth,
    maintain_jpeg,
    transcode_video,
    write_metadata,
)
from ..tools.validation import validate_media_output
from ..tools.video import video_duration
from .shared import (
    ApplyItemCallback,
    CancelCallback,
    PipelineCancelled,
    PipelineError,
    ProgressCallback,
    VideoNotSmallerError,
    _cleanup_empty_generated_dirs,
    _resolve_required_tool,
    backup_dir,
    emit,
    make_run_id,
    raise_if_cancelled,
    work_dir,
)

LOGGER = get_logger(__name__)


@dataclass(slots=True)
class _ApplyOutcome:
    """Result of processing one plan."""

    plan: MediaPlan
    source: Path
    final_path: Path | None = None
    backup_path: Path | None = None
    changed: bool = False
    skipped: bool = False
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    original_size: int | None = None
    current_size: int | None = None


def _record_outcome(report: PipelineReport, outcome: _ApplyOutcome) -> None:
    """Merge one apply outcome into the shared report."""
    # The worker owns a deep copy of the plans. Keep that copy pointed at what
    # actually exists so run/readback manifests never claim that a failed target
    # was created.
    if outcome.changed and outcome.final_path is not None:
        outcome.plan.final_path = outcome.final_path
    elif outcome.source.exists():
        outcome.plan.final_path = outcome.source
    else:
        outcome.plan.final_path = None
    if outcome.errors:
        report.errors.extend(outcome.errors)
    if outcome.warnings:
        report.warnings.extend(outcome.warnings)
    if outcome.changed:
        report.changed += 1
    else:
        report.skipped += 1


def _item_update_from_outcome(run_id: str, outcome: _ApplyOutcome) -> ApplyItemUpdate:
    """Build a GUI-safe per-file update from one apply outcome."""
    return ApplyItemUpdate(
        run_id=run_id,
        source_path=outcome.source,
        final_path=outcome.final_path,
        backup_path=outcome.backup_path,
        changed=outcome.changed,
        skipped=outcome.skipped,
        errors=outcome.errors.copy(),
        original_size=outcome.original_size,
        current_size=outcome.current_size,
    )


def _emit_item_update(callback: ApplyItemCallback | None, run_id: str, outcome: _ApplyOutcome) -> None:
    """Emit a per-file update when requested."""
    if callback is not None:
        callback(_item_update_from_outcome(run_id, outcome))


@dataclass(slots=True)
class _VideoProgress:
    """Track serial transcodes with constant memory per progress update."""

    total: float = 0.0
    completed: float = 0.0
    speed_sum: float = 0.0
    samples: int = 0

    def eta(self, elapsed: float, speed: str) -> str:
        try:
            rate = float(speed.removesuffix("x"))
        except ValueError:
            rate = 0.0
        if isfinite(rate) and rate > 0:
            self.speed_sum += rate
            self.samples += 1
        if not self.samples or not self.total:
            return ""
        remaining = max(0.0, self.total - elapsed)
        seconds = int(remaining * self.samples / self.speed_sum)
        hours, remainder = divmod(seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        prefix = f"{hours}h " if hours else ""
        return f" — ETA {prefix}{minutes}m {seconds}s"


def _publish_output(outcome: _ApplyOutcome, output: Path, final_path: Path, original: os.stat_result) -> None:
    """Replace our source or publish a new name before removing the source."""
    source = outcome.source
    require_unchanged_source(source, original)
    if final_path == source:
        output.replace(source)
        return
    move_no_replace(output, final_path)
    if not final_path.is_file():
        raise PipelineError(f"Expected final file was not created: {final_path}")
    try:
        # A move across volumes can take long enough for an external edit.
        require_unchanged_source(source, original)
        source.unlink()
    except OSError as exc:
        warning = f"Could not remove replaced original {source}: {exc}"
        LOGGER.warning(warning)
        outcome.warnings.append(warning)


def _write_and_validate(
    plan: MediaPlan,
    output: Path,
    settings: AppSettings,
    original: os.stat_result,
    cancel_callback: CancelCallback | None,
) -> None:
    """Validate the final media after all metadata edits, including depth."""
    source = plan.analysis.item.path
    raise_if_cancelled(cancel_callback)
    write_metadata(plan.analysis, output, settings)
    raise_if_cancelled(cancel_callback)
    if (
        settings.images.preserve_depth_as_gdepth
        and plan.analysis.has_depth
        and source.suffix.lower() in {".heic", ".heif"}
        and output.suffix.lower() in {".jpg", ".jpeg"}
    ):
        if not embed_gdepth(source, output, settings):
            raise PipelineError(f"Could not preserve the depth map; original kept: {source}")
        raise_if_cancelled(cancel_callback)
    validate_media_output(source, output, settings, plan.analysis.item.kind)
    if settings.metadata.apply_mode in {ApplyMode.SAMSUNG_CLEANUP, ApplyMode.GPS_CLEANUP}:
        os.utime(output, ns=(original.st_atime_ns, original.st_mtime_ns))
        if os.name == "nt":
            _set_windows_creation_time(output, getattr(original, "st_birthtime", original.st_ctime))
    raise_if_cancelled(cancel_callback)


def _apply_one_plan(
    plan: MediaPlan,
    settings: AppSettings,
    run_id: str,
    callback: ProgressCallback | None,
    index: int,
    total: int,
    video_state: _VideoProgress | None = None,
    backup_lock: Lock | None = None,
    cancel_callback: CancelCallback | None = None,
) -> _ApplyOutcome:
    """Apply one plan and capture the result without touching shared report state."""
    source = plan.analysis.item.path
    outcome = _ApplyOutcome(plan=plan, source=source)
    output = source
    staging_path: Path | None = None
    work = work_dir(plan.analysis.item.root, run_id)
    try:
        raise_if_cancelled(cancel_callback)
        item_root = normalize_root(plan.analysis.item.root)
        backup = backup_dir(item_root, run_id)
        source_stat = source.stat()
        outcome.original_size = source_stat.st_size
        LOGGER.info(
            "Apply item %s/%s source=%s final=%s actions=%s item_root=%s",
            index,
            total,
            source,
            plan.final_path,
            [action.kind.value for action in plan.actions if action.enabled],
            item_root,
        )
        final_path = plan.final_path
        if final_path is None:
            LOGGER.info("Apply item skipped because final_path is None: %s", source)
            outcome.skipped = True
            return outcome
        if settings.metadata.apply_mode == ApplyMode.RENAME_ONLY and final_path == source:
            outcome.skipped = True
            return outcome
        if final_path.parent != source.parent and not final_path.parent.resolve().is_relative_to(
            source.parent.resolve()
        ):
            raise PipelineError(f"Destination is outside the source folder: {final_path}")
        if settings.metadata.apply_mode in {ApplyMode.SAMSUNG_CLEANUP, ApplyMode.GPS_CLEANUP} and final_path != source:
            raise PipelineError(f"Cleanup cannot rename the source: {source}")
        if final_path != source and final_path.exists():
            # Planning is a snapshot. A file can appear at the chosen target
            # before Apply; reject it before metadata writes or conversions.
            raise PipelineError(f"Final path already exists, refusing to overwrite: {final_path}")
        if settings.metadata.apply_mode == ApplyMode.FULL_NORMALIZE:
            # Own the target before spawning a tool, even if it dies mid-write.
            relative = plan.analysis.item.relative_path
            target = work / relative.with_name(f"{relative.name}{final_path.suffix}")
            if os.path.lexists(target):
                raise PipelineError(f"Working file already exists: {target}")
            staging_path = target
            output = _produce_output(plan, target, settings, callback, index, total, video_state)
        raise_if_cancelled(cancel_callback)
        if settings.skip_backup:
            LOGGER.warning("Backup skipped by user setting for source=%s", source)
        else:
            with backup_lock or nullcontext():
                raise_if_cancelled(cancel_callback)
                outcome.backup_path = _backup_source(source, item_root, backup)
        raise_if_cancelled(cancel_callback)
        if settings.metadata.apply_mode == ApplyMode.RENAME_ONLY:
            # A same-folder rename preserves the file itself, including metadata
            # and filesystem dates; there is no new media output to validate.
            require_unchanged_source(source, source_stat)
            move_no_replace(source, final_path)
            outcome.final_path = final_path
            outcome.changed = True
            outcome.current_size = outcome.original_size
            return outcome
        if output == source:
            # Keep interrupted metadata writes off the original even without backups.
            relative = plan.analysis.item.relative_path
            staged = work / relative.with_name(f"{relative.name}.metadata{source.suffix}")
            copy_no_replace(source, staged)
            staging_path = staged
            output = staged
        else:
            LOGGER.info("Copying metadata source=%s output=%s", source, output)
            copy_all_metadata(source, output, settings, plan.analysis.item.kind)
        if video_state is None:
            emit(callback, Phase.METADATA_WRITE, index, total, f"Writing metadata: {source.name}")
        _write_and_validate(plan, output, settings, source_stat, cancel_callback)
        _publish_output(outcome, output, final_path, source_stat)
        outcome.final_path = final_path
        outcome.changed = True
        try:
            outcome.current_size = final_path.stat().st_size
        except OSError:
            outcome.current_size = None
        LOGGER.info("Apply item completed: %s", source)
        return outcome
    except PipelineCancelled:
        outcome.skipped = True
        return outcome
    except VideoNotSmallerError as exc:
        # Deliberate no-op: the re-encode did not save space, so the original is
        # kept. Count as a skip with a warning, not an error.
        LOGGER.info("Apply item kept original (not smaller): %s (%s)", source, exc)
        outcome.warnings.append(f"{source}: {exc}")
        outcome.skipped = True
        return outcome
    except Exception as exc:
        LOGGER.exception("Apply item failed: %s", source)
        outcome.errors.append(f"{source}: {exc}")
        outcome.skipped = True
        return outcome
    finally:
        if not outcome.changed and staging_path is not None:
            try:
                staging_path.unlink(missing_ok=True)
            except OSError:
                LOGGER.warning("Could not remove working copy: %s", staging_path, exc_info=True)


def _image_outcomes(
    plans: list[MediaPlan],
    settings: AppSettings,
    run_id: str,
    cancel_callback: CancelCallback | None,
) -> Iterator[_ApplyOutcome]:
    """Drain started jobs on cancellation so published files reach the manifest."""
    if not plans:
        return
    total = len(plans)
    workers = max(1, min(16, int(settings.images.parallel_workers), total))
    backup_lock = Lock()

    def process(index: int, plan: MediaPlan) -> _ApplyOutcome:
        return _apply_one_plan(
            plan,
            settings,
            run_id,
            None,
            index,
            total,
            backup_lock=backup_lock,
            cancel_callback=cancel_callback,
        )

    if workers == 1:
        for index, plan in enumerate(plans, start=1):
            raise_if_cancelled(cancel_callback)
            yield process(index, plan)
        return
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(process, i, plan) for i, plan in enumerate(plans, start=1)]
        for future in as_completed(futures):
            yield future.result()


def apply_plans(
    root: Path,
    plans: list[MediaPlan],
    settings: AppSettings,
    callback: ProgressCallback | None = None,
    item_callback: ApplyItemCallback | None = None,
    cancel_callback: CancelCallback | None = None,
) -> PipelineReport:
    """Apply enabled plans using backup and work directories.

    Each file is backed up under its own item root, so additive multi-folder
    sessions work correctly — files from a second folder get their backup in
    that folder's _VacationMediaProcessor_Backup tree, not the primary root's.
    Image plans are processed first with bounded parallelism; video plans are
    processed afterwards, strictly serially, and the manifest is written under
    the primary root.
    """
    normalized_root = normalize_root(root)
    raise_if_cancelled(cancel_callback)
    LOGGER.info("Apply requested for root=%s incoming_plans=%s", normalized_root, len(plans))
    _preflight_apply_tools(plans, settings)
    run_id = make_run_id()
    run_log_handler = add_run_file_handler(work_dir(normalized_root, run_id) / f"vmp_run_{run_id}.log")
    report = PipelineReport(run_id=run_id)
    manifest_dir = normalized_root / "_VacationMediaProcessor_Manifest"
    manifest_path = manifest_dir / f"{run_id}.json"
    item_roots: set[Path] = set()
    pending: dict[Path, MediaPlan] = {}

    def record(outcome: _ApplyOutcome) -> None:
        pending.pop(outcome.source)
        _record_outcome(report, outcome)
        _emit_item_update(item_callback, run_id, outcome)

    try:
        applicable = [plan for plan in plans if plan.analysis.status != PlanStatus.SKIP and plan.final_path is not None]
        item_roots = {normalize_root(plan.analysis.item.root) for plan in applicable}
        skipped = [plan for plan in plans if plan.analysis.status == PlanStatus.SKIP]
        LOGGER.info(
            "Apply run_id=%s applicable=%s skipped=%s primary_root=%s",
            run_id,
            len(applicable),
            len(skipped),
            normalized_root,
        )
        if settings.metadata.stop_on_conflict and skipped:
            LOGGER.error("Apply blocked: stop_on_conflict enabled and skipped=%s", len(skipped))
            raise PipelineError(
                f"Apply blocked because {len(skipped)} file(s) are unresolved and stop-on-conflict is enabled."
            )
        total = len(applicable)
        image_plans = [plan for plan in applicable if plan.analysis.item.kind == MediaKind.IMAGE]
        video_plans = [plan for plan in applicable if plan.analysis.item.kind == MediaKind.VIDEO]
        pending = {plan.analysis.item.path: plan for plan in applicable}
        if len(pending) != total:
            raise PipelineError("Cannot apply multiple plans to the same source.")

        outcomes = _image_outcomes(image_plans, settings, run_id, cancel_callback)
        for completed, outcome in enumerate(outcomes, start=1):
            record(outcome)
            emit(
                callback,
                Phase.IMAGE_CONVERSION,
                completed,
                len(image_plans),
                tr("Bilder werden verarbeitet ({done}/{total}): {name}").format(
                    done=completed, total=len(image_plans), name=outcome.source.name
                ),
            )
        raise_if_cancelled(cancel_callback)

        durations = []
        for plan in video_plans:
            raise_if_cancelled(cancel_callback)
            transcode = settings.metadata.apply_mode == ApplyMode.FULL_NORMALIZE and any(
                a.enabled and a.kind == ActionKind.VIDEO_TRANSCODE for a in plan.actions
            )
            durations.append(video_duration(plan.analysis.item.path, settings) if transcode and callback else 0.0)
        video_state = _VideoProgress(total=sum(durations))
        for index, plan in enumerate(video_plans, start=1):
            raise_if_cancelled(cancel_callback)
            outcome = _apply_one_plan(
                plan,
                settings,
                run_id,
                callback,
                index,
                len(video_plans),
                video_state,
                cancel_callback=cancel_callback,
            )
            # A rejected encode has also consumed its share of the run.
            video_state.completed += durations[index - 1]
            record(outcome)
            raise_if_cancelled(cancel_callback)

        emit(callback, Phase.MANIFEST, total, total, "Writing run manifest...")
        LOGGER.info("Writing apply manifest: %s", manifest_path)
        write_manifest(manifest_path, root=normalized_root, settings=settings, plans=plans, report=report)
        if settings.read_after_exif:
            try:
                after_items = [
                    MediaItem(
                        plan.final_path or plan.analysis.item.path,
                        plan.analysis.item.root,
                        plan.analysis.item.kind,
                    )
                    for plan in plans
                    if plan.final_path is not None
                ]
                # Chunked like the scan: one giant argv would blow the ~32k
                # Windows command-line limit on large runs.
                readback_chunk = max(1, min(200, int(settings.exiftool_read_batch_size)))
                after_records = {}
                for start in range(0, len(after_items), readback_chunk):
                    raise_if_cancelled(cancel_callback)
                    after_records.update(
                        read_metadata_batch(after_items[start : start + readback_chunk], settings.tools.exiftool)
                    )
                before_manifest_path = manifest_dir / f"{run_id}_before.json"
                after_manifest_path = manifest_dir / f"{run_id}_after.json"
                LOGGER.info(
                    "Writing post-apply before/after manifests: %s / %s", before_manifest_path, after_manifest_path
                )
                write_before_after_manifests(
                    before_manifest_path,
                    after_manifest_path,
                    root=normalized_root,
                    settings=settings,
                    plans=plans,
                    report=report,
                    after_metadata=after_records,
                )
            except PipelineCancelled:
                raise
            except Exception as exc:
                warning = f"Post-apply EXIF readback/before-after manifests failed: {exc}"
                LOGGER.exception(warning)
                report.warnings.append(warning)
                try:
                    write_manifest(manifest_path, root=normalized_root, settings=settings, plans=plans, report=report)
                except Exception:
                    LOGGER.exception("Could not update run manifest after post-apply readback failure.")
        LOGGER.info(
            "Apply completed run_id=%s changed=%s skipped=%s errors=%s",
            run_id,
            report.changed,
            report.skipped,
            len(report.errors),
        )
        return report
    except Exception as exc:
        # Keep recovery information on cancellation or a late orchestration error.
        report.cancelled = isinstance(exc, PipelineCancelled)
        if not report.cancelled:
            report.errors.append(str(exc))
        if report.cancelled or report.changed:
            report.skipped += len(pending)
            for source, plan in pending.items():
                plan.final_path = source if source.exists() else None
            try:
                write_manifest(manifest_path, root=normalized_root, settings=settings, plans=plans, report=report)
            except Exception:
                LOGGER.exception("Could not save partial apply manifest: %s", manifest_path)
        raise
    finally:
        remove_run_file_handler(run_log_handler)
        for item_root in item_roots:
            _cleanup_empty_generated_dirs(item_root, run_id)


def maintain_jpegs(
    root: Path,
    settings: AppSettings,
    callback: ProgressCallback | None = None,
    cancel_callback: CancelCallback | None = None,
) -> PipelineReport:
    """Run the standalone JPEG thumbnail/orientation maintenance workflow."""
    normalized_root = normalize_root(root)
    raise_if_cancelled(cancel_callback)
    LOGGER.info("JPEG maintenance requested for root=%s", normalized_root)
    _resolve_required_tool("NConvert", settings.tools.xnconvert)
    if not settings.images.jpeg_rotate_by_exif and not settings.images.jpeg_rebuild_exif_thumbnail:
        raise PipelineError("No JPEG maintenance option is enabled.")
    run_id = make_run_id()
    work = work_dir(normalized_root, run_id)
    backup = backup_dir(normalized_root, run_id)
    report = PipelineReport(run_id=run_id)
    items = [
        item
        for item in discover_media(normalized_root, recursive=settings.recursive)
        if item.kind == MediaKind.IMAGE and item.suffix in {".jpg", ".jpeg"}
    ]
    total = len(items)
    LOGGER.info("JPEG maintenance run_id=%s items=%s work=%s backup=%s", run_id, total, work, backup)
    emit(callback, Phase.DISCOVERY, total, total, f"Found {total} JPEG files.")
    for index, item in enumerate(items, start=1):
        raise_if_cancelled(cancel_callback)
        source = item.path
        target = work / item.relative_path
        try:
            LOGGER.info("JPEG maintenance item %s/%s source=%s target=%s", index, total, source, target)
            emit(callback, Phase.JPEG_MAINTENANCE, index - 1, total, f"Fixing JPEG: {source.name}")
            source_stat = source.stat()
            maintain_jpeg(source, target, settings)
            if not target.exists():
                raise PipelineError(f"NConvert did not create expected file: {target}")
            validate_media_output(source, target, settings, MediaKind.IMAGE)
            if settings.skip_backup:
                LOGGER.warning("Backup skipped by user setting for JPEG source=%s", source)
            else:
                _backup_source(source, normalize_root(item.root), backup)
            if cancel_callback is not None and cancel_callback():
                target.unlink(missing_ok=True)
                raise PipelineCancelled("Processing was cancelled.")
            require_unchanged_source(source, source_stat)
            target.replace(source)
            report.changed += 1
            LOGGER.info("JPEG maintenance item completed: %s", source)
            emit(callback, Phase.JPEG_MAINTENANCE, index, total, f"Fixed JPEG: {source.name}")
        except PipelineCancelled:
            raise
        except Exception as exc:
            LOGGER.exception("JPEG maintenance item failed: %s", source)
            report.errors.append(f"{source}: {exc}")
            report.skipped += 1
    manifest_path = normalized_root / "_VacationMediaProcessor_Manifest" / f"{run_id}_jpeg_maintenance.json"
    try:
        emit(callback, Phase.MANIFEST, total, total, "Writing JPEG maintenance manifest...")
        LOGGER.info("Writing JPEG maintenance manifest: %s", manifest_path)
        write_manifest(manifest_path, root=normalized_root, settings=settings, plans=[], report=report)
        LOGGER.info(
            "JPEG maintenance completed run_id=%s changed=%s skipped=%s errors=%s",
            run_id,
            report.changed,
            report.skipped,
            len(report.errors),
        )
        return report
    finally:
        _cleanup_empty_generated_dirs(normalized_root, run_id)


def _preflight_apply_tools(plans: list[MediaPlan], settings: AppSettings) -> None:
    """Validate external tools needed by an apply run."""
    LOGGER.info("Apply preflight started for plans=%s", len(plans))
    rename_only = settings.metadata.apply_mode == ApplyMode.RENAME_ONLY
    if not rename_only or settings.read_after_exif:
        _resolve_required_tool("ExifTool", settings.tools.exiftool)
    if rename_only:
        return
    action_kinds = {action.kind for plan in plans for action in plan.actions if action.enabled}
    LOGGER.info("Apply preflight action kinds=%s", sorted(action.value for action in action_kinds))
    if any(plan.analysis.item.kind == MediaKind.VIDEO and plan.final_path is not None for plan in plans):
        _resolve_required_tool("FFmpeg", settings.tools.ffmpeg)
        _resolve_required_tool("FFprobe", settings.tools.ffprobe)
    if ActionKind.IMAGE_CONVERT in action_kinds:
        _resolve_required_tool("XnConvert/NConvert", settings.tools.xnconvert)
    LOGGER.info("Apply preflight completed")


def _produce_output(
    plan: MediaPlan,
    temp_target: Path,
    settings: AppSettings,
    callback: ProgressCallback | None,
    index: int,
    total: int,
    video_state: _VideoProgress | None = None,
) -> Path:
    """Produce a transformed output file when the plan requires it."""
    source = plan.analysis.item.path
    action_kinds = {action.kind for action in plan.actions if action.enabled}
    if ActionKind.IMAGE_CONVERT in action_kinds:
        emit(callback, Phase.IMAGE_CONVERSION, index, total, f"Converting image: {source.name}")
        LOGGER.info("Producing image output source=%s target=%s", source, temp_target)
        convert_image(source, temp_target, settings)
        if not temp_target.exists():
            raise PipelineError(f"XnConvert did not create expected file: {temp_target}")
        LOGGER.info("Image output created target=%s size=%s", temp_target, temp_target.stat().st_size)
        return temp_target
    if ActionKind.VIDEO_TRANSCODE in action_kinds:
        LOGGER.info("Producing video output source=%s target=%s", source, temp_target)

        def _video_progress(current_sec: float, total_sec: float, speed: str) -> None:
            fraction = min(1.0, max(0.0, current_sec / total_sec)) if total_sec > 0 else 0.0
            eta = ""
            if video_state and video_state.total > 0:
                elapsed = video_state.completed + fraction * total_sec
                overall = min(1.0, elapsed / video_state.total)
                eta = video_state.eta(elapsed, speed)
            else:
                overall = (index - 1 + fraction) / total
            speed_text = f" @ {speed}" if speed else ""
            emit(
                callback,
                Phase.VIDEO_TRANSCODE,
                int(overall * 100),
                100,
                f"Video {index}/{total}: {source.name} {int(fraction * 100)}%{speed_text}{eta}",
            )

        crf = crf_for_video(plan.analysis, settings)
        downscale = video_downscale_target(plan.analysis, settings)
        fps_limit = video_fps_limit(plan.analysis, settings)
        bucket = effective_video_bucket(plan.analysis, settings)
        if settings.videos.audio_codec == "copy":
            audio_desc = "copy (original)"
        else:
            audio_desc = f"{settings.videos.audio_codec} {settings.videos.audio_bitrate}"
        LOGGER.info(
            "ACTION video=%s | Transcode HEVC/x265 | Bucket=%s | Downscale->FHD=%s | FPS-Limit=%s | CRF=%s | Preset=%s | Audio=%s",
            source.name,
            bucket,
            "ja" if downscale is not None else "nein",
            fps_limit if fps_limit is not None else "nein",
            crf,
            settings.videos.preset,
            audio_desc,
        )
        transcode_video(
            source,
            temp_target,
            crf,
            settings,
            downscale,
            _video_progress if callback else None,
            max_fps=fps_limit,
        )
        if not temp_target.exists():
            raise PipelineError(f"FFmpeg did not create expected file: {temp_target}")
        source_size = source.stat().st_size
        target_size = temp_target.stat().st_size
        threshold_bytes = settings.videos.always_replace_below_mb * 1024 * 1024
        is_small = source_size < threshold_bytes
        if not settings.videos.replace_if_larger and target_size > source_size and not is_small:
            raise VideoNotSmallerError("Encoded video is larger than the source; original kept.")
        if target_size > source_size and is_small:
            LOGGER.info(
                "Output larger than source but below threshold (%s MB < %s MB), keeping output",
                source_size // (1024 * 1024),
                settings.videos.always_replace_below_mb,
            )
        LOGGER.info("Video output created target=%s size=%s", temp_target, target_size)
        return temp_target
    LOGGER.info("No conversion/transcode needed, using source as output: %s", source)
    return source


def _backup_source(source: Path, root: Path, backup: Path) -> Path:
    """Copy an original source file into the run backup tree."""
    relative = source.relative_to(root)
    target = backup / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        index = 2
        while True:
            candidate = target.with_name(f"{target.stem}-{index}{target.suffix}")
            if not candidate.exists():
                target = candidate
                break
            index += 1
    LOGGER.info("Backing up source %s -> %s", source, target)
    copy_no_replace(source, target)
    return target
