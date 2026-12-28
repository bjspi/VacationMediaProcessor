"""Tests for the question before a run and its reminder of the manual tools."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QPushButton, QToolButton

from tests.main_window import WindowTestCase
from vmp.core.models import AnalysisResult, MediaItem, MediaKind, MetadataSettings, RawMetadata
from vmp.gui.common.icons import Icon
from vmp.gui.main.run_confirmation import ManualStep, RunConfirmation, open_steps
from vmp.metadata import analyze_item
from vmp.planner import build_plans

ROOT = Path("C:/trip")
TAKEN = {"EXIF:DateTimeOriginal": "2026:12:24 18:00:00"}
PLACE = {"Composite:GPSLatitude": 47.05, "Composite:GPSLongitude": 8.3}


def analysis(name: str, tags: dict[str, object]) -> AnalysisResult:
    """Return a picture as it is after the scan."""
    path = ROOT / name
    return analyze_item(MediaItem(path, ROOT, MediaKind.IMAGE), RawMetadata(str(path), tags), MetadataSettings())


class RunConfirmationTests(WindowTestCase):
    def _steps(self, *results: AnalysisResult) -> dict[str, int]:
        """Return the number of files per tool."""
        window = self._window()
        self.addCleanup(window.close)
        return {step.button_text: step.count for step in open_steps(window, list(results))}

    def test_only_tools_that_the_files_need_are_named(self) -> None:
        complete = analysis("photo.jpg", {**TAKEN, **PLACE})
        for case, results, expected in (
            ("complete", [complete], {}),
            ("no position", [complete, analysis("indoors.jpg", TAKEN)], {"GPS ergänzen": 1}),
            ("no date", [complete, analysis("scan.jpg", PLACE)], {"Dateien ansehen": 1}),
            ("date in the name", [complete, analysis("20261224_180000.jpg", PLACE)], {}),
            (
                "pair",
                [analysis("IMG_0001.jpg", {**TAKEN, **PLACE}), analysis("IMG_E0001.jpg", {**TAKEN, **PLACE})],
                {"Paare aufräumen": 1},
            ),
        ):
            with self.subTest(case):
                self.assertEqual(self._steps(*results), expected)

    def test_a_tool_opens_instead_of_the_run(self) -> None:
        window = self._window()
        self.addCleanup(window.close)
        window.roots = [ROOT]
        window.results = [analysis("indoors.jpg", TAKEN)]
        window.plans = build_plans(window.results, window.settings_model)

        def click_the_tool(confirmation: RunConfirmation) -> int:
            next(b for b in confirmation.findChildren(QPushButton) if b.text() == "GPS ergänzen").click()
            return confirmation.result()

        with (
            patch.object(RunConfirmation, "exec", click_the_tool),
            patch.object(window, "open_gps_repair") as open_gps_repair,
            patch.object(window, "_start_worker") as start_worker,
        ):
            window.run_all()
        open_gps_repair.assert_called_once_with()
        start_worker.assert_not_called()

    def test_the_question_can_be_answered_with_the_keyboard(self) -> None:
        for steps in ([], [self._any_step()]):
            confirmation = RunConfirmation(None, "", "", steps)
            default = next(b for b in confirmation.findChildren(QPushButton) if b.isDefault())
            self.assertEqual(default.text(), "Trotzdem verarbeiten" if steps else "Verarbeiten")
            default.click()
            self.assertEqual(confirmation.result(), RunConfirmation.DialogCode.Accepted)
            self.assertIsNone(confirmation.chosen_step)

    @staticmethod
    def _any_step() -> ManualStep:
        return ManualStep(Icon.PAIRS, "Paare", 1, "Paare aufräumen", lambda: None)


class ViewButtonTests(WindowTestCase):
    def test_visible_button_opens_the_menu_of_the_table_header(self) -> None:
        window = self._window()
        self.addCleanup(window.close)
        texts: list[str] = []
        with patch(
            "vmp.gui.main.table.view.QMenu.exec", lambda menu, _at: texts.extend(a.text() for a in menu.actions())
        ):
            window.findChild(QToolButton, "viewButton").click()
        self.assertIn("Hoch- und Querformat zeigen", texts)
        self.assertIn("Datei", texts)
