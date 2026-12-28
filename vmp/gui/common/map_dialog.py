"""Base of the dialogs that contain a map."""

from __future__ import annotations

from PyQt6.QtWidgets import QDialog, QWidget


class MapDialog(QDialog):
    """A dialog that has its own native window from the start.

    A map needs a window that is drawn by the graphics card. When one is added, Qt converts
    the closest native window it finds. A dialog usually gets its window only when it is
    shown, so Qt would find the main window, which would vanish for a moment.
    """

    def __init__(self, parent: QWidget | None) -> None:
        super().__init__(parent)
        self.create()
