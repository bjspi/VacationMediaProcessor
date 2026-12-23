"""Apply phase: run all planned items and record them in the run manifests."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from ..core.discovery import normalize_root
from ..core.generated_dirs import manifest_dir
from ..core.i18n import tr
from ..core.logging_config import add_run_file_handler, get_logger, remove_run_file_handler
from ..core.models import (
    ActionKind,
    ApplyMode,
    AppSettings,
    MediaItem,
    MediaKind,
    MediaPlan,
    Phase,
    PipelineReport,
    PlanStatus,
    RawMetadata,
)
from ..manifest import write_before_after_manifests, write_manifest
from ..metadata import read_metadata_batch
from ..tools.video import video_duration
from .apply_item import ApplyOutcome, ApplyRun, apply_one_plan
from .encode import VideoRunProgress
from .shared import (
    ApplyItemCallback,
    CancelCallback,
    PipelineCancelled,
    PipelineError,
    ProgressCallback,
    emit,
    make_run_id,
    raise_if_cancelled,
    remove_empty_work_dirs,
    resolve_required_tool,
    run_in_pool,
    work_dir,
)

LOGGER = get_logger(__name__)


def apply_plans(
    root: Path,
    plans: list[MediaPlan],
    settings: AppSettings,
    callback: ProgressCallback | None = None,
    item_callback: ApplyItemCallback | None = None,
    cancel_callback: CancelCallback | None = None,
) -> PipelineReport:
    """Apply enabled plans using backup and work directories.

    Each file is backed up under its own item root, so additive multi-folder sessions
    work correctly: files from a second folder get their backup in that folder's backup
    tree, not the primary root's. Images are processed first with bounded parallelism,
    then videos strictly one by one. The manifest is written under the primary root.
    """
    normalized_root = normalize_root(root)
    raise_if_cancelled(cancel_callback)
    LOGGER.info("Apply requested for root=%s plans=%s", normalized_root, len(plans))
    _preflight_apply_tools(plans, settings)
    run = ApplyRun(make_run_id(), settings, cancel_callback)
    job = _ApplyJob(normalized_root, run, plans, callback, item_callback)
    run_log_handler = add_run_file_handler(work_dir(normalized_root, run.run_id) / f"vmp_run_{run.run_id}.log")
    try:
        job.execute()
        return job.report
    except Exception as exc:
        job.save_partial_manifest(exc)
        raise
    finally:
        remove_run_file_handler(run_log_handler)
        for item_root in {plan.analysis.item.root for plan in plans}:
            remove_empty_work_dirs(item_root, run.run_id)


@dataclass(slots=True)
class _ApplyJob:
    """One apply run together with its report and the plans still to do."""

    root: Path
    run: ApplyRun
    plans: list[MediaPlan]
    callback: ProgressCallback | None
    item_callback: ApplyItemCallback | None
    report: PipelineReport = field(init=False)
    pending: dict[Path, MediaPlan] = field(init=False, default_factory=dict)

    def __post_init__(self) -> None:
        self.report = PipelineReport(run_id=self.run.run_id)

    def execute(self) -> None:
        """Process every applicable plan and write the manifests."""
        applicable = self._applicable_plans()
        self.pending = {plan.analysis.item.path: plan for plan in applicable}
        if len(self.pending) != len(applicable):
            raise PipelineError("Cannot apply multiple plans to the same source.")
        self._apply_images([plan for plan in applicable if plan.analysis.item.kind == MediaKind.IMAGE])
        self.run.raise_if_cancelled()
        self._apply_videos([plan for plan in applicable if plan.analysis.item.kind == MediaKind.VIDEO])
        emit(self.callback, Phase.MANIFEST, len(applicable), len(applicable), tr("Protokoll wird geschrieben..."))
        self._write_manifest()
        if self.run.settings.read_after_exif:
            self._write_readback_manifests()
        LOGGER.info(
            "Apply completed run_id=%s changed=%s skipped=%s errors=%s",
            self.run.run_id,
            self.report.changed,
            self.report.skipped,
            len(self.report.errors),
        )

    def _applicable_plans(self) -> list[MediaPlan]:
        """Return the plans with a usable target; unresolved files may block the run."""
        unresolved = sum(plan.analysis.status == PlanStatus.SKIP for plan in self.plans)
        if unresolved and self.run.settings.metadata.stop_on_conflict:
            raise PipelineError(
                f"Apply blocked because {unresolved} file(s) are unresolved and stop-on-conflict is enabled."
            )
        return [plan for plan in self.plans if plan.analysis.status != PlanStatus.SKIP and plan.final_path is not None]

    def _apply_images(self, plans: list[MediaPlan]) -> None:
        """Process images in parallel."""
        outcomes: Iterator[ApplyOutcome] = run_in_pool(
            lambda plan: apply_one_plan(plan, self.run), plans, self.run.settings.images.parallel_workers
        )
        for done, outcome in enumerate(outcomes, start=1):
            self._record(outcome)
            message = tr("Bilder werden verarbeitet ({done}/{total}): {name}").format(
                done=done, total=len(plans), name=outcome.source.name
            )
            emit(self.callback, Phase.IMAGE_CONVERSION, done, len(plans), message)

    def _apply_videos(self, plans: list[MediaPlan]) -> None:
        """Process videos one by one; x265 already uses every CPU core."""
        progress = None
        if self.callback is not None:
            progress = VideoRunProgress(self.callback, [self._transcode_seconds(plan) for plan in plans])
        for index, plan in enumerate(plans):
            self.run.raise_if_cancelled()
            reporter = progress.reporter(index, plan.analysis.item.path.name) if progress is not None else None
            self._record(apply_one_plan(plan, self.run, reporter))
        self.run.raise_if_cancelled()

    def _transcode_seconds(self, plan: MediaPlan) -> float:
        """Return how much video this plan has to encode."""
        self.run.raise_if_cancelled()
        transcodes = any(action.enabled and action.kind == ActionKind.VIDEO_TRANSCODE for action in plan.actions)
        return video_duration(plan.analysis.item.path, self.run.settings) if transcodes else 0.0

    def _record(self, outcome: ApplyOutcome) -> None:
        """Merge one outcome into the report and pass it on to the GUI."""
        del self.pending[outcome.source]
        # Point the plan at what really exists, so that no manifest claims a target
        # that a failed item never created.
        existing_source = outcome.source if outcome.source.exists() else None
        outcome.plan.final_path = outcome.final_path if outcome.changed else existing_source
        self.report.errors.extend(outcome.errors)
        self.report.warnings.extend(outcome.warnings)
        if outcome.changed:
            self.report.changed += 1
        else:
            self.report.skipped += 1
        if self.item_callback is not None:
            self.item_callback(outcome.as_item_update(self.run.run_id))

    def _write_manifest(self) -> None:
        """Write the run manifest under the primary root."""
        path = manifest_dir(self.root) / f"{self.run.run_id}.json"
        LOGGER.info("Writing apply manifest: %s", path)
        write_manifest(path, root=self.root, settings=self.run.settings, plans=self.plans, report=self.report)

    def _write_readback_manifests(self) -> None:
        """Read all results back and store comparable before/after metadata.

        The files are already published at this point, so a failing readback is a warning.
        """
        folder = manifest_dir(self.root)
        try:
            write_before_after_manifests(
                folder / f"{self.run.run_id}_before.json",
                folder / f"{self.run.run_id}_after.json",
                root=self.root,
                settings=self.run.settings,
                plans=self.plans,
                report=self.report,
                after_metadata=self._read_back(),
            )
        except PipelineCancelled:
            raise
        except Exception as exc:
            warning = f"Post-apply EXIF readback/before-after manifests failed: {exc}"
            LOGGER.exception(warning)
            self.report.warnings.append(warning)
            self._write_manifest()

    def _read_back(self) -> dict[Path, RawMetadata]:
        """Read the current metadata of all files, in batches so that Abort stays responsive."""
        items = [
            MediaItem(plan.final_path, plan.analysis.item.root, plan.analysis.item.kind)
            for plan in self.plans
            if plan.final_path is not None
        ]
        batch_size = self.run.settings.exiftool_read_batch_size
        records: dict[Path, RawMetadata] = {}
        for start in range(0, len(items), batch_size):
            self.run.raise_if_cancelled()
            records.update(read_metadata_batch(items[start : start + batch_size], self.run.settings.tools.exiftool))
        return records

    def save_partial_manifest(self, cause: Exception) -> None:
        """Keep recovery information when the run is cancelled or breaks off."""
        self.report.cancelled = isinstance(cause, PipelineCancelled)
        if not self.report.cancelled:
            self.report.errors.append(str(cause))
            if not self.report.changed:
                return
        self.report.skipped += len(self.pending)
        for source, plan in self.pending.items():
            plan.final_path = source if source.exists() else None
        try:
            self._write_manifest()
        except Exception:
            LOGGER.exception("Could not save partial apply manifest for run %s", self.run.run_id)


def _preflight_apply_tools(plans: list[MediaPlan], settings: AppSettings) -> None:
    """Fail before the first file when an external tool of this run is missing."""
    rename_only = settings.metadata.apply_mode == ApplyMode.RENAME_ONLY
    if not rename_only or settings.read_after_exif:
        resolve_required_tool("ExifTool", settings.tools.exiftool)
    if rename_only:
        return
    if any(plan.analysis.item.kind == MediaKind.VIDEO and plan.final_path is not None for plan in plans):
        resolve_required_tool("FFmpeg", settings.tools.ffmpeg)
        resolve_required_tool("FFprobe", settings.tools.ffprobe)
    if any(action.enabled and action.kind == ActionKind.IMAGE_CONVERT for plan in plans for action in plan.actions):
        resolve_required_tool("XnConvert/NConvert", settings.tools.xnconvert)
