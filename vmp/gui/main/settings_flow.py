"""Settings dialog, saving, and the live switch of language and design (main window mixin)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PyQt6.QtCore import QEvent, QLocale
from PyQt6.QtWidgets import QApplication, QMessageBox

from ...core.i18n import current_language, init_language, tr
from ...core.logging_config import get_logger
from ...core.settings import save_settings
from ...tools.exiftool_release import ExifToolRelease
from ..common.colors import are_colors_dark
from ..common.dialog_geometry import window_geometry
from ..common.theme import apply_design
from ..settings import SettingsDialog

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .window import MainWindow

LOGGER = get_logger(__name__)


class SettingsFlowMixin:
    """Lets the user edit and save the settings of the main window."""

    def open_settings_dialog(self) -> None:
        """Edit tool paths and interface options, then apply them."""
        self._edit_settings(self._settings_dialog())

    def install_exiftool(self, release: ExifToolRelease) -> None:
        """Open the settings dialog and download a release there, with progress and a way to cancel."""
        dialog = self._settings_dialog()
        dialog.command_tools.exiftool_update.install(release)
        self._edit_settings(dialog)

    def _settings_dialog(self) -> SettingsDialog:
        """Create the dialog for the settings of this window."""
        return SettingsDialog(self.settings_model, self, self.root, self.table.apply_font_size)

    def _edit_settings(self, dialog: SettingsDialog) -> None:
        """Show the dialog and apply what the user saved."""
        LOGGER.info("Opening settings dialog")
        settings = self.settings_model
        look_before = (settings.language, settings.theme)
        dialog.exec()
        self.table.apply_font_size(settings.table_font_size)
        if (settings.language, settings.theme) != look_before:
            self._renew_window()

    def toggle_design(self) -> None:
        """Switch between the light and the dark design."""
        self.settings_model.theme = "light" if are_colors_dark() else "dark"
        self._renew_window()

    def save_current_settings(self) -> None:
        """Persist current UI settings."""
        self._save_settings()
        QMessageBox.information(self, "Settings", tr("Settings gespeichert."))

    def _save_settings(self) -> None:
        """Save all options together with size, place and division of the window."""
        self._sync_settings_from_ui()
        self.settings_model.main_window_geometry = window_geometry(self)
        _table_width, self.settings_model.sidebar_width = self.splitter.sizes()
        save_settings(self.settings_model)

    def _renew_window(self) -> None:
        """Apply another language or design at once by building the window again.

        Texts, colors and icons are all chosen while widgets are built, so a fresh window
        needs no code for changing them later. The scan session (folders, results, plans,
        backup maps) and what the user sees of it are carried over.
        """
        if self._has_running_work():
            QMessageBox.information(
                self,
                tr("Oberfläche"),
                tr("Das wird übernommen, sobald die laufende Verarbeitung fertig und das Programm neu gestartet ist."),
            )
            return
        settings = self.settings_model
        language_before = current_language()
        LOGGER.info("Building the window again: language=%s design=%s", settings.language, settings.theme)
        self._save_settings()
        init_language(settings.language, QLocale.system().name())
        apply_design(QApplication.instance(), settings.theme)
        if current_language() != language_before:
            self._are_places_unavailable = False
            for result in self.results:
                result.place = None  # Its name is another one now.
        replacement = type(self)()
        replacement.take_over_session(self)
        replacement.take_over_view(self, has_same_texts=current_language() == language_before)
        replacement.restoreGeometry(self.saveGeometry())
        self.replaced.emit(replacement)
        replacement.show()
        replacement.scroll_like(self)
        replacement._look_up_missing_places()
        self._is_replaced = True
        self.close()
        self.deleteLater()

    def take_over_session(self, previous: MainWindow) -> None:
        """Continue with the folders, results and backups of the window this one replaces."""
        self.roots = previous.roots
        self.results = previous.results
        self.plans = previous.plans
        self._original_sizes = previous._original_sizes
        self._backup_paths = previous._backup_paths
        self._are_places_unavailable = previous._are_places_unavailable
        if self.roots:
            self._show_folders()
        self._set_readback_diff_paths(previous._readback_diff_paths)
        if self.results:
            # Rebuild plans from the existing scan results (pure CPU, no rescan)
            # so the planner-generated action texts translate immediately too.
            self._refresh_plans_from_results()
            self._show_plan_ready()
        self.populate_table()
        self._set_busy(False)

    def take_over_view(self, previous: MainWindow, has_same_texts: bool) -> None:
        """Show the same files, selection and open sections as the window this one replaces."""
        self.overview.choose(previous.overview.chosen)
        self.table.take_over_view(previous.table, has_same_texts)
        self.workflow.take_over_view(previous.workflow)
        self.log_action.setChecked(previous.log_action.isChecked())

    def scroll_like(self, previous: MainWindow) -> None:
        """Scroll to where the previous window was; only a visible window knows how far it can scroll."""
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)  # The open section still waits for its space.
        for area, other in ((self.table, previous.table), (self.side_scroll, previous.side_scroll)):
            area.verticalScrollBar().setValue(other.verticalScrollBar().value())
            area.horizontalScrollBar().setValue(other.horizontalScrollBar().value())
