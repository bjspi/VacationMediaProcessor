"""Row-level actions on the media table: open, diff, GPS, selection, removal (mixin)."""

from __future__ import annotations

import os
import subprocess
import webbrowser
from pathlib import Path

from PyQt6.QtCore import QModelIndex, QPoint
from PyQt6.QtWidgets import QMenu, QMessageBox

from ...core.i18n import tr
from ...core.logging_config import get_logger
from ...core.models import MediaKind, MediaPlan, PlanStatus
from ...metadata import gps_coordinates
from ..common.icons import Icon, themed_icon
from ..common.tool_launcher import open_in_default_app
from .plan_details import details_html
from .table import Column

LOGGER = get_logger(__name__)


class TableActionsMixin:
    """Double-click/context-menu behaviour, row bookkeeping, and active-list removal."""

    def _on_table_double_clicked(self, index: QModelIndex) -> None:
        """Open the position on a map, the diff of a processed file, or the file itself."""
        plan = self.plans[index.row()]
        if index.column() == Column.GPS:
            self._open_gps_maps(plan)
            return
        if index.column() == Column.SIZE and self._open_media_diff(plan):
            return
        open_in_default_app(self, plan.analysis.item.path)

    def _open_gps_maps(self, plan: MediaPlan) -> None:
        """Open Google Maps at the media file's GPS coordinates."""
        coords = gps_coordinates(plan.analysis.metadata.tags)
        if coords is None:
            QMessageBox.information(
                self,
                "GPS",
                tr("Diese Datei enthält keine GPS-Koordinaten."),
            )
            return
        latitude, longitude = coords
        url = f"https://www.google.com/maps/search/?api=1&query={latitude:.6f},{longitude:.6f}"
        LOGGER.info("Opening Google Maps for %s at %.6f,%.6f", plan.analysis.item.path.name, latitude, longitude)
        webbrowser.open(url)

    def _show_table_context_menu(self, position: QPoint) -> None:
        """Show row-level file and diff actions."""
        index = self.table.indexAt(position)
        if not index.isValid():
            return
        row = index.row()
        if row not in self.table.selected_rows():
            self.table.selectRow(row)
        plan = self.plans[row]
        path = plan.analysis.item.path
        menu = QMenu(self)

        explorer_action = menu.addAction(themed_icon(Icon.EXPLORER), tr("Datei im Explorer anzeigen"))
        explorer_action.triggered.connect(lambda: self._open_file_location(path))
        open_action = menu.addAction(themed_icon(Icon.PROGRAM), tr("Datei öffnen"))
        open_action.triggered.connect(lambda: open_in_default_app(self, path))
        remove_action = menu.addAction(themed_icon(Icon.REMOVE), tr("Aus Tabelle entfernen"))
        remove_action.triggered.connect(self.remove_selected_rows_from_table)

        if row < len(self.results):
            self._add_time_menu(menu, row)
        self._add_diff_actions(menu, plan)
        menu.exec(self.table.viewport().mapToGlobal(position))

    def update_selection(self) -> None:
        """Update preview and details for the selected row."""
        rows = self.table.selected_rows()
        if not rows:
            # A filter may have hidden the file after it was changed.
            self._preview_controller.clear()
            self.details.clear()
            return
        plan = self.plans[rows[0]]
        # Show the action/details immediately; the image decodes in the background.
        self.details.setHtml(details_html(plan, self.settings_model))
        self._preview_controller.request(plan.analysis.item.path)

    def open_previewed_file(self) -> None:
        """Open the file shown in the large preview, like a double click on its row."""
        rows = self.table.selected_rows()
        if rows:
            open_in_default_app(self, self.plans[rows[0]].analysis.item.path)

    def _open_file_location(self, path: Path) -> None:
        """Open the containing folder and select the file when possible."""
        try:
            if os.name == "nt":
                subprocess.Popen(["explorer", "/select,", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path.parent)])
        except OSError as exc:
            QMessageBox.warning(
                self, "Explorer", tr("Konnte Ordner nicht öffnen:\n{path}\n\n{error}").format(path=path, error=exc)
            )

    def open_active_item_location(self) -> None:
        """Open the folder of the selected or first available media item."""
        path = self._active_item_path()
        if path is None:
            QMessageBox.information(self, "Explorer", tr("Keine aktive Datei ausgewählt."))
            return
        self._open_file_location(path)

    def _active_item_path(self) -> Path | None:
        """Return the selected row path, or the first plan when nothing is selected."""
        if not self.plans:
            return None
        rows = self.table.selected_rows() or [0]
        return self.plans[rows[0]].analysis.item.path

    def _active_actionable_plans(self) -> list[MediaPlan]:
        """Return active plans that can still participate in pipeline operations."""
        return [plan for plan in self.plans if plan.analysis.status != PlanStatus.SKIP and plan.final_path is not None]

    def _refresh_active_buttons(self, *, busy: bool = False) -> None:
        """Enable exactly the buttons that have something to work on."""
        kinds = {plan.analysis.item.kind for plan in self._active_actionable_plans()}
        has_results = bool(self.results)
        for control, is_useful in (
            (self.run_button, bool(kinds)),
            (self.run_menu_button, bool(kinds)),
            (self.run_selected_action, bool(kinds)),
            (self.run_images_action, MediaKind.IMAGE in kinds),
            (self.run_videos_action, MediaKind.VIDEO in kinds),
            (self.export_button, has_results),
            (self.missing_button, has_results),
            (self.lasso_button, has_results),
            (self.pairs_button, has_results),
            (self.gps_repair_button, has_results),
            (self.jpeg_fix_button, self.root is not None),
        ):
            control.setEnabled(is_useful and not busy)

    def _remove_active_paths(self, paths: list[Path], reason: str = "") -> int:
        """Remove paths from the active table-backed pipeline without deleting files."""
        unwanted = set(paths)
        count_before = len(self.plans)
        self.results = [result for result in self.results if result.item.path not in unwanted]
        self.plans = [plan for plan in self.plans if plan.analysis.item.path not in unwanted]
        removed = count_before - len(self.plans)
        if not removed:
            return 0
        self.table.clearSelection()
        self._preview_controller.clear()
        self.details.clear()
        self.populate_table()
        self._refresh_active_buttons()
        suffix = f" ({reason})" if reason else ""
        self.status_label.setText(
            tr("{count} Medien aus Tabelle entfernt{suffix}. {remaining} verbleibend.").format(
                count=removed, suffix=suffix, remaining=len(self.results)
            )
        )
        return removed

    def remove_selected_rows_from_table(self) -> None:
        """Remove selected rows from the active pipeline list, not from disk."""
        if self._block_if_busy():
            return
        paths = [self.plans[row].analysis.item.path for row in self.table.selected_rows()]
        if not paths:
            return
        affected = self._selected_results()
        if any(result.has_corrected_time for result in affected):
            if not self._may_discard_corrections(affected):
                return
        elif len(paths) > 1:
            confirm = QMessageBox.question(
                self,
                tr("Aus Tabelle entfernen"),
                tr(
                    "{count} Medien nur aus der aktuellen Tabelle/Pipeline entfernen?\n\n"
                    "Die Dateien bleiben auf der Festplatte."
                ).format(count=len(paths)),
            )
            if confirm != QMessageBox.StandardButton.Yes:
                return
        self._remove_active_paths(paths, tr("manuell"))
