"""Regression tests for shared GUI widgets."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6 import sip
from PyQt6.QtWidgets import QWidget

from tests.qt_app import qt_application
from vmp.core.models import AppSettings
from vmp.gui.common.widgets import BadgeHeaderButton
from vmp.gui.lasso.folder_name import FolderNameSuggester
from vmp.gui.main.header import build_header
from vmp.gui.main.preview_pane import PreviewController, PreviewLabel


class BadgeHeaderButtonTests(unittest.TestCase):
    """The warning bubble is useful only when it has a positive count."""

    @classmethod
    def setUpClass(cls) -> None:
        qt_application()

    def test_zero_badge_is_hidden_and_positive_badge_is_visible(self) -> None:
        button = BadgeHeaderButton()
        self.assertTrue(button._badge.isHidden())

        button.set_count(3)
        self.assertFalse(button._badge.isHidden())

        button.set_count(0)
        self.assertTrue(button._badge.isHidden())

    def test_large_positive_badge_remains_capped(self) -> None:
        button = BadgeHeaderButton()
        button.set_count(123)
        self.assertFalse(button._badge.isHidden())
        self.assertEqual(button._badge.text(), "99+")

    def test_missing_gps_button_is_immediately_right_of_pairs(self) -> None:
        class WindowStub(QWidget):
            def __getattr__(self, _name: str):
                return lambda *args, **kwargs: None

        window = WindowStub()
        header = build_header(window)  # type: ignore[arg-type]
        action_row = header.layout().itemAt(1).layout()
        widgets = [action_row.itemAt(index).widget() for index in range(action_row.count())]
        pairs_index = widgets.index(window.pairs_button)
        self.assertIs(widgets[pairs_index + 1], window.gps_repair_button)


if __name__ == "__main__":
    unittest.main()


class ClosedWindowTests(unittest.TestCase):
    """Background threads may finish after the window they work for is gone."""

    @classmethod
    def setUpClass(cls) -> None:
        qt_application()

    def test_preview_may_finish_after_its_window(self) -> None:
        label = PreviewLabel()
        controller = PreviewController(label, AppSettings())
        sip.delete(label)
        with patch("vmp.gui.main.preview_pane.decode_image", return_value=None):
            controller._decode(controller._latest_request, Path("photo.jpg"))

    def test_place_lookup_may_finish_after_its_dialog(self) -> None:
        dialog = QWidget()
        names = FolderNameSuggester(dialog)
        sip.delete(dialog)
        with patch("vmp.gui.lasso.folder_name.reverse_geocode_place", return_value="Palma"):
            names._look_up(39.57, 2.65, " 2026", 0)
