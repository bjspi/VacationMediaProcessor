"""Settings isolation at the GUI/pipeline boundary."""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication

from vmp.core.models import AppSettings, PipelineReport
from vmp.gui.main.window import MainWindow
from vmp.gui.workers import (
    ApplyWorker,
    GpsRepairWorker,
    JpegMaintenanceWorker,
    ScanWorker,
)


class WorkerSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_all_workers_snapshot_nested_settings_before_start(self) -> None:
        for factory in (
            lambda settings: ScanWorker([], set(), settings),
            lambda settings: ApplyWorker(Path.cwd(), [], settings),
            lambda settings: JpegMaintenanceWorker(Path.cwd(), settings),
            lambda settings: GpsRepairWorker([], settings, True),
        ):
            settings = AppSettings()
            worker = factory(settings)
            with self.subTest(worker=type(worker).__name__):
                settings.skip_backup = True
                settings.images.jpeg_quality = 10
                settings.tools.exiftool = "changed-tool"
                self.assertFalse(worker._settings.skip_backup)
                self.assertEqual(worker._settings.images.jpeg_quality, 83)
                self.assertEqual(worker._settings.tools.exiftool, "exiftool")

    def test_apply_keeps_snapshot_when_gui_settings_change_during_run(self) -> None:
        settings = AppSettings()
        worker = ApplyWorker(Path.cwd(), [], settings)
        observed = []

        def apply(root, plans, run_settings, *callbacks):
            settings.skip_backup = True
            settings.images.jpeg_quality = 10
            observed.append((run_settings.skip_backup, run_settings.images.jpeg_quality))
            return PipelineReport(run_id="test")

        with patch("vmp.gui.workers.apply_plans", side_effect=apply) as pipeline:
            worker.run()
        pipeline.assert_called_once()
        self.assertEqual(observed, [(False, 83)])

    def test_busy_window_disables_workflow_and_defers_refresh(self) -> None:
        with (
            patch("vmp.gui.main.window.load_settings", return_value=AppSettings()),
            patch("vmp.gui.main.window.configure_logging", return_value=Path("log.txt")),
            patch("vmp.gui.main.window.setup_gui_logging"),
            patch("vmp.gui.main.window.resolve_executable", return_value="tool"),
            patch("vmp.gui.main.settings_flow.save_settings"),
        ):
            window = MainWindow()
            try:
                window._set_busy(True)
                self.assertFalse(window.workflow.run.skip_backup_check.isEnabled())
                self.assertFalse(window.workflow.images.quality_spin.isEnabled())
                with (
                    patch.object(window, "_has_running_work", return_value=True),
                    patch.object(window, "_sync_settings_from_ui") as sync,
                    patch.object(window, "_refresh_plans_from_results") as refresh,
                ):
                    window._apply_workflow_refresh()
                sync.assert_not_called()
                refresh.assert_not_called()
                window._set_busy(False)
                self.assertTrue(window.workflow.run.skip_backup_check.isEnabled())
            finally:
                window.close()
