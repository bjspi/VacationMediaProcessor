"""Regression tests for shared GUI widgets."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6 import sip
from PyQt6.QtCore import QSize
from PyQt6.QtGui import QColor, QImage
from PyQt6.QtWidgets import QStyle, QStyleOptionComboBox, QWidget

from tests.qt_app import qt_application
from vmp.core.models import AppSettings, MediaItem, MediaKind, Place
from vmp.gui.common.colors import Color
from vmp.gui.common.form_rows import choice_combo
from vmp.gui.common.icons import Icon
from vmp.gui.common.map_dialog import MapDialog
from vmp.gui.common.preview_pane import PreviewController, PreviewLabel
from vmp.gui.common.row_previews import RowPreviews, rounded_preview, whole_preview
from vmp.gui.common.theme import AppStyle
from vmp.gui.common.thumbnails import thumb_key
from vmp.gui.common.widgets import BadgeButton
from vmp.gui.gps.dialog import GpsRepairDialog
from vmp.gui.lasso.dialog import LassoDialog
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

        self.assertFalse(button.property("faded"))

        button.set_count(0)
        self.assertTrue(button._badge.isHidden())
        self.assertTrue(button.property("faded"))
        self.assertTrue(button.isEnabled())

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


class ComboBoxListTests(unittest.TestCase):
    """The list of a narrow combo box has room for its longest entry."""

    @classmethod
    def setUpClass(cls) -> None:
        qt_application()

    def test_list_grows_to_the_left_only_as_far_as_needed(self) -> None:
        style = AppStyle("windows")
        for entries, is_wider in (
            ((("A", "a"), ("An entry that is longer than the field. " * 5, "b")), True),
            ((("A", "a"),), False),
        ):
            with self.subTest(is_wider=is_wider):
                combo = choice_combo("a", entries)
                combo.setStyle(style)
                combo.resize(150, 30)
                option = QStyleOptionComboBox()
                combo.initStyleOption(option)
                parts = QStyle.ComplexControl.CC_ComboBox, option, QStyle.SubControl.SC_ComboBoxListBoxPopup
                area = style.subControlRect(*parts, combo)
                self.assertEqual(area.right(), combo.rect().right())
                self.assertEqual(area.left() < 0, is_wider)
                self.assertGreaterEqual(area.width(), combo.view().sizeHintForColumn(0))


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
            controller._decode(controller._latest_request, Path("photo.jpg"), thumb_key(Path("photo.jpg"), 1280))

    def test_place_lookup_may_finish_after_its_dialog(self) -> None:
        dialog = QWidget()
        names = FolderNameSuggester(dialog)
        sip.delete(dialog)
        with patch("vmp.gui.lasso.folder_name.look_up_place", return_value=Place(name="Palma")):
            names._look_up(39.57, 2.65, " 2026", 0)


class MapDialogTests(unittest.TestCase):
    """Without a window of its own, a dialog with a map makes the main window vanish for a moment."""

    def test_dialogs_with_a_map_have_their_own_window_before_the_map_is_added(self) -> None:
        qt_application()
        parent = QWidget()
        self.assertIsNotNone(MapDialog(parent).windowHandle())
        for dialog in (GpsRepairDialog, LassoDialog):
            self.assertTrue(issubclass(dialog, MapDialog), dialog)


class PreviewPaneTests(unittest.TestCase):
    """Reading a frame from a video takes long, so it should happen once."""

    def setUp(self) -> None:
        qt_application()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "clip.mp4"
        self.path.write_bytes(b"first")
        self.label = PreviewLabel()
        self.controller = PreviewController(self.label, AppSettings())

    def _decode_count(self, image: QImage | None) -> int:
        """Select the file, wait for its preview and return how often it was decoded for this."""
        with patch("vmp.gui.common.preview_pane.decode_image", return_value=image) as decode:
            self.controller.request(self.path)
            self.controller.wait_until_idle()
        qt_application().processEvents()
        return decode.call_count

    def test_a_file_seen_before_is_shown_at_once_until_it_changes(self) -> None:
        image = QImage(64, 36, QImage.Format.Format_RGB32)
        self.assertEqual(self._decode_count(image), 1)
        self.controller.clear()
        self.assertEqual(self._decode_count(image), 0)
        self.assertFalse(self.label._picture.isNull())
        self.path.write_bytes(b"encoded again")
        self.assertEqual(self._decode_count(image), 1)

    def test_a_failed_preview_is_tried_again(self) -> None:
        self.assertEqual(self._decode_count(None), 1)
        self.assertEqual(self._decode_count(None), 1)


class RowPreviewTests(unittest.TestCase):
    def test_a_seen_preview_stays_when_its_file_is_replaced_or_renamed(self) -> None:
        qt_application()
        parent = QWidget()
        previews = RowPreviews(AppSettings(), parent)
        previews.set_look(QSize(56, 40))
        old, new = (MediaItem(Path(name), Path.cwd(), MediaKind.IMAGE) for name in ("old.heic", "new.jpg"))
        with patch("vmp.gui.common.row_previews.ThumbnailService") as service:
            previews.picture(old)
            previews._decoded(str(old.path), QImage(30, 20, QImage.Format.Format_RGB32), 0)
            seen = previews.picture(old).cacheKey()
            previews.move(old.path, new.path)
            self.assertEqual(previews.picture(new).cacheKey(), seen)
            service.return_value.submit.assert_called_once()

    def test_nothing_is_decoded_after_the_end(self) -> None:
        qt_application()
        parent = QWidget()
        previews = RowPreviews(AppSettings(), parent)
        previews.set_look(QSize(56, 40))
        item = MediaItem(Path("photo.jpg"), Path.cwd(), MediaKind.IMAGE)
        with patch("vmp.gui.common.row_previews.ThumbnailService") as service:
            previews.stop()
            self.assertFalse(previews.picture(item).isNull())
            service.assert_not_called()

    def test_whole_previews_keep_the_shape_of_the_picture_in_the_same_outline(self) -> None:
        qt_application()
        size, red, edge = QSize(56, 40), QColor("red"), QColor(Color.CONTROL.css)
        for width, height, left, top in ((30, 60, edge, red), (60, 30, red, edge)):
            image = QImage(width, height, QImage.Format.Format_RGB32)
            image.fill(red)
            whole, middle = whole_preview(image, size), rounded_preview(image, size)
            self.assertEqual(whole.size(), middle.size())
            pixels = whole.toImage()
            across, down = pixels.width() // 2, pixels.height() // 2
            self.assertEqual((pixels.pixelColor(2, down), pixels.pixelColor(across, 2)), (left, top))
            self.assertEqual(middle.toImage().pixelColor(2, down), red)


if __name__ == "__main__":
    unittest.main()
