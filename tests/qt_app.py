"""The one Qt application all GUI tests share."""

import os
from functools import cache

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication


@cache
def qt_application() -> QApplication:
    """Return the application; it stays until the end, as background threads may still report to it."""
    return QApplication([])
