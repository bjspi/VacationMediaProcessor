"""Correcting capture times in the windows: dialog, menu, and files dragged onto a reference."""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import QDateTime, QEvent, QMimeData, QPoint, QPointF, Qt, QTimeZone, QUrl
from PyQt6.QtGui import QDrag, QDragEnterEvent, QDragMoveEvent, QDropEvent, QMouseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QMenu, QMessageBox

from tests.main_window import WindowTestCase
from tests.qt_app import qt_application
from vmp.core.models import (
    ActionKind,
    AnalysisResult,
    ApplyItemUpdate,
    ApplyMode,
    AppSettings,
    MediaItem,
    MediaKind,
    PlanStatus,
    RawMetadata,
)
from vmp.gui.main.table import Column
from vmp.gui.main.table.view import _FILES_MIME_TYPE
from vmp.gui.main.window import MainWindow
from vmp.gui.times import ChangeKind, TimeCorrectionDialog
from vmp.gui.times.dialog import _ZONES
from vmp.gui.times.moved_files import shift_text
from vmp.metadata import analyze_item
from vmp.reports import lacks_capture_date

_ROOT = Path.cwd()
_NINE_HOURS = timedelta(hours=9)
_LEFT = Qt.MouseButton.LeftButton
_NO_KEY = Qt.KeyboardModifier.NoModifier


def taken(name: str, clock: str, model: str = "", offset: str = "") -> AnalysisResult:
    """Return a picture taken on 5 May 2026; without a clock time it has no date at all."""
    tags = {"IFD0:Model": model}
    if clock:
        tags["ExifIFD:DateTimeOriginal"] = f"2026:05:05 {clock}"
    if offset:
        tags["ExifIFD:OffsetTimeOriginal"] = offset
    path = _ROOT / name
    return analyze_item(
        MediaItem(path, _ROOT, MediaKind.IMAGE), RawMetadata(str(path), tags), AppSettings(skip_backup=True).metadata
    )


def at(clock: str) -> datetime:
    """Return a time on the same day."""
    return datetime.fromisoformat(f"2026-05-05 {clock}")


def files() -> list[AnalysisResult]:
    """Return three pictures of a drone whose clock is wrong, one of a phone, and one without a time."""
    return [
        taken("DJI_0001.jpg", "10:00:00", "FC3582"),
        taken("DJI_0002.jpg", "10:05:00", "FC3582"),
        taken("DJI_0003.jpg", "11:00:00", "FC3582"),
        taken("IMG_0001.jpg", "17:00:30", "iPhone 15 Pro", "+09:00"),
        taken("scan.jpg", ""),
    ]


class TimeDialogTests(unittest.TestCase):
    """What the user enters decides over the new times."""

    def setUp(self) -> None:
        qt_application()
        no_preview = patch("vmp.gui.common.preview_pane.decode_image", return_value=None)
        no_preview.start()
        self.addCleanup(no_preview.stop)
        self.files = files()

    def _dialog(self, kind: ChangeKind, selected: slice, reference: AnalysisResult | None = None):
        """Open the dialog; the first selected file is the one that was clicked."""
        chosen = self.files[selected]
        dialog = TimeCorrectionDialog(None, chosen[0], chosen, self.files, AppSettings())
        dialog.start_with(kind, reference)
        self.addCleanup(dialog.done, 0)
        return dialog

    @staticmethod
    def _times(dialog: TimeCorrectionDialog) -> dict[str, datetime]:
        """Return the new times by file name."""
        return {result.item.path.stem: result.resolved.local_dt for result in dialog.corrected}

    def test_shift_moves_all_files_in_both_directions(self) -> None:
        dialog = self._dialog(ChangeKind.SHIFT, slice(0, 2))
        page = dialog._page()
        self.assertFalse(dialog._apply_button.isEnabled())
        page._hours.setValue(7)
        page._seconds.setValue(30)
        self.assertEqual(self._times(dialog), {"DJI_0001": at("17:00:30"), "DJI_0002": at("17:05:30")})
        page._direction.setCurrentIndex(1)
        self.assertEqual(self._times(dialog), {"DJI_0001": at("02:59:30"), "DJI_0002": at("03:04:30")})
        self.assertTrue(dialog._apply_button.isEnabled())

    def test_set_keeps_the_distance_between_files_unless_it_is_switched_off(self) -> None:
        dialog = self._dialog(ChangeKind.SET, slice(0, 2))
        page = dialog._page()
        page._field.setDateTime(QDateTime(at("12:00:00").date(), at("12:00:00").time(), QTimeZone.utc()))
        self.assertEqual(self._times(dialog), {"DJI_0001": at("12:00:00"), "DJI_0002": at("12:05:00")})
        page._distance_switch.setChecked(False)
        self.assertEqual(set(self._times(dialog).values()), {at("12:00:00")})

    def test_every_file_keeps_its_fraction_of_a_second(self) -> None:
        for result, fraction in zip(self.files[:2], (250_000, 500_000), strict=True):
            result.resolved = replace(result.resolved, local_dt=result.resolved.local_dt.replace(microsecond=fraction))
        dialog = self._dialog(ChangeKind.SET, slice(0, 2))
        dialog._page()._field.setDateTime(QDateTime(at("12:00:00").date(), at("12:00:00").time(), QTimeZone.utc()))
        self.assertEqual(self._times(dialog), {"DJI_0001": at("12:00:00.250"), "DJI_0002": at("12:05:00.500")})

    def test_file_without_a_time_can_get_one(self) -> None:
        dialog = self._dialog(ChangeKind.SET, slice(4, 5))
        page = dialog._page()
        page._field.setDateTime(QDateTime(at("12:00:00").date(), at("12:00:00").time(), QTimeZone.utc()))
        self.assertEqual(self._times(dialog), {"scan": at("12:00:00")})

    def test_reference_brings_its_time_and_zone_and_moves_the_rest_along(self) -> None:
        dialog = self._dialog(ChangeKind.REFERENCE, slice(0, 2), self.files[3])
        self.assertEqual(self._times(dialog), {"DJI_0001": at("17:00:30"), "DJI_0002": at("17:05:30")})
        self.assertEqual({result.resolved.offset for result in dialog.corrected}, {_NINE_HOURS})

    def test_files_are_listed_before_there_is_a_reference_and_keep_what_does_not_change(self) -> None:
        dialog = self._dialog(ChangeKind.REFERENCE, slice(3, 5))
        files = dialog._moved_files
        self.assertEqual([result.item.path.stem for result in files._model.results], ["IMG_0001", "scan"])
        self.assertEqual(files._model.new_times, [None, None])
        dialog._reference_page.choose(self.files[0])
        self.assertEqual(files._model.new_times, [at("10:00:00"), None])
        self.assertEqual(files._shift_label.text(), "7 h 30 s früher")

    def test_difference_is_only_named_if_all_files_move_alike(self) -> None:
        dialog = self._dialog(ChangeKind.SET, slice(0, 2))
        page, label = dialog._page(), dialog._moved_files._shift_label
        self.assertEqual(label.text(), "")
        page._field.setDateTime(QDateTime(at("12:00:00").date(), at("12:00:00").time(), QTimeZone.utc()))
        self.assertEqual(label.text(), "2 h später")
        page._distance_switch.setChecked(False)
        self.assertEqual(label.text(), "")

    def test_difference_is_written_out_in_all_units_it_needs(self) -> None:
        for shift, text in (
            (timedelta(days=3, hours=20, minutes=56, seconds=37), "3 Tage 20 h 56 min 37 s später"),
            (-timedelta(days=1, seconds=5), "1 Tag 5 s früher"),
            (timedelta(minutes=59, seconds=59, milliseconds=700), "1 h später"),
            (timedelta(milliseconds=300), ""),
        ):
            with self.subTest(shift=shift):
                self.assertEqual(shift_text(shift), text)

    def test_scope_can_be_widened_to_the_whole_camera(self) -> None:
        dialog = self._dialog(ChangeKind.REFERENCE, slice(0, 1), self.files[3])
        self.assertEqual(self._times(dialog), {"DJI_0001": at("17:00:30")})
        dialog._moved_files._scope_combo.setCurrentIndex(1)
        self.assertEqual(
            self._times(dialog),
            {"DJI_0001": at("17:00:30"), "DJI_0002": at("17:05:30"), "DJI_0003": at("18:00:30")},
        )

    def test_chosen_zone_survives_further_input(self) -> None:
        dialog = self._dialog(ChangeKind.SHIFT, slice(0, 1))
        dialog._zone_combo.setCurrentIndex(_ZONES.index(_NINE_HOURS))
        dialog._page()._hours.setValue(1)
        self.assertEqual(dialog.corrected[0].resolved.offset, _NINE_HOURS)

    def test_search_finds_a_reference_and_keeps_the_chosen_one(self) -> None:
        dialog = self._dialog(ChangeKind.REFERENCE, slice(0, 1), self.files[3])
        page = dialog._page()
        page._list._search.setText("fc3582 11:00")
        self.assertEqual([result.item.path.stem for result in page._list._model.results], ["DJI_0003"])
        self.assertEqual(self._times(dialog), {"DJI_0001": at("17:00:30")})


class TimeWindowTests(WindowTestCase):
    """The table takes over corrected times and can drop them again."""

    def setUp(self) -> None:
        super().setUp()
        self.window = self._window()
        self.window.results = files()
        self.window._refresh_plans_from_results()
        self.window.populate_table()
        self.window._show_folders()
        self.window.resize(1400, 800)
        self.window.show()
        self.addCleanup(self.window.hide)
        QApplication.processEvents()
        self.table = self.window.table

    def _select(self, *rows: int) -> None:
        """Select rows as with Ctrl and the mouse."""
        self.table.clearSelection()
        for row in rows:
            QTest.mouseClick(self.table.viewport(), _LEFT, Qt.KeyboardModifier.ControlModifier, self._point(row))

    def _point(self, row: int) -> QPoint:
        """Return a point on a row."""
        return self.table.visualRect(self.table.model().index(row, Column.FILE)).center()

    def _shift_selected(self, window: MainWindow, hours: int) -> None:
        """Shift the selected files through the menu."""

        def enter(dialog: TimeCorrectionDialog) -> int:
            dialog._page()._hours.setValue(hours)
            return QDialog.DialogCode.Accepted

        with patch.object(TimeCorrectionDialog, "exec", enter):
            self._time_action(window, 1).trigger()

    @staticmethod
    def _time_action(window: MainWindow, position: int):
        """Return an action of the submenu for the capture time."""
        menu = QMenu(window)
        window._add_time_menu(menu, window.table.selected_rows()[0])
        return menu.actions()[0].menu().actions()[position]

    def test_menu_corrects_all_selected_files_and_takes_it_back(self) -> None:
        self._select(0, 1)
        self.assertFalse(self._time_action(self.window, 4).isEnabled())
        self._shift_selected(self.window, 7)
        self.assertEqual(
            [self.table.text(row, Column.TARGET) for row in range(3)],
            ["20260505_170000.jpg", "20260505_170500.jpg", "20260505_110000.jpg"],
        )
        self.assertEqual(self.table.selected_rows(), [0, 1])
        self._time_action(self.window, 4).trigger()
        self.assertEqual(self.table.text(0, Column.TARGET), "20260505_100000.jpg")
        self.assertFalse(any(result.has_corrected_time for result in self.window.results))

    def test_correction_survives_other_settings(self) -> None:
        self._select(0)
        self._shift_selected(self.window, 7)
        self.window.settings_model.metadata.sanity_tolerance_seconds += 1
        self.window._reanalyze_results_for_current_settings()
        self.assertEqual(self.window.results[0].resolved.local_dt, at("17:00:00"))

    def _pull(self, row: int, target_row: int) -> None:
        """Press the mouse on a row and move it to another one."""
        viewport, target = self.table.viewport(), QPointF(self._point(target_row))
        QTest.mousePress(viewport, _LEFT, _NO_KEY, self._point(row))
        # The first movement tells Qt that this is no click, the next one starts the drag or the selection.
        for _ in range(2):
            moved = QMouseEvent(
                QEvent.Type.MouseMove, target, viewport.mapToGlobal(target), Qt.MouseButton.NoButton, _LEFT, _NO_KEY
            )
            QApplication.sendEvent(viewport, moved)
        QTest.mouseRelease(viewport, _LEFT, _NO_KEY, self._point(target_row))

    def _drag(self, target_row: int, data: QMimeData) -> tuple[bool, bool]:
        """Drag something over a row and drop it; returns whether the move and the drop were accepted."""
        viewport, point = self.table.viewport(), self._point(target_row)
        both = Qt.DropAction.LinkAction | Qt.DropAction.CopyAction
        QApplication.sendEvent(viewport, QDragEnterEvent(point, both, data, _LEFT, _NO_KEY))
        move = QDragMoveEvent(point, both, data, _LEFT, _NO_KEY)
        QApplication.sendEvent(viewport, move)
        drop = QDropEvent(QPointF(point), both, data, _LEFT, _NO_KEY)
        QApplication.sendEvent(viewport, drop)
        QApplication.processEvents()
        return move.isAccepted(), drop.isAccepted()

    @staticmethod
    def _dragged_files() -> QMimeData:
        """Return what the table attaches to a drag of its files."""
        data = QMimeData()
        data.setData(_FILES_MIME_TYPE, b"")
        return data

    def test_files_dropped_on_a_picture_take_over_its_time(self) -> None:
        self._select(0, 1)
        QTest.mousePress(self.table.viewport(), _LEFT, _NO_KEY, self._point(1))
        self.assertTrue(self.table.dragEnabled())
        with patch.object(TimeCorrectionDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            self.assertEqual(self._drag(3, self._dragged_files()), (True, True))
        # The file under the mouse gets the time of the reference, the other one keeps its distance.
        self.assertEqual(
            [result.resolved.local_dt for result in self.window.results[:2]], [at("16:55:30"), at("17:00:30")]
        )

    def test_files_without_a_time_and_dragged_files_are_no_reference(self) -> None:
        self._select(0, 1)
        with patch.object(TimeCorrectionDialog, "exec") as opened:
            for row in (1, 4):
                self.assertFalse(self._drag(row, self._dragged_files())[0])
        opened.assert_not_called()

    def test_only_selected_rows_are_dragged_and_others_still_selected_by_the_mouse(self) -> None:
        rows_at_start: list[int] = []
        with patch.object(QDrag, "exec", lambda *_: rows_at_start.append(self.table.currentIndex().row())):
            self._pull(0, 1)
            self.assertEqual((rows_at_start, self.table.selected_rows()), ([], [0, 1]))
            self._pull(1, 3)
        # The dialog corrects the file the user took hold of.
        self.assertEqual(rows_at_start, [1])

    def test_folder_dropped_over_the_table_is_opened(self) -> None:
        data = QMimeData()
        with tempfile.TemporaryDirectory() as folder, patch.object(MainWindow, "_open_dropped_folders") as opened:
            data.setUrls([QUrl.fromLocalFile(folder)])
            self._drag(3, data)
            opened.assert_called_once_with([Path(folder)])

    def test_unwritten_corrections_are_not_lost_without_asking(self) -> None:
        self._select(0)
        self._shift_selected(self.window, 7)
        self.window.roots = [_ROOT]
        self.window.settings_model.folder_drop_behavior = "replace"
        with (
            patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as question,
            patch.object(MainWindow, "_start_scan") as start_scan,
            tempfile.TemporaryDirectory() as folder,
        ):
            self.window._open_dropped_folders([Path(folder)])
            self.window.scan()
            self.assertEqual(question.call_count, 2)
            start_scan.assert_not_called()
            self.assertFalse(self.window.close())
            self.assertFalse(self._close_during_work())
            self.window.remove_selected_rows_from_table()
        self.assertTrue(self.window.results[0].has_corrected_time)
        self.assertTrue(self.window.scan_button.isEnabled())

    def _close_during_work(self) -> bool:
        """Close the window while a run is active, which the user wants to abort."""
        with (
            patch.object(MainWindow, "_has_running_work", return_value=True),
            patch.object(MainWindow, "_may_abort_work", return_value=True),
            patch.object(MainWindow, "_abort_running_work") as abort,
        ):
            is_closed = self.window.close()
        self.assertEqual(abort.called, is_closed)
        return is_closed

    def _finish_first_file(self, mode: ApplyMode, name: str) -> AnalysisResult:
        """Report that a workflow has processed the first file."""
        self.window.settings_model.metadata.apply_mode = mode
        self.window._refresh_plans_from_results()
        source = self.window.results[0].item.path
        self.window.on_apply_item_updated(ApplyItemUpdate("run", source, _ROOT / name, None, True))
        return self.window.results[0]

    def test_correction_waits_until_a_run_has_written_it(self) -> None:
        self._select(0)
        self._shift_selected(self.window, 7)
        result = self._finish_first_file(ApplyMode.RENAME_ONLY, "20260505_170000.jpg")
        self.assertTrue(result.has_corrected_time)
        self.assertEqual((result.item.path.stem, result.status), ("20260505_170000", PlanStatus.OK))
        result = self._finish_first_file(ApplyMode.FULL_NORMALIZE, "20260505_170000.jpg")
        self.assertFalse(result.has_corrected_time)
        self.assertEqual(result.status, PlanStatus.DONE)

    def test_renamed_picture_is_still_encoded_after_a_correction(self) -> None:
        self._finish_first_file(ApplyMode.RENAME_ONLY, "20260505_100000.jpg")
        self._select(0)
        self._shift_selected(self.window, 7)
        self.window.settings_model.metadata.apply_mode = ApplyMode.FULL_NORMALIZE
        self.window._refresh_plans_from_results()
        self.assertIn(ActionKind.IMAGE_CONVERT, {action.kind for action in self.window.plans[0].actions})

    def test_dated_picture_no_longer_counts_as_undated(self) -> None:
        self.window.results = [taken("scan.jpg", "")]
        self.window._refresh_plans_from_results()
        self.window.populate_table()
        self._select(0)
        with patch.object(TimeCorrectionDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            self._time_action(self.window, 0).trigger()
        self.assertFalse(lacks_capture_date(self._finish_first_file(ApplyMode.FULL_NORMALIZE, "a.jpg")))

    def test_failure_does_not_make_a_finished_file_look_unprocessed(self) -> None:
        self.window.results[0].status = PlanStatus.DONE
        source = self.window.results[0].item.path
        self.window.on_apply_item_updated(ApplyItemUpdate("run", source, None, None, False, ["locked"]))
        self.assertEqual(self.window.results[0].status, PlanStatus.DONE)
        self.assertIn("locked", self.window.results[0].warnings)

    def test_changed_settings_wait_while_a_question_is_open(self) -> None:
        question = QDialog(self.window)
        question.setModal(True)
        question.show()
        self.addCleanup(question.close)
        with patch.object(MainWindow, "_apply_workflow_refresh") as refresh:
            self.window._refresh_when_idle()
            refresh.assert_not_called()
            self.assertTrue(self.window._workflow_refresh_timer.isActive())
            question.close()
            self.window._refresh_when_idle()
            refresh.assert_called_once()

    def test_moving_a_trip_mentions_corrections_that_get_lost(self) -> None:
        self._select(0, 1)
        self._shift_selected(self.window, 7)
        records = self.window._build_trip_records()
        self.assertEqual([record.has_corrected_time for record in records], [True, True, False, False, False])


if __name__ == "__main__":
    unittest.main()
