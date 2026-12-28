"""Correcting capture times from the table, by menu or by dragging files onto a reference (main window mixin)."""

from __future__ import annotations

from collections.abc import Iterable
from functools import partial

from PyQt6.QtWidgets import QMenu, QMessageBox

from ...core.i18n import tr
from ...core.logging_config import get_logger
from ...core.models import AnalysisResult
from ...timestamps.correction import take_back_correction
from ..common.icons import Icon, themed_icon
from ..times import ChangeKind, TimeCorrectionDialog

LOGGER = get_logger(__name__)


class TimeFlowMixin:
    """Opens the dialog for the selected files and takes over what the user decided."""

    def _add_time_menu(self, menu: QMenu, row: int) -> None:
        """Offer all ways to correct the times of the selected files; ``row`` is the one that was clicked."""
        submenu = menu.addMenu(themed_icon(Icon.CLOCK), tr("Aufnahmezeit"))
        for text, kind in (
            (tr("Datum und Uhrzeit setzen ..."), ChangeKind.SET),
            (tr("Verschieben um ..."), ChangeKind.SHIFT),
            (tr("An Referenzbild ausrichten ..."), ChangeKind.REFERENCE),
        ):
            submenu.addAction(text).triggered.connect(partial(self._correct_times, row, kind))
        submenu.addSeparator()
        take_back_action = submenu.addAction(tr("Korrektur zurücknehmen"))
        take_back_action.setEnabled(any(result.has_corrected_time for result in self._selected_results()))
        take_back_action.triggered.connect(self._take_back_times)

    def align_times_with(self, row: int, reference_row: int) -> None:
        """Open the dialog after files were dragged onto a picture with the right time."""
        self._correct_times(row, ChangeKind.REFERENCE, reference_row=reference_row)

    def _correct_times(
        self, row: int, kind: ChangeKind, _checked: bool = False, *, reference_row: int | None = None
    ) -> None:
        """Let the user choose new times for the selected files."""
        if self._block_if_busy():
            return
        settings = self.settings_model
        dialog = TimeCorrectionDialog(self, self.results[row], self._selected_results(), self.results, settings)
        dialog.start_with(kind, self.results[reference_row] if reference_row is not None else None)
        is_accepted = bool(dialog.exec())
        settings.time_window_geometry = dialog.result_geometry()
        dialog.deleteLater()
        if not is_accepted:
            return
        LOGGER.info("Corrected the capture time of %s files", len(dialog.corrected))
        self.status_label.setText(
            tr("Aufnahmezeit von {count} Datei(en) korrigiert. Geschrieben wird sie beim Verarbeiten.").format(
                count=len(dialog.corrected)
            )
        )
        self._replace_results(dialog.corrected)

    def _take_back_times(self) -> None:
        """Return to the times the files themselves state."""
        if self._block_if_busy():
            return
        corrected = [result for result in self._selected_results() if result.has_corrected_time]
        self.status_label.setText(tr("Korrektur von {count} Datei(en) zurückgenommen.").format(count=len(corrected)))
        self._replace_results(self._reanalyzed(take_back_correction(result)) for result in corrected)

    def _selected_results(self) -> list[AnalysisResult]:
        """Return the analyses of the selected rows."""
        return [self.results[row] for row in self.table.selected_rows() if row < len(self.results)]

    def _replace_results(self, changed: Iterable[AnalysisResult]) -> None:
        """Take over new analyses and plan again."""
        for result in changed:
            self.results[self._row_by_path[result.item.path]] = result
        self._refresh_plans_from_results()
        self._update_stats()
        self._look_up_missing_places()

    def _may_discard_corrections(self, affected: Iterable[AnalysisResult] | None = None) -> bool:
        """Ask before corrected times get lost that were not written yet; by default those of all files."""
        count = sum(result.has_corrected_time for result in (self.results if affected is None else affected))
        if not count:
            return True
        answer = QMessageBox.question(
            self,
            tr("Korrigierte Aufnahmezeiten"),
            tr(
                "Die korrigierte Aufnahmezeit von {count} Datei(en) wurde noch nicht in die Dateien geschrieben.\n\n"
                "Korrekturen verwerfen?"
            ).format(count=count),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes
