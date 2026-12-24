"""Dialog for tool paths, interface options and map sources."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QStyle,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...core.i18n import tr
from ...core.logging_config import get_logger
from ...core.models import AppSettings
from ...core.settings import save_settings
from ..common.theme import stylesheet
from .base import SettingsTab
from .command_tools import CommandToolsTab
from .tabs import DiffToolsTab, GuiToolsTab, MapsTab, MiscTab

LOGGER = get_logger(__name__)


class SettingsDialog(QDialog):
    """Show all settings tabs and save them together."""

    def __init__(
        self,
        settings: AppSettings,
        parent: QWidget | None = None,
        root: Path | None = None,
        preview_table_font: Callable[[int], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self.setWindowTitle(tr("Settings – Tools & Pfade"))
        self.setMinimumWidth(520)
        self.setModal(True)
        self.setStyleSheet(stylesheet("settings.qss"))
        self.command_tools = CommandToolsTab(settings)
        self.finished.connect(self.command_tools.exiftool_update.cancel)
        self.diff_tools = DiffToolsTab(settings)
        self.gui_tools = GuiToolsTab(settings, root)
        self.misc = MiscTab(settings, preview_table_font)
        self.maps = MapsTab(settings)
        self._tabs = QTabWidget()
        self._tabs.addTab(self.command_tools, "CMD Tools")
        self._tabs.addTab(self.diff_tools, tr("Difftools"))
        self._tabs.addTab(self.gui_tools, "Standalone GUI Tools")
        self._tabs.addTab(self.misc, "Misc")
        self._tabs.addTab(self.maps, tr("Karten"))
        layout = QVBoxLayout(self)
        layout.setSpacing(16)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.addWidget(self._tabs, 1)
        layout.addLayout(self._button_row())

    def _button_row(self) -> QHBoxLayout:
        """Build the save/cancel buttons."""
        save_button = QPushButton(tr("Speichern"))
        save_button.setObjectName("primaryButton")
        save_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DialogSaveButton))
        save_button.clicked.connect(self.save)
        cancel_button = QPushButton(tr("Abbrechen"))
        cancel_button.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(save_button)
        row.addWidget(cancel_button)
        return row

    def save(self) -> None:
        """Store all tabs and close, or show the first problem and store nothing."""
        tabs: tuple[SettingsTab, ...] = (self.command_tools, self.diff_tools, self.gui_tools, self.misc, self.maps)
        for tab in tabs:
            problem = tab.problem()
            if problem is not None:
                LOGGER.warning("Settings not saved: %r", problem.message)
                self._tabs.setCurrentWidget(tab)
                QMessageBox.warning(self, problem.title, problem.message)
                return
        for tab in tabs:
            tab.store(self._settings)
        save_settings(self._settings)
        LOGGER.info("Settings saved from dialog")
        self.accept()
