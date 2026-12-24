"""What the main window shows as long as no folder is open."""

from __future__ import annotations

from functools import partial
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QFrame, QLabel, QPushButton, QVBoxLayout, QWidget

from ...core.i18n import tr
from ..common.colors import Color
from ..common.icons import Icon, icon_pixmap, set_label_icon

_BIG_ICON_SIZE = 64
_BUTTON_HEIGHT = 40
_FOLDER_WIDTH = 420


class StartPage(QFrame):
    """Asks for a folder and offers those that were opened last."""

    browseRequested = pyqtSignal()
    folderChosen = pyqtSignal(Path)

    def __init__(self, recent_folders: list[str]) -> None:
        super().__init__()
        self.setObjectName("dropZone")
        icon = QLabel()
        icon.setPixmap(icon_pixmap(Icon.FOLDER, Color.ACCENT, _BIG_ICON_SIZE, self.devicePixelRatioF()))
        title = QLabel(tr("Ordner hierher ziehen"))
        title.setObjectName("startTitle")
        hint = QLabel(tr("Es wird nur gelesen. Geändert wird erst, wenn du „Alles verarbeiten“ klickst."))
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        browse_button = QPushButton(tr("Ordner öffnen"))
        browse_button.setObjectName("primaryButton")
        set_label_icon(browse_button, Icon.FOLDER, Color.ON_ACCENT)
        browse_button.setFixedHeight(_BUTTON_HEIGHT)
        browse_button.clicked.connect(self.browseRequested)

        self._layout = QVBoxLayout(self)
        self._layout.setSpacing(6)
        self._layout.addStretch(1)
        self._add_centered(icon)
        self._add_centered(title)
        self._layout.addWidget(hint)
        self._layout.addSpacing(10)
        self._add_centered(browse_button)
        if recent_folders:
            self._add_recent_folders(recent_folders)
        self._layout.addStretch(1)

    def _add_recent_folders(self, folders: list[str]) -> None:
        """Add a button for every folder. Whether it still exists is checked when it is opened."""
        title = QLabel(tr("Zuletzt geöffnet"))
        title.setObjectName("recentTitle")
        self._layout.addSpacing(22)
        self._add_centered(title)
        for folder in map(Path, folders):
            button = QPushButton(folder.name or str(folder))
            button.setObjectName("recentFolder")
            set_label_icon(button, Icon.RECENT, Color.TEXT_MUTED)
            button.setFixedWidth(_FOLDER_WIDTH)
            button.setToolTip(str(folder))
            button.clicked.connect(partial(self.folderChosen.emit, folder))
            self._add_centered(button)

    def _add_centered(self, widget: QWidget) -> None:
        """Add a widget in its own size in the middle."""
        self._layout.addWidget(widget, 0, Qt.AlignmentFlag.AlignHCenter)
