"""Shared pipeline infrastructure: run ids, directories, progress, errors."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import TypeVar

from ..core.generated_dirs import backup_root, work_root
from ..core.logging_config import get_logger
from ..core.models import (
    ApplyItemUpdate,
    MediaPlan,
    Phase,
    PipelineProgress,
)
from ..core.processes import resolve_executable

ProgressCallback = Callable[[PipelineProgress], None]
ApplyItemCallback = Callable[[ApplyItemUpdate], None]
ScannedCallback = Callable[[MediaPlan], None]
CancelCallback = Callable[[], bool]
LOGGER = get_logger(__name__)

_Item = TypeVar("_Item")
_Result = TypeVar("_Result")


class PipelineError(RuntimeError):
    """Raised when the processing pipeline cannot continue safely."""


class PipelineCancelled(PipelineError):
    """Raised when the GUI requests a cooperative pipeline cancellation."""


class VideoNotSmallerError(PipelineError):
    """Raised when a transcode succeeded but the output is not smaller.

    This is a deliberate no-op, not a failure: the original is kept because the
    re-encode did not save space (``replace_if_larger`` off, file above the
    ``always_replace_below_mb`` threshold). Callers treat it as a skip-with-
    warning rather than an error so it does not inflate the error count.
    """


def make_run_id() -> str:
    """Create a sortable run identifier that does not collide within one second."""
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")


def raise_if_cancelled(callback: CancelCallback | None) -> None:
    """Abort at a safe pipeline boundary when cancellation was requested."""
    if callback is not None and callback():
        raise PipelineCancelled("Processing was cancelled.")


def work_dir(root: Path, run_id: str) -> Path:
    """Return the work directory for a run."""
    return work_root(root) / run_id


def backup_dir(root: Path, run_id: str) -> Path:
    """Return the backup directory for a run."""
    return backup_root(root) / run_id


def discard_working_copy(path: Path) -> None:
    """Delete an unpublished working copy; a leftover is harmless, so only log failures."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        LOGGER.warning("Could not remove working copy: %s", path, exc_info=True)


def remove_empty_work_dirs(root: Path, run_id: str) -> None:
    """Remove the empty folder tree a finished run leaves behind; files such as the run log stay."""
    run_folder = work_dir(root, run_id)
    subfolders = [Path(folder) for folder, _, _ in os.walk(run_folder, topdown=False)]
    for folder in (*subfolders, work_root(root)):
        try:
            folder.rmdir()
        except OSError:
            LOGGER.debug("Keeping work directory: %s", folder)


def run_in_pool(process: Callable[[_Item], _Result], items: Sequence[_Item], workers: int) -> Iterator[_Result]:
    """Process items in parallel and yield each result as soon as it is ready.

    Every item yields a result even after a cancellation, so files that were already
    published still reach the manifest. ``process`` must return quickly once cancelled.
    """
    if workers <= 1 or len(items) <= 1:
        yield from map(process, items)
        return
    with ThreadPoolExecutor(max_workers=min(workers, len(items))) as pool:
        for future in as_completed([pool.submit(process, item) for item in items]):
            yield future.result()


def emit(callback: ProgressCallback | None, phase: Phase, current: int, total: int, message: str) -> None:
    """Emit a progress event when a callback exists."""
    if callback:
        callback(PipelineProgress(phase=phase, current=current, total=total, message=message))


def resolve_required_tool(label: str, executable: str) -> str:
    """Resolve a required external executable or raise a friendly error."""
    LOGGER.info("Resolving required tool %s executable=%s", label, executable)
    resolved = resolve_executable(executable)
    if resolved is None:
        LOGGER.error("Required tool not found: %s executable=%s", label, executable)
        raise PipelineError(f"{label} was not found: {executable}")
    LOGGER.info("Resolved required tool %s -> %s", label, resolved)
    return resolved
