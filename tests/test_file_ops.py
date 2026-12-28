"""Preservation tests for destination races and interrupted transfers."""

import errno
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from vmp.core import file_access, file_ops
from vmp.core.file_access import reading
from vmp.core.models import ApplyMode, AppSettings, MediaItem, MediaKind, MediaPlan, RawMetadata
from vmp.metadata import analyze_item
from vmp.pipeline.apply_item import ApplyOutcome, ApplyRun, apply_one_plan
from vmp.planner import build_plans


class ReplacingWhileReadingTests(unittest.TestCase):
    """Windows neither replaces nor renames a file that a preview has open."""

    def _outcome_after_waiting(self, plan: MediaPlan, run: ApplyRun, meanwhile: Callable[[], None]) -> ApplyOutcome:
        """Apply a plan while its source is being read, and do something as soon as the run waits for that."""
        source = plan.analysis.item.path
        with ThreadPoolExecutor(1) as pool:
            with reading(source):
                future = pool.submit(apply_one_plan, plan, run)
                deadline = time.monotonic() + 5
                while source not in file_access._REPLACED:
                    self.assertFalse(future.done() or time.monotonic() > deadline, "The run did not wait.")
                    time.sleep(0.001)
                meanwhile()
            return future.result(timeout=10)

    def _outcomes(self, meanwhile: Callable[[Path], None], is_cancelled: Callable[[], bool] = lambda: False):
        """Yield the outcome of a renamed and of a rewritten file, with the contents of the source before."""
        for mode in (ApplyMode.RENAME_ONLY, ApplyMode.FULL_NORMALIZE):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                source = Path(tmp) / "20240712_141516_x.jpg"
                Image.new("RGB", (16, 16)).save(source)
                item = MediaItem(source, Path(tmp), MediaKind.IMAGE)
                settings = AppSettings(skip_backup=True)
                settings.metadata.apply_mode = mode
                tags = {"ExifIFD:DateTimeOriginal": "2024:07:12 14:15:16"}
                analysis = analyze_item(item, RawMetadata(str(source), tags), settings.metadata)
                plan = build_plans([analysis], settings)[0]
                self.assertNotEqual(plan.final_path, source)
                run = ApplyRun("run", settings, is_cancelled)
                with (
                    patch("vmp.pipeline.apply_item.encode_media", return_value=False),
                    patch("vmp.pipeline.apply_item.write_metadata"),
                ):
                    yield source, self._outcome_after_waiting(plan, run, lambda source=source: meanwhile(source))

    def test_a_file_is_replaced_once_its_preview_is_read(self) -> None:
        for source, outcome in self._outcomes(lambda _source: None):
            self.assertEqual(outcome.errors, [])
            self.assertTrue(outcome.changed)
            self.assertTrue(outcome.final_path.is_file())
            self.assertFalse(source.exists())

    def test_an_external_edit_during_the_wait_survives(self) -> None:
        for source, outcome in self._outcomes(lambda source: source.write_bytes(b"external edit")):
            self.assertIn("Source changed", outcome.errors[0])
            self.assertEqual(source.read_bytes(), b"external edit")

    def test_nothing_is_replaced_after_an_abort_during_the_wait(self) -> None:
        aborted = threading.Event()
        for source, outcome in self._outcomes(lambda _source: aborted.set(), aborted.is_set):
            self.assertFalse(outcome.changed)
            self.assertEqual([path for path in source.parent.rglob("*") if path.is_file()], [source])
            aborted.clear()

    def test_two_writers_never_have_the_same_file_at_once(self) -> None:
        path, inside, most = Path("photo.jpg"), [], []

        def write() -> None:
            with file_access.replacing(path):
                inside.append(1)
                most.append(len(inside))
                time.sleep(0.005)
                inside.pop()

        with ThreadPoolExecutor(4) as pool:
            for future in [pool.submit(write) for _ in range(8)]:
                future.result(timeout=5)
        self.assertEqual(max(most), 1)
        self.assertFalse(file_access._REPLACED)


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

    def test_cross_volume_move_keeps_a_source_that_was_edited_while_it_was_copied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source, target = Path(tmp) / "source.jpg", Path(tmp) / "target.jpg"
            source.write_bytes(b"original")

            def copy_and_edit(copied: Path, destination: Path) -> None:
                destination.write_bytes(copied.read_bytes())
                copied.write_bytes(b"a newer version")

            with (
                patch.object(file_ops, "_rename_no_replace", side_effect=OSError(errno.EXDEV, "other volume")),
                patch.object(file_ops, "copy_no_replace", side_effect=copy_and_edit),
                self.assertRaisesRegex(OSError, "Source changed"),
            ):
                file_ops.move_no_replace(source, target)
            self.assertEqual(source.read_bytes(), b"a newer version")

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
