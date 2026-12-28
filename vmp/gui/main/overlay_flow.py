"""Launching of the Trip Lasso and pair cleanup overlays from the main window (mixin)."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QMessageBox

from ...core.discovery import normalize_root
from ...core.i18n import tr
from ...core.logging_config import get_logger
from ...core.models import RawMetadata
from ...core.settings import save_settings
from ...gps.records import GpsAssignment, GpsRepairReport, record_from_result
from ...metadata import analyze_item, carry_over_probe_fields, gps_coordinates
from ...pair_cleanup import find_pairs
from ...timestamps.correction import correct_capture_time
from ..common.map_provider import webengine_available
from ..gps.dialog import GpsRepairDialog
from ..lasso.dialog import LassoDialog
from ..lasso.trip_selection import TripRecord
from ..pairs.dialog import PairCleanupDialog
from ..workers import GpsRepairWorker
from .scan_flow import FolderRequest

LOGGER = get_logger(__name__)


class OverlayFlowMixin:
    """Opens the map-lasso and pair-cleanup overlays and folds their results back in."""

    def _build_trip_records(self) -> list[TripRecord]:
        """Build lightweight selection records from the scanned results."""
        return [
            TripRecord(
                result.item.path,
                gps_coordinates(result.metadata.tags),
                result.resolved.local_dt,
                result.has_corrected_time,
            )
            for result in self.results
        ]

    def open_trip_lasso(self) -> None:
        """Open the Trip Lasso overlay to select and move media by map/date."""
        if self._has_running_work():
            QMessageBox.information(
                self, tr("Reise-Lasso"), tr("Bitte warten, bis die laufende Verarbeitung abgeschlossen ist.")
            )
            return
        if not self.results:
            return
        if not webengine_available():
            QMessageBox.warning(
                self,
                tr("Reise-Lasso"),
                tr(
                    "Die Karte benötigt QtWebEngine. Bitte 'PyQt6-WebEngine' installieren "
                    "(pip install PyQt6-WebEngine)."
                ),
            )
            return
        records = self._build_trip_records()
        dialog = LassoDialog(
            self,
            records,
            self.root,
            self.settings_model.tools.ffmpeg,
            geometry=self.settings_model.lasso_window_geometry,
            load_target_after_move=self.settings_model.lasso_load_target_after_move,
            thumbnail_cache_mode=self.settings_model.lasso_thumbnail_cache_mode,
            thumbnail_workers=self.settings_model.lasso_thumbnail_workers,
            thumbnail_display_size=self.settings_model.lasso_thumbnail_display_size,
            map_settings=self.settings_model.maps,
        )
        dialog.mediaMoved.connect(self._remove_moved_media)
        dialog.exec()
        # Remember the overlay's size/position (and maximized state) for next time.
        self.settings_model.lasso_window_geometry = dialog.result_geometry()
        self.settings_model.lasso_load_target_after_move = dialog.load_target_after_move()
        self.settings_model.lasso_thumbnail_display_size = dialog.thumbnail_display_size()
        save_settings(self.settings_model)
        folder = dialog.folder_to_load
        # Parented dialogs live until the main window dies; this one keeps a whole browser alive.
        dialog.deleteLater()
        if folder is not None and self._may_open(replaces_current=True):
            self._load_folders(FolderRequest([normalize_root(folder)], replaces_current=True))

    def _remove_moved_media(self, moved: list[Path]) -> None:
        """Drop moved media from the active table-backed pipeline."""
        removed = self._remove_active_paths(moved, tr("Reise-Lasso"))
        LOGGER.info("Trip Lasso removed %s moved media; %s remaining", removed, len(self.results))

    def open_pair_cleanup(self) -> None:
        """Open the IMG_/IMG_E pair cleanup overlay."""
        if self._has_running_work():
            QMessageBox.information(
                self, tr("Paare aufräumen"), tr("Bitte warten, bis die laufende Verarbeitung abgeschlossen ist.")
            )
            return
        if not self.results:
            return
        pairs = find_pairs(self.results)
        if not pairs:
            QMessageBox.information(
                self, tr("Paare aufräumen"), tr("Keine IMG_/IMG_E-Paare mit gleichem Aufnahmedatum gefunden.")
            )
            return
        dialog = PairCleanupDialog(
            self,
            pairs,
            self.settings_model.tools.ffmpeg,
            geometry=self.settings_model.pair_window_geometry,
            workers=self.settings_model.pair_check_workers,
            viewer_geometry=self.settings_model.pair_viewer_geometry,
        )
        dialog.exec()
        # Remember the overlay's and the side-by-side viewer's size/position.
        self.settings_model.pair_window_geometry = dialog.result_geometry()
        self.settings_model.pair_viewer_geometry = dialog.viewer_geometry
        save_settings(self.settings_model)
        moved_paths = dialog.moved_paths
        # Parented dialogs live until the main window dies; release explicitly.
        dialog.deleteLater()
        if moved_paths:
            removed = self._remove_active_paths(moved_paths, tr("Paare aufräumen"))
            LOGGER.info("Pair cleanup removed %s duplicates; %s remaining", removed, len(self.results))

    def open_gps_repair(self) -> None:
        """Open the unified automatic/manual missing-GPS repair dialog."""
        if self._has_running_work():
            QMessageBox.information(
                self,
                tr("GPS ergänzen"),
                tr("Bitte warte, bis die laufende Verarbeitung abgeschlossen ist."),
            )
            return
        records = [record_from_result(result) for result in self.results]
        if all(record.position is not None for record in records):
            QMessageBox.information(self, tr("GPS ergänzen"), tr("Alle gescannten Dateien enthalten GPS-Positionen."))
            return
        dialog = GpsRepairDialog(
            self,
            records,
            self.settings_model.gps_repair,
            geometry=self.settings_model.gps_repair_window_geometry,
            ffmpeg=self.settings_model.tools.ffmpeg,
            thumbnail_workers=self.settings_model.lasso_thumbnail_workers,
            thumbnail_cache_mode=self.settings_model.lasso_thumbnail_cache_mode,
            map_settings=self.settings_model.maps,
        )
        self._gps_repair_dialog = dialog
        dialog.applyRequested.connect(self._start_gps_repair)
        dialog.exec()
        self.settings_model.gps_repair_window_geometry = dialog.result_geometry()
        save_settings(self.settings_model)
        self._gps_repair_dialog = None
        dialog.deleteLater()

    def _start_gps_repair(self, assignments: list[GpsAssignment], create_backups: bool) -> None:
        """Start the standalone writer in the main window's single worker slot."""
        dialog = self._gps_repair_dialog
        if self._has_running_work():
            if dialog is not None:
                dialog.set_busy(False)
            self._block_if_busy()
            return
        self._set_busy(True)
        self.status_label.setText(tr("GPS-Daten werden geschrieben …"))
        worker = GpsRepairWorker(assignments, self.settings_model, create_backups)
        if dialog is not None:
            worker.failed.connect(lambda _message: dialog.set_busy(False))
        self._start_worker(worker, self._gps_repair_finished)

    def _gps_repair_finished(self, report: GpsRepairReport) -> None:
        """Show the written positions in the table and in the dialog."""
        LOGGER.info("GPS repair %s changed=%s failed=%s", report.run_id, report.changed, report.failed)
        self._set_busy(False)
        for entry in report.entries:
            if entry.readback is not None:
                self._take_over_metadata(entry.assignment.target.path, entry.readback)
            if entry.backup_path is not None:
                self._backup_paths[entry.assignment.target.path] = entry.backup_path
        self._update_badges()
        self.status_label.setText(
            tr("GPS-Reparatur: {changed} geschrieben, {failed} Fehler.").format(
                changed=report.changed, failed=report.failed
            )
        )
        dialog = self._gps_repair_dialog
        if dialog is not None:
            # The dialog shows a message box. Waiting for it here would keep the finished
            # worker thread from being cleaned up.
            QTimer.singleShot(0, lambda: dialog.apply_report(report))

    def _take_over_metadata(self, path: Path, metadata: RawMetadata) -> None:
        """Analyze a changed file again, keeping what only FFprobe knows about it."""
        row = self._row_by_path[path]
        previous = self.results[row]
        previous.item.remember_state()
        analysis = analyze_item(previous.item, metadata, self.settings_model.metadata)
        analysis = carry_over_probe_fields(analysis, previous)
        if previous.has_corrected_time:
            resolved, tolerance = previous.resolved, self.settings_model.metadata.sanity_tolerance_seconds
            analysis = correct_capture_time(analysis, resolved.local_dt, resolved.offset, tolerance)
        self.results[row] = self.plans[row].analysis = analysis
        self.table.update_row(row, self.plans[row])
