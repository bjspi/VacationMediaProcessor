"""Background work of the main window; each worker runs once on its own ``QThread``."""

from __future__ import annotations

import copy
import threading
from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot

from ..core.discovery import discover_media
from ..core.i18n import tr
from ..core.logging_config import get_logger
from ..core.models import AppSettings, MediaItem, MediaPlan, Phase, PipelineProgress, PipelineReport, Place
from ..core.power import keep_awake
from ..gps.places import look_up_places
from ..gps.positions import Position
from ..gps.records import GpsAssignment, GpsRepairReport
from ..pipeline import apply_plans, maintain_jpegs, scan_files
from ..pipeline.gps_repair import apply_gps_assignments
from ..pipeline.shared import PipelineCancelled

LOGGER = get_logger(__name__)


class Worker(QObject):
    """Runs :meth:`_work` and reports how it ended.

    Every worker gets a copy of the settings, because the user may change them meanwhile.
    """

    progress = pyqtSignal(object)  # PipelineProgress
    finished = pyqtSignal(object)  # what _work returned
    failed = pyqtSignal(str)

    def __init__(self, settings: AppSettings) -> None:
        super().__init__()
        self._settings = copy.deepcopy(settings)
        self._cancelled = threading.Event()

    def cancel(self) -> None:
        """Ask the work to stop at the next point where that is safe."""
        self._cancelled.set()

    @pyqtSlot()
    def run(self) -> None:
        """Do the work and report the result or the error."""
        name = type(self).__name__
        LOGGER.info("%s started", name)
        try:
            with keep_awake():
                result = self._work()
        except PipelineCancelled as exc:
            LOGGER.info("%s was cancelled", name)
            self.failed.emit(str(exc))
            return
        except Exception as exc:
            LOGGER.exception("%s failed", name)
            self.failed.emit(str(exc))
            return
        LOGGER.info("%s finished", name)
        self.finished.emit(result)

    def _work(self) -> object:
        """Do the actual work."""
        raise NotImplementedError

    def _is_cancelled(self) -> bool:
        """Return whether the user aborted the run."""
        return self._cancelled.is_set()


class ScanWorker(Worker):
    """Finds the files in folders, reads their metadata and plans what to do with them."""

    filesFound = pyqtSignal(list)  # MediaItem, before the first one is read
    itemScanned = pyqtSignal(object)  # MediaPlan of one file, in the same order

    def __init__(self, folders: list[Path], known_paths: set[Path], settings: AppSettings) -> None:
        super().__init__(settings)
        self._folders = folders
        self._known_paths = known_paths

    def _work(self) -> list[MediaPlan]:
        """Scan all files that are not known yet."""
        items = self._find_files()
        self.filesFound.emit(items)
        return scan_files(items, self._settings, self.progress.emit, self.itemScanned.emit, self._is_cancelled)

    def _find_files(self) -> list[MediaItem]:
        """Return the new files. One folder may contain another, but every file counts once."""
        found = {
            item.path: item
            for folder in self._folders
            for item in discover_media(folder, recursive=self._settings.recursive)
        }
        return [item for path, item in found.items() if path not in self._known_paths]


class ApplyWorker(Worker):
    """Carries out a prepared plan."""

    itemUpdated = pyqtSignal(object)  # ApplyItemUpdate

    def __init__(self, root: Path, plans: list[MediaPlan], settings: AppSettings) -> None:
        super().__init__(settings)
        self._root = root
        self._plans = plans

    def _work(self) -> PipelineReport:
        """Process all files.

        The window changes its plans with every finished file, while the manifest at the end
        needs them as they were. Copying them here instead of in the constructor keeps the
        window responsive; nothing is changed before the first file is finished.
        """
        plans = copy.deepcopy(self._plans)
        return apply_plans(
            self._root, plans, self._settings, self.progress.emit, self.itemUpdated.emit, self._is_cancelled
        )


class JpegMaintenanceWorker(Worker):
    """Repairs orientation and embedded thumbnails of JPEG files."""

    def __init__(self, root: Path, settings: AppSettings) -> None:
        super().__init__(settings)
        self._root = root

    def _work(self) -> PipelineReport:
        """Repair all JPEG files of the folder."""
        return maintain_jpegs(self._root, self._settings, self.progress.emit, self._is_cancelled)


class GpsRepairWorker(Worker):
    """Writes the positions the user confirmed."""

    def __init__(self, assignments: list[GpsAssignment], settings: AppSettings, create_backups: bool) -> None:
        super().__init__(settings)
        self._assignments = assignments
        self._create_backups = create_backups

    def _work(self) -> GpsRepairReport:
        """Write all positions."""
        return apply_gps_assignments(
            self._assignments,
            self._settings,
            create_backups=self._create_backups,
            progress_callback=self.progress.emit,
            cancel_callback=self._is_cancelled,
        )


class PlaceWorker(Worker):
    """Finds out in which city and country files were taken."""

    unavailable = pyqtSignal()

    def __init__(self, positions: dict[Path, Position], settings: AppSettings) -> None:
        super().__init__(settings)
        self._positions = positions

    def _work(self) -> dict[Path, Place]:
        """Return the place of each file, as far as the service was available."""
        places = look_up_places(self._positions.values(), self._report, self._is_cancelled)
        if len(places) < len(set(self._positions.values())):
            self.unavailable.emit()
        return {path: places[position] for path, position in self._positions.items() if position in places}

    def _report(self, current: int, total: int) -> None:
        """Show which request is running."""
        message = tr("Ortsnamen werden abgefragt ({current}/{total}) …").format(current=current, total=total)
        self.progress.emit(PipelineProgress(Phase.PLACE_LOOKUP, current, total, message))
