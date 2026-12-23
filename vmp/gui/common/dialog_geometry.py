"""Save and restore size and position of windows, as text that fits into the settings file."""

from __future__ import annotations

from PyQt6.QtCore import QByteArray, QPoint, Qt
from PyQt6.QtWidgets import QWidget

from ...core.logging_config import get_logger

LOGGER = get_logger(__name__)

_RELATIVE_PREFIX = "relative-v1:"


def add_window_buttons(dialog: QWidget) -> None:
    """Let the user minimize and maximize a dialog; Windows gives it only a close button."""
    dialog.setWindowFlags(
        dialog.windowFlags() | Qt.WindowType.WindowMinimizeButtonHint | Qt.WindowType.WindowMaximizeButtonHint
    )


def window_geometry(window: QWidget) -> str:
    """Return size, position and maximized state of a window."""
    return bytes(window.saveGeometry().toBase64()).decode("ascii")


def restore_geometry(window: QWidget, saved: str) -> bool:
    """Restore :func:`window_geometry`; return False if there is nothing usable to restore."""
    return window.restoreGeometry(QByteArray.fromBase64(saved.encode()))


def relative_geometry(dialog: QWidget) -> str:
    """Return size and state plus the position relative to the parent's top-left corner."""
    qt_geometry = window_geometry(dialog)
    parent = dialog.parentWidget()
    if parent is None:
        return qt_geometry
    frame = dialog.normalGeometry() if dialog.isMaximized() else dialog.frameGeometry()
    offset = frame.topLeft() - parent.frameGeometry().topLeft()
    return f"{_RELATIVE_PREFIX}{offset.x()}:{offset.y()}:{qt_geometry}"


def restore_relative_geometry(dialog: QWidget, saved: str) -> None:
    """Restore :func:`relative_geometry`, or a plain Qt geometry from older settings."""
    try:
        if not saved.startswith(_RELATIVE_PREFIX):
            restore_geometry(dialog, saved)
            return
        offset_x, offset_y, qt_geometry = saved.removeprefix(_RELATIVE_PREFIX).split(":", 2)
        offset = QPoint(int(offset_x), int(offset_y))
    except ValueError:
        LOGGER.debug("Ignoring unreadable window geometry", exc_info=True)
        return
    parent = dialog.parentWidget()
    if not restore_geometry(dialog, qt_geometry) or parent is None:
        return
    # A maximized window cannot be moved, so leave that state for a moment.
    maximized = dialog.isMaximized()
    if maximized:
        dialog.setWindowState(dialog.windowState() & ~Qt.WindowState.WindowMaximized)
    dialog.move(parent.frameGeometry().topLeft() + offset)
    if maximized:
        dialog.setWindowState(dialog.windowState() | Qt.WindowState.WindowMaximized)
