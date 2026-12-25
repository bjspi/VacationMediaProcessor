"""Looks up the names of places when file names contain them (main window mixin)."""

from __future__ import annotations

from pathlib import Path

from ...core.i18n import tr
from ...core.models import ApplyMode, PlanStatus
from ...metadata import gps_coordinates
from ...naming import names_place
from ...timestamps.correction import has_capture_time
from ..workers import PlaceWorker

_RENAMING_MODES = frozenset({ApplyMode.FULL_NORMALIZE, ApplyMode.RENAME_ONLY})


class PlaceFlowMixin:
    """Asks for missing names as soon as nothing else is running."""

    def _look_up_missing_places(self) -> None:
        """Start a lookup if the names of files need places nobody asked for yet."""
        settings = self.settings_model.metadata
        needs_places = settings.apply_mode in _RENAMING_MODES and names_place(settings.rename_format)
        if not needs_places or self._are_places_unavailable or self._has_running_work():
            return
        renames_done_files = settings.apply_mode == ApplyMode.RENAME_ONLY
        positions = {
            result.item.path: position
            for result in self.results
            if result.place is None
            and has_capture_time(result)
            and (renames_done_files or result.status != PlanStatus.DONE)
            and (position := gps_coordinates(result.metadata.tags)) is not None
        }
        if not positions:
            return
        self._set_busy(True)
        self.status_label.setText(tr("Ortsnamen werden abgefragt …"))
        worker = PlaceWorker(positions, self.settings_model)
        worker.unavailable.connect(self._stop_asking_for_places)
        worker.failed.connect(self._stop_asking_for_places)
        self._start_worker(worker, self._places_found)

    def _places_found(self, places: dict[Path, str]) -> None:
        """Plan the names again with the places that were found."""
        for result in self.results:
            result.place = places.get(result.item.path, result.place)
        self._set_busy(False)
        self._refresh_plans_from_results()
        if self._are_places_unavailable:
            self.status_label.setText(tr("Ortsnamen sind gerade nicht abrufbar. Die Dateinamen bleiben ohne Ort."))
            return
        self.status_label.setText(tr("Plan bereit: {count} Dateien.").format(count=len(self.results)))

    def _stop_asking_for_places(self) -> None:
        """Do without places until the next scan, instead of asking again after every change."""
        self._are_places_unavailable = True
