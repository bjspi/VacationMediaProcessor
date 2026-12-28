"""Base class for tests that need the main window."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6 import sip

from tests.qt_app import qt_application
from vmp.core.models import AppSettings
from vmp.gui.main.window import MainWindow


class WindowTestCase(unittest.TestCase):
    """Opens main windows that neither touch the settings of the user nor start real tools."""

    def setUp(self) -> None:
        qt_application()
        # A preview still being decoded would keep a file open that the test is about to delete.
        no_preview = patch("vmp.gui.common.preview_pane.decode_image", return_value=None)
        no_preview.start()
        self.addCleanup(no_preview.stop)
        # A window saves its settings when it closes, which may happen as late as in a cleanup.
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        own_settings = patch("vmp.core.settings.settings_dir", return_value=Path(folder.name))
        own_settings.start()
        self.addCleanup(own_settings.stop)

    def _window(self, settings: AppSettings | None = None) -> MainWindow:
        with (
            patch("vmp.gui.main.window.load_settings", return_value=settings or AppSettings()),
            patch("vmp.gui.main.window.configure_logging", return_value=Path("log.txt")),
            patch("vmp.gui.main.window.setup_gui_logging"),
            patch("vmp.gui.main.window.resolve_executable", return_value="tool"),
        ):
            window = MainWindow()
        self.addCleanup(_delete, window)
        return window


def _delete(window: MainWindow) -> None:
    """Delete a window at once; its timers would otherwise start work in the middle of a later test."""
    if not sip.isdeleted(window):
        sip.delete(window)
