"""Settings dialog, saving and the live language switch (main window mixin)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PyQt6.QtCore import QLocale
from PyQt6.QtWidgets import QMessageBox

from ...core.i18n import current_language, init_language, resolve_language, tr
from ...core.logging_config import get_logger
from ...core.settings import save_settings
from ...tools.exiftool_release import ExifToolRelease
from ..common.dialog_geometry import window_geometry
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
        dialog.exec()
        self.table.apply_font_size(self.settings_model.table_font_size)
        new_language = resolve_language(self.settings_model.language, QLocale.system().name())
        if new_language != current_language():
            self._switch_language(new_language)

    def save_current_settings(self) -> None:
        """Persist current UI settings."""
        self._save_settings()
        QMessageBox.information(self, "Settings", tr("Settings gespeichert."))

    def _save_settings(self) -> None:
        """Save all options together with size and place of the window."""
        self._sync_settings_from_ui()
        self.settings_model.main_window_geometry = window_geometry(self)
        save_settings(self.settings_model)

    def _switch_language(self, new_language: str) -> None:
        """Apply a language change live by rebuilding the window with the session state.

        Every user-visible string goes through ``tr()`` at widget-build time, so
        a fresh window in the new language is equivalent to full retranslation —
        without retranslate plumbing in every module. The scan session (folders,
        results, plans, backup maps) is carried over.
        """
        if self._has_running_work():
            QMessageBox.information(
                self,
                tr("Sprache"),
                tr(
                    "Der Sprachwechsel wird übernommen, sobald die laufende Verarbeitung abgeschlossen und die Anwendung neu gestartet ist."
                ),
            )
            return
        LOGGER.info("Switching UI language live to %s (window rebuild)", new_language)
        init_language(new_language)
        replacement = type(self)()
        replacement.take_over_session(self)
        replacement.restoreGeometry(self.saveGeometry())
        self.replaced.emit(replacement)
        replacement.show()
        self.close()
        self.deleteLater()

    def take_over_session(self, previous: MainWindow) -> None:
        """Continue with the folders, results and backups of the window this one replaces."""
        self.roots = previous.roots
        self.results = previous.results
        self.plans = previous.plans
        self._original_sizes = previous._original_sizes
        self._backup_paths = previous._backup_paths
        if self.roots:
            self.folder_label.setText(" + ".join(str(root) for root in self.roots))
        self._set_readback_diff_paths(previous._readback_diff_paths)
        if self.results:
            # Rebuild plans from the existing scan results (pure CPU, no rescan)
            # so the planner-generated action texts translate immediately too.
            self._refresh_plans_from_results()
            self.status_label.setText(tr("Plan bereit: {count} Dateien.").format(count=len(self.results)))
        else:
            self.populate_table()
        self._set_busy(False)
