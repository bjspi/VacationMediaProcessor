"""Regression tests for shared GUI widgets."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6 import sip
from PyQt6.QtCore import QSize
from PyQt6.QtWidgets import QWidget

from tests.qt_app import qt_application
from vmp.core.models import AppSettings, MediaItem, MediaKind
from vmp.gui.common.icons import Icon
from vmp.gui.common.preview_pane import PreviewController, PreviewLabel
from vmp.gui.common.row_previews import RowPreviews
from vmp.gui.common.widgets import BadgeButton
from vmp.gui.lasso.folder_name import FolderNameSuggester
from vmp.gui.main.action_bar import build_action_bar


class BadgeButtonTests(unittest.TestCase):
    """The warning bubble is useful only when it has a positive count."""

    @classmethod
    def setUpClass(cls) -> None:
        qt_application()

    def test_zero_badge_is_hidden_and_positive_badge_is_visible(self) -> None:
        button = BadgeButton("GPS", Icon.GPS_MISSING, "")
        self.assertTrue(button._badge.isHidden())

        button.set_count(3)
        self.assertFalse(button._badge.isHidden())

        button.set_count(0)
        self.assertTrue(button._badge.isHidden())

    def test_large_positive_badge_remains_capped(self) -> None:
        button = BadgeButton("GPS", Icon.GPS_MISSING, "")
        button.set_count(123)
        self.assertFalse(button._badge.isHidden())
        self.assertEqual(button._badge.text(), "99+")

    def test_missing_gps_button_is_immediately_right_of_pairs(self) -> None:
        class WindowStub(QWidget):
            def __getattr__(self, _name: str):
                return lambda *args, **kwargs: None

        window = WindowStub()
        bar = build_action_bar(window)  # type: ignore[arg-type]
        action_row = bar.layout()
        widgets = [action_row.itemAt(index).widget() for index in range(action_row.count())]
        pairs_index = widgets.index(window.pairs_button)
        self.assertIs(widgets[pairs_index + 1], window.gps_repair_button)


class ClosedWindowTests(unittest.TestCase):
    """Background threads may finish after the window they work for is gone."""

    @classmethod
    def setUpClass(cls) -> None:
        qt_application()

    def test_preview_may_finish_after_its_window(self) -> None:
        label = PreviewLabel()
        controller = PreviewController(label, AppSettings())
        sip.delete(label)
        with patch("vmp.gui.common.preview_pane.decode_image", return_value=None):
            controller._decode(controller._latest_request, Path("photo.jpg"))

    def test_place_lookup_may_finish_after_its_dialog(self) -> None:
        dialog = QWidget()
        names = FolderNameSuggester(dialog)
        sip.delete(dialog)
        with patch("vmp.gui.lasso.folder_name.reverse_geocode_place", return_value="Palma"):
            names._look_up(39.57, 2.65, " 2026", 0)


class RowPreviewTests(unittest.TestCase):
    """Windows cannot replace a file that a preview is being read from."""

    def test_nothing_is_decoded_while_files_are_written(self) -> None:
        qt_application()
        parent = QWidget()
        previews = RowPreviews(AppSettings(), parent)
        previews.set_size(QSize(56, 40))
        item = MediaItem(Path("photo.jpg"), Path.cwd(), MediaKind.IMAGE)
        with patch("vmp.gui.common.row_previews.ThumbnailService") as service:
            previews.pause()
            self.assertFalse(previews.picture(item).isNull())
            service.assert_not_called()
            previews.resume()
            previews.picture(item)
            service.return_value.submit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
