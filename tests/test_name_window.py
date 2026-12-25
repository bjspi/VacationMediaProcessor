"""File names in the main window: the field for the pattern, and places that have to be looked up."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtWidgets import QMessageBox

from tests.main_window import WindowTestCase
from vmp.core import power
from vmp.core.models import ApplyMode, MediaItem, MediaKind, RawMetadata
from vmp.gps import places
from vmp.gui.main.table import Column
from vmp.metadata import analyze_item

_ROOT = Path.cwd()
_TIMEOUT_MS = 10_000
_PLACE_PATTERN = "%Y%m%d_%H%M%S_{place}"
_PALMA = {"GPS:GPSLatitude": 39.57, "GPS:GPSLatitudeRef": "N", "GPS:GPSLongitude": 2.65, "GPS:GPSLongitudeRef": "E"}


class NameWindowTests(WindowTestCase):
    def setUp(self) -> None:
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for patcher in (
            patch.object(places, "settings_dir", return_value=Path(folder.name)),
            patch.object(places, "_GEOCODE_CACHE", {}),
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
        """Let the event loop run until the background work is done."""
        if self.window.worker_thread is None:
            return
        loop = QEventLoop()
        self.window.worker_thread.destroyed.connect(loop.quit)
        QTimer.singleShot(_TIMEOUT_MS, loop.quit)
        loop.exec()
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
        with patch.object(places, "_request_place", return_value="Palma") as request:
            self._enter("%Y%m%d_%H%M%S_{camera}")
            request.assert_not_called()
            self._enter(_PLACE_PATTERN)
            request.assert_called_once()
        self.assertEqual(self._names(), ["20260505_155603_Palma.jpg", "20260505_155603.jpg"])
        self.assertTrue(self.window.workflow.isEnabled())

    def test_cleanup_needs_no_places_because_it_keeps_the_names(self) -> None:
        self.window.settings_model.metadata.apply_mode = ApplyMode.GPS_CLEANUP
        self.window.settings_model.metadata.rename_format = _PLACE_PATTERN
        with patch.object(self.window, "_start_worker") as start_worker:
            self.window._look_up_missing_places()
            start_worker.assert_not_called()
            self.window.settings_model.metadata.apply_mode = ApplyMode.RENAME_ONLY
            self.window._look_up_missing_places()
            start_worker.assert_called_once()

    def test_unavailable_service_is_not_asked_again_after_every_change(self) -> None:
        with patch.object(places, "_request_place", return_value=None) as request:
            self._enter(_PLACE_PATTERN)
            self._enter("%Y-%m-%d_%H%M%S_{place}")
            request.assert_called_once()
        self.assertEqual(self._names()[0], "2026-05-05_155603.jpg")
        self.assertTrue(self.window.workflow.isEnabled())

    def test_failed_lookup_is_not_repeated_forever(self) -> None:
        with (
            patch("vmp.gui.workers.name_places", side_effect=RuntimeError) as look_up,
            patch.object(QMessageBox, "critical"),
        ):
            self._enter(_PLACE_PATTERN)
            look_up.assert_called_once()
        self.assertTrue(self.window._are_places_unavailable)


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
