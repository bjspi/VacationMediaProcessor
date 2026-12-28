"""Tests for the question before a run and its reminder of the manual tools."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QPushButton, QToolButton

from tests.main_window import WindowTestCase
from vmp.core.i18n import tr
from vmp.core.models import AnalysisResult, AppSettings, MediaItem, MediaKind, MetadataSettings, RawMetadata
from vmp.gui.common.icons import Icon
from vmp.gui.common.widgets import OptionsMenu
from vmp.gui.main.run_confirmation import ManualStep, RunConfirmation, open_steps
from vmp.gui.main.table.columns import COLUMNS
from vmp.metadata import analyze_item
from vmp.planner import build_plans

ROOT = Path("C:/trip")
TAKEN = {"EXIF:DateTimeOriginal": "2026:12:24 18:00:00"}
PLACE = {"Composite:GPSLatitude": 43.77, "Composite:GPSLongitude": 11.26}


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


class ViewMenuTests(WindowTestCase):
    """The menu for columns and previews, opened with the button above the table."""

    def test_button_opens_the_menu(self) -> None:
        window = self._window()
        self.addCleanup(window.close)
        with patch.object(window.table, "open_view_menu") as open_view_menu:
            window.findChild(QToolButton, "viewButton").click()
        open_view_menu.assert_called_once()

    def test_menu_stays_open_and_up_to_date_while_options_are_switched(self) -> None:
        settings = AppSettings()
        window = self._window(settings)
        self.addCleanup(window.close)
        window.show()

        def switch_options(menu: OptionsMenu, position: QPoint) -> None:
            menu.popup(position)
            entries = {action.text(): action for action in menu.actions()}

            def click(text: str) -> None:
                QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(entries[text]).center())
                self.assertTrue(menu.isVisible(), text)

            whole = entries["Hoch- und Querformat zeigen"]
            click(whole.text())
            self.assertTrue(settings.table_previews_whole)
            click("Vorschaubilder")
            self.assertFalse(whole.isEnabled())
            click(whole.text())
            self.assertTrue(settings.table_previews_whole, "a disabled entry does nothing")
            menu.setActiveAction(entries["Vorschaubilder"])
            QTest.keyClick(menu, Qt.Key.Key_Space)
            self.assertTrue(menu.isVisible())
            self.assertTrue(whole.isEnabled())

            columns = [entries[tr(spec.title)] for spec in COLUMNS.values()]
            for action in columns:
                if action.isChecked():
                    click(action.text())
            self.assertEqual([action.isEnabled() for action in columns if action.isChecked()], [False])
            menu.close()

        with patch.object(OptionsMenu, "exec", switch_options):
            window.table.open_view_menu(QPoint())
