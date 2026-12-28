"""Looks up places when they go into the files or their names (main window mixin)."""

from __future__ import annotations

from pathlib import Path

from ...core.i18n import tr
from ...core.models import AnalysisResult, ApplyMode, MetadataSettings, Place, PlanStatus
from ...metadata import gps_coordinates
from ...metadata.place import may_write_place
from ...naming import names_place
from ...timestamps.correction import has_capture_time
from ..workers import PlaceWorker

_RENAMING_MODES = frozenset({ApplyMode.FULL_NORMALIZE, ApplyMode.RENAME_ONLY})


class PlaceFlowMixin:
    """Asks for missing places as soon as nothing else is running."""

    def _look_up_missing_places(self) -> None:
        """Start a lookup if files need places nobody asked for yet."""
        if self._are_places_unavailable or self._has_running_work():
            return
        self._sync_settings_from_ui()  # The switch may have been turned off a moment ago.
        settings = self.settings_model.metadata
        positions = {
            result.item.path: position
            for result in self.results
            if result.place is None
            and (_is_named_after_place(result, settings) or may_write_place(result, settings))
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

    def _places_found(self, places: dict[Path, Place]) -> None:
        """Plan again with the places that were found."""
        for result in self.results:
            result.place = places.get(result.item.path, result.place)
        self._set_busy(False)
        self._refresh_plans_from_results()
        if self._are_places_unavailable:
            self.status_label.setText(tr("Ortsnamen sind gerade nicht abrufbar. Die Dateien bleiben ohne Ort."))
            return
        self._show_plan_ready()

    def _stop_asking_for_places(self) -> None:
        """Do without places until the next scan, instead of asking again after every change."""
        self._are_places_unavailable = True


def _is_named_after_place(result: AnalysisResult, settings: MetadataSettings) -> bool:
    """Return whether a run renames this file to a name with a place."""
    if settings.apply_mode not in _RENAMING_MODES or not names_place(settings.rename_format):
        return False
    is_renamed = result.status != PlanStatus.DONE or settings.apply_mode == ApplyMode.RENAME_ONLY
    return is_renamed and has_capture_time(result)
