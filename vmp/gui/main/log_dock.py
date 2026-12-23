"""Dockable panel with the live log output."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QDockWidget, QPlainTextEdit, QWidget

_MAX_LINES = 10_000


class LogDock(QDockWidget):
    """Shows log messages; ``message`` may be emitted from any thread."""

    message = pyqtSignal(str)

    def __init__(self, parent: QWidget) -> None:
        super().__init__("Log", parent)
        self.setObjectName("logDock")
        self.setAllowedAreas(Qt.DockWidgetArea.BottomDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setMaximumBlockCount(_MAX_LINES)
        text.setObjectName("logText")
        self.setWidget(text)
        self.message.connect(text.appendPlainText)
