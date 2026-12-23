"""Originals survive partial or cancelled metadata writes."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from vmp.core.models import AppSettings, MediaItem, MediaKind, RawMetadata
from vmp.metadata import analyze_item
from vmp.pipeline.apply_item import ApplyRun, apply_one_plan
from vmp.planner import build_plans


class MetadataWorkingCopyTests(unittest.TestCase):
    def _plan(self, root, settings, same_name=False):
        source = root / "IMG_1234.png"
        Image.new("RGB", (32, 32), "red").save(source)
        item = MediaItem(source, root, MediaKind.IMAGE)
        result = analyze_item(
            item, RawMetadata(str(source), {"ExifIFD:DateTimeOriginal": "2024:07:12 14:15:16"}), settings.metadata
        )
        plan = build_plans([result], settings)[0]
        if same_name:
            plan.final_path = source
        return plan

    def test_partial_write_failure_preserves_original_with_or_without_backup(self) -> None:
        for skip_backup in (False, True):
            with self.subTest(skip_backup=skip_backup), tempfile.TemporaryDirectory() as tmp:
                settings = AppSettings(skip_backup=skip_backup)
                plan = self._plan(Path(tmp), settings)
                source = plan.analysis.item.path
                original = source.read_bytes()
                written_paths = []

                def fail_after_write(analysis, path, run_settings, *, copy_from, written_paths=written_paths):
                    written_paths.append(path)
                    path.write_bytes(b"partial metadata rewrite")
                    raise RuntimeError("Metadata writer interrupted")

                with patch("vmp.pipeline.apply_item.write_metadata", side_effect=fail_after_write):
                    outcome = apply_one_plan(plan, ApplyRun("test", settings))
                self.assertEqual(len(written_paths), 1)
                self.assertNotEqual(written_paths[0], source)
                self.assertFalse(outcome.changed)
                self.assertTrue(outcome.errors)
                self.assertEqual(source.read_bytes(), original)
                self.assertFalse(plan.final_path.exists())
                if not skip_backup:
                    self.assertEqual(outcome.backup_path.read_bytes(), original)

    def test_cancellation_after_write_keeps_original(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = AppSettings(skip_backup=True)
            plan = self._plan(Path(tmp), settings, same_name=True)
            source = plan.analysis.item.path
            original = source.read_bytes()
            cancelled = False

            def write_and_cancel(analysis, path, run_settings, *, copy_from):
                nonlocal cancelled
                path.write_bytes(b"discarded working copy")
                cancelled = True

            with patch("vmp.pipeline.apply_item.write_metadata", side_effect=write_and_cancel):
                outcome = apply_one_plan(plan, ApplyRun("test", settings, lambda: cancelled))
            self.assertFalse(outcome.changed)
            self.assertEqual(source.read_bytes(), original)

    def test_success_publishes_the_written_copy(self) -> None:
        for same_name in (False, True):
            with self.subTest(same_name=same_name), tempfile.TemporaryDirectory() as tmp:
                settings = AppSettings(skip_backup=True)
                plan = self._plan(Path(tmp), settings, same_name=same_name)
                source = plan.analysis.item.path
                expected = source.read_bytes() + b"test metadata"

                def write(analysis, path, run_settings, *, copy_from, expected=expected):
                    path.write_bytes(expected)

                with patch("vmp.pipeline.apply_item.write_metadata", side_effect=write):
                    outcome = apply_one_plan(plan, ApplyRun("test", settings))
                self.assertTrue(outcome.changed, outcome.errors)
                self.assertEqual(plan.final_path.read_bytes(), expected)
                if not same_name:
                    self.assertFalse(source.exists())
