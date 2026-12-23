"""Preservation tests for destination races and interrupted transfers."""

import errno
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from vmp.core import file_ops
from vmp.core.models import ApplyMode, AppSettings, MediaItem, MediaKind, RawMetadata
from vmp.metadata import analyze_item
from vmp.pipeline.apply_item import ApplyRun, apply_one_plan
from vmp.planner import build_plans


class NoReplaceTests(unittest.TestCase):
    def test_occupied_targets_never_overwrite_source_or_destination(self) -> None:
        for operation in (file_ops.copy_no_replace, file_ops.move_no_replace):
            for directory in (False, True):
                with (
                    self.subTest(operation=operation.__name__, directory=directory),
                    tempfile.TemporaryDirectory() as tmp,
                ):
                    source, target = Path(tmp) / "source.jpg", Path(tmp) / "target.jpg"
                    source.write_bytes(b"original")
                    if directory:
                        target.mkdir()
                        foreign = target / "source.jpg"
                    else:
                        foreign = target
                    foreign.write_bytes(b"unrelated")
                    with self.assertRaises(OSError):
                        operation(source, target)
                    self.assertEqual(source.read_bytes(), b"original")
                    self.assertEqual(foreign.read_bytes(), b"unrelated")

    def test_target_appearing_at_publication_is_preserved(self) -> None:
        for operation in (file_ops.copy_no_replace, file_ops.move_no_replace):
            with self.subTest(operation=operation.__name__), tempfile.TemporaryDirectory() as tmp:
                source, target = Path(tmp) / "source.jpg", Path(tmp) / "target.jpg"
                source.write_bytes(b"original")
                publish = file_ops._rename_no_replace

                def race(src, dst, publish=publish):
                    dst.write_bytes(b"arrived during transfer")
                    publish(src, dst)

                with patch.object(file_ops, "_rename_no_replace", side_effect=race), self.assertRaises(OSError):
                    operation(source, target)
                self.assertEqual(source.read_bytes(), b"original")
                self.assertEqual(target.read_bytes(), b"arrived during transfer")
                self.assertEqual(len(list(Path(tmp).iterdir())), 2)

    def test_cross_volume_move_copies_before_removing_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source, target = Path(tmp) / "source.jpg", Path(tmp) / "target.jpg"
            source.write_bytes(b"original")
            publish = file_ops._rename_no_replace
            observations = []

            def cross_volume(src, dst):
                if src == source:
                    raise OSError(errno.EXDEV, "Different devices")
                observations.append(source.exists())
                publish(src, dst)

            with patch.object(file_ops, "_rename_no_replace", side_effect=cross_volume):
                file_ops.move_no_replace(source, target)
            self.assertEqual(observations, [True])
            self.assertEqual(target.read_bytes(), b"original")
            self.assertFalse(source.exists())

    def test_failed_copy_never_publishes_a_partial_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source, target = Path(tmp) / "source.jpg", Path(tmp) / "target.jpg"
            source.write_bytes(b"original")

            def interrupted_copy(src, dst):
                dst.write_bytes(b"partial")
                raise OSError("Disk full")

            with patch.object(file_ops.shutil, "copy2", side_effect=interrupted_copy), self.assertRaises(OSError):
                file_ops.copy_no_replace(source, target)
            self.assertEqual(source.read_bytes(), b"original")
            self.assertFalse(target.exists())
            self.assertEqual(list(Path(tmp).iterdir()), [source])

    def test_apply_rejects_a_racing_target_even_with_backups_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "IMG_1234.jpg"
            Image.new("RGB", (32, 32), "red").save(source)
            original = source.read_bytes()
            settings = AppSettings()
            settings.metadata.apply_mode = ApplyMode.RENAME_ONLY
            settings.metadata.set_filesystem_dates = False
            item = MediaItem(source, root, MediaKind.IMAGE)
            result = analyze_item(
                item, RawMetadata(str(source), {"ExifIFD:DateTimeOriginal": "2024:07:12 14:15:16"}), settings.metadata
            )
            plan = build_plans([result], settings)[0]

            def race(src, dst):
                dst.write_bytes(b"unrelated")
                file_ops.move_no_replace(src, dst)

            with patch("vmp.pipeline.apply_item.move_no_replace", side_effect=race):
                outcome = apply_one_plan(plan, ApplyRun("test", settings))
            self.assertFalse(outcome.changed)
            self.assertTrue(outcome.errors)
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(plan.final_path.read_bytes(), b"unrelated")
            self.assertEqual(outcome.backup_path.read_bytes(), original)
