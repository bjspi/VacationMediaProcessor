"""File names in the main window: the field for the pattern, and places that have to be looked up."""

from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PyQt6 import sip
from PyQt6.QtCore import QCoreApplication, QEvent, QEventLoop, Qt
from PyQt6.QtWidgets import QMessageBox

from tests.main_window import WindowTestCase
from vmp.core import power
from vmp.core.discovery import discover_media
from vmp.core.file_ops import require_unchanged_since_scan
from vmp.core.i18n import init_language
from vmp.core.models import (
    ApplyItemUpdate,
    ApplyMode,
    AppSettings,
    MediaItem,
    MediaKind,
    PipelineReport,
    Place,
    PlanStatus,
    RawMetadata,
)
from vmp.gps import places
from vmp.gps.positions import Position
from vmp.gui.main.plan_details import details_html
from vmp.gui.main.table import Column
from vmp.gui.main.table.cells import cell_tooltip
from vmp.gui.main.window import MainWindow
from vmp.gui.workers import Worker
from vmp.metadata import analyze_item

_ROOT = Path.cwd()
_TIMEOUT_SECONDS = 10.0
_POLL_MS = 50
_PLACE_PATTERN = "%Y%m%d_%H%M%S_{place}"
_PALMA = {"GPS:GPSLatitude": 39.57, "GPS:GPSLatitudeRef": "N", "GPS:GPSLongitude": 2.65, "GPS:GPSLongitudeRef": "E"}
_PALMA_CITY = Place("Palma", "Palma", "Balearische Inseln", "Spanien", "ES")


class NameWindowTests(WindowTestCase):
    def setUp(self) -> None:
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for patcher in (
            patch.object(places, "settings_dir", return_value=Path(folder.name)),
            patch.object(places, "_SECONDS_PER_REQUEST", 0.0),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.window = self._window()
        self.window.results = [self._picture("a.jpg", _PALMA), self._picture("b.jpg", {})]
        self.window._refresh_plans_from_results()
        self.window.populate_table()
        self.field = self.window.workflow.metadata.name_pattern

    def _picture(self, name: str, tags: dict[str, object]):
        """Return a picture whose time and camera are known."""
        path = _ROOT / name
        tags = {"ExifIFD:DateTimeOriginal": "2026:05:05 15:56:03", "IFD0:Model": "FC3582", **tags}
        return analyze_item(
            MediaItem(path, _ROOT, MediaKind.IMAGE),
            RawMetadata(str(path), tags),
            self.window.settings_model.metadata,
        )

    def _enter(self, pattern: str) -> None:
        """Type a pattern and leave the field; then wait for everything this starts."""
        self.field._combo.setEditText(pattern)
        self.field._combo.lineEdit().editingFinished.emit()
        self.window._workflow_refresh_timer.stop()
        self.window._apply_workflow_refresh()
        self._wait_for_worker()

    def _wait_for_worker(self) -> None:
        """Handle events until the background work is done."""
        end = time.monotonic() + _TIMEOUT_SECONDS
        while self.window.worker_thread is not None and time.monotonic() < end:
            QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, _POLL_MS)
            time.sleep(0.001)
        self.assertIsNone(self.window.worker_thread, "The lookup did not end")

    def _names(self) -> list[str]:
        """Return the planned names."""
        return [self.window.table.text(row, Column.TARGET) for row in range(2)]

    def test_camera_appears_in_the_planned_names(self) -> None:
        self._enter("%Y-%m-%d_%H%M%S_{camera}")
        self.assertEqual(self._names(), ["2026-05-05_155603_FC3582.jpg", "2026-05-05_155603_FC3582-2.jpg"])

    def test_unusable_pattern_is_explained_and_not_used(self) -> None:
        before = self._names()
        self._enter("%Y%m%d")
        self.assertEqual(self._names(), before)
        self.assertNotIn(".jpg", self.field._example.text())
        self.assertEqual(self.field.pattern(), "%Y%m%d_%H%M%S")

    def test_places_are_looked_up_only_when_names_contain_them(self) -> None:
        with patch.object(places, "_request_place", return_value=_PALMA_CITY) as request:
            self._enter("%Y%m%d_%H%M%S_{camera}")
            request.assert_not_called()
            self._enter(_PLACE_PATTERN)
            request.assert_called_once()
        self.assertEqual(self._names(), ["20260505_155603_Palma.jpg", "20260505_155603.jpg"])
        self.assertTrue(self.window.workflow.isEnabled())

    def test_cleanup_needs_no_places_because_it_keeps_the_names(self) -> None:
        modes = self.window.workflow.run.apply_mode_combo
        modes.setCurrentIndex(modes.findData(ApplyMode.GPS_CLEANUP.value))
        self.field._combo.setEditText(_PLACE_PATTERN)
        self.field._combo.lineEdit().editingFinished.emit()
        with patch.object(self.window, "_start_worker") as start_worker:
            self.window._look_up_missing_places()
            start_worker.assert_not_called()
            modes.setCurrentIndex(modes.findData(ApplyMode.RENAME_ONLY.value))
            self.window._look_up_missing_places()
            start_worker.assert_called_once()

    def _switch_places(self, is_on: bool) -> None:
        """Use the switch that writes places, and wait for everything this starts."""
        self.window.workflow.metadata.place_check.setChecked(is_on)
        self.window._workflow_refresh_timer.stop()
        self.window._apply_workflow_refresh()
        self._wait_for_worker()

    def test_switch_shows_in_the_table_which_place_is_written(self) -> None:
        table = self.window.table
        self.assertTrue(table.isColumnHidden(Column.PLACE))
        with patch.object(places, "_request_place", return_value=_PALMA_CITY) as request:
            self._switch_places(True)
            request.assert_called_once()
        self.assertFalse(table.isColumnHidden(Column.PLACE))
        self.assertEqual(table._model.text(0, Column.PLACE), ("Palma", "Balearische Inseln, Spanien"))
        self.assertEqual(table._model.text(1, Column.PLACE), ("", ""))
        self.assertIn("Wird eingetragen", cell_tooltip(self.window.plans[0], Column.PLACE))
        self.assertIn("Palma, Balearische Inseln, Spanien", details_html(self.window.plans[0], AppSettings()))
        self._switch_places(False)
        self.assertTrue(table.isColumnHidden(Column.PLACE))
        self.assertEqual(table.text(0, Column.PLACE), "")

    def test_switching_off_counts_at_once_even_before_the_plans_are_renewed(self) -> None:
        self.window.settings_model.metadata.write_place = True
        self.window.workflow.metadata.place_check.setChecked(False)
        with patch.object(self.window, "_start_worker") as start_worker:
            self.window._look_up_missing_places()
            start_worker.assert_not_called()

    def test_closing_the_window_ends_the_lookup_for_good(self) -> None:
        self.window.results.append(self._picture("c.jpg", {**_PALMA, "GPS:GPSLatitude": 41.0}))
        self.window._refresh_plans_from_results()
        is_asked, may_answer = threading.Event(), threading.Event()

        def answer(_position: Position) -> Place:
            is_asked.set()
            may_answer.wait(_TIMEOUT_SECONDS)
            return _PALMA_CITY

        with patch.object(places, "_request_place", side_effect=answer) as request:
            self.window.workflow.metadata.place_check.setChecked(True)
            self.window._workflow_refresh_timer.stop()
            self.window._apply_workflow_refresh()
            self.assertTrue(is_asked.wait(_TIMEOUT_SECONDS))
            threading.Timer(0.1, may_answer.set).start()
            self.window._abort_running_work()
            self._wait_for_worker()
            request.assert_called_once()
        self.assertFalse(self.window._has_running_work())

    def test_another_language_looks_places_up_again(self) -> None:
        replacements: list[MainWindow] = []
        self.window.replaced.connect(replacements.append)
        self.addCleanup(init_language, "de")
        with patch.object(places, "_request_place", return_value=_PALMA_CITY):
            self._switch_places(True)
        self.window._are_places_unavailable = True  # As after a request that failed.
        self.window.settings_model.language = "en"
        with (
            patch.object(places, "_request_place", return_value=replace(_PALMA_CITY, country="Spain")),
            patch("vmp.gui.main.window.load_settings", return_value=self.window.settings_model),
            patch("vmp.gui.main.window.configure_logging", return_value=Path("log.txt")),
            patch("vmp.gui.main.window.setup_gui_logging"),
            patch("vmp.gui.main.window.resolve_executable", return_value="tool"),
        ):
            self.window._renew_window()
            [self.window] = replacements
            self.addCleanup(self.window.close)
            self._wait_for_worker()
        self.assertEqual(self.window.results[0].place.country, "Spain")

    def test_finished_files_without_their_place_are_processed_again_but_only_once(self) -> None:
        for result in self.window.results:
            result.status, result.was_processed = PlanStatus.DONE, True
        self.assertEqual(self.window._open_plans(), [])
        with patch.object(places, "_request_place", return_value=_PALMA_CITY):
            self._switch_places(True)
        [plan] = self.window._open_plans()
        self.assertEqual(plan.analysis.item.path.name, "a.jpg")
        self.window.on_apply_item_updated(ApplyItemUpdate("run", plan.analysis.item.path, changed=True))
        self.assertEqual(self.window._open_plans(), [])
        self.assertIn("Steht in der Datei", cell_tooltip(self.window.plans[0], Column.PLACE))

    def test_unavailable_service_is_not_asked_again_after_every_change(self) -> None:
        with patch.object(places, "_request_place", return_value=None) as request:
            self._enter(_PLACE_PATTERN)
            self._enter("%Y-%m-%d_%H%M%S_{place}")
            request.assert_called_once()
        self.assertEqual(self._names()[0], "2026-05-05_155603.jpg")
        self.assertTrue(self.window.workflow.isEnabled())

    def test_failed_lookup_is_not_repeated_forever(self) -> None:
        with (
            patch("vmp.gui.workers.look_up_places", side_effect=RuntimeError) as look_up,
            patch.object(QMessageBox, "critical"),
        ):
            self._enter(_PLACE_PATTERN)
            look_up.assert_called_once()
        self.assertTrue(self.window._are_places_unavailable)


class WorkerThreadTests(WindowTestCase):
    def test_worker_works_in_its_own_thread_but_is_deleted_by_the_window(self) -> None:
        """Deleted in its own thread, a worker could freeze the window: each would wait for a lock of the other."""
        threads: dict[str, int] = {}

        class _Probe(Worker):
            def _work(self) -> None:
                threads["work"] = threading.get_ident()

        window = self._window()
        worker = _Probe(AppSettings())
        worker.destroyed.connect(
            lambda: threads.update(deletion=threading.get_ident()), Qt.ConnectionType.DirectConnection
        )
        window._start_worker(worker, lambda _result: None)
        end = time.monotonic() + _TIMEOUT_SECONDS
        while window.worker_thread is not None and time.monotonic() < end:
            QCoreApplication.processEvents()
        if not sip.isdeleted(worker):
            QCoreApplication.sendPostedEvents(worker, QEvent.Type.DeferredDelete.value)
        self.assertNotEqual(threads["work"], threading.get_ident())
        self.assertEqual(threads["deletion"], threading.get_ident())


class OwnChangesTests(WindowTestCase):
    """Files another program changed since the scan are refused; what the app itself changed must not be."""

    def setUp(self) -> None:
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "a.jpg"
        self.path.write_bytes(b"scanned")
        self.window = self._window()
        [item] = discover_media(self.path.parent)
        self.raw = RawMetadata(str(item.path), {"ExifIFD:DateTimeOriginal": "2026:05:05 15:56:03", **_PALMA})
        self.window.results = [analyze_item(item, self.raw, self.window.settings_model.metadata)]
        self.window._refresh_plans_from_results()
        self.window.populate_table()
        self.path = item.path
        self.path.write_bytes(b"changed by the app")

    def _require_accepted(self) -> None:
        """Fail if a run would refuse the file."""
        item = self.window.plans[0].analysis.item
        require_unchanged_since_scan(item, item.path.stat())

    def test_unknown_change_is_refused(self) -> None:
        with self.assertRaisesRegex(OSError, "neu scannen"):
            self._require_accepted()

    def test_run(self) -> None:
        state = self.path.stat()
        update = ApplyItemUpdate(
            "run",
            self.path,
            changed=True,
            original_size=7,
            current_size=state.st_size,
            current_modified_ns=state.st_mtime_ns,
        )
        self.window.on_apply_item_updated(update)
        self._require_accepted()

    def test_gps_repair(self) -> None:
        self.window._take_over_metadata(self.path, self.raw)
        self._require_accepted()

    def _finish_jpg_fix(self) -> None:
        with patch.object(QMessageBox, "information"):
            self.window.on_jpeg_maintenance_finished(PipelineReport("run", changed=1))

    def test_jpg_fix(self) -> None:
        scanned = self.window.results[0].item.modified_ns
        os.utime(self.path, ns=(scanned, scanned))  # JPG Fix keeps the time.
        self._finish_jpg_fix()
        self._require_accepted()

    def test_jpg_fix_does_not_hide_the_change_of_another_program(self) -> None:
        os.utime(self.path, ns=(0, 0))
        self._finish_jpg_fix()
        with self.assertRaisesRegex(OSError, "neu scannen"):
            self._require_accepted()


class StandbyTests(unittest.TestCase):
    def test_request_is_withdrawn_even_after_an_error(self) -> None:
        with (
            patch.object(power, "_request", return_value=1) as request,
            patch.object(power.os, "name", "nt"),
            self.assertRaises(OSError),
            power.keep_awake(),
        ):
            raise OSError
        awake, normal = (call.args[0] for call in request.call_args_list)
        self.assertEqual((awake, normal), (power._ES_CONTINUOUS | power._ES_SYSTEM_REQUIRED, power._ES_CONTINUOUS))


if __name__ == "__main__":
    unittest.main()
