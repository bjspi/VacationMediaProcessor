"""Generated folders remain excluded, including directly selected backups."""

import tempfile
import unittest
from pathlib import Path

from vmp.core.discovery import discover_media


class GeneratedFolderTests(unittest.TestCase):
    def test_all_generated_and_hidden_directories_are_pruned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for name in (
                "_VacationMediaProcessor_PairCleanup",
                "_vacationmediaprocessor_backup",
                "_VacationMediaProcessor_FutureTool",
                ".hidden",
            ):
                directory = root / name / "nested"
                directory.mkdir(parents=True)
                (directory / "original.jpg").write_bytes(b"untouched")
            visible = root / "trip"
            visible.mkdir()
            (visible / "photo.jpg").write_bytes(b"media")
            self.assertEqual([item.path for item in discover_media(root)], [visible / "photo.jpg"])

    def test_directly_selected_backup_run_is_excluded_in_both_scan_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            backup = Path(tmp) / "_VacationMediaProcessor_PairCleanup"
            run = backup / "trip"
            run.mkdir(parents=True)
            (run / "original.jpg").write_bytes(b"untouched")
            for folder in (backup, run):
                for recursive in (False, True):
                    with self.subTest(folder=folder.name, recursive=recursive):
                        self.assertEqual(discover_media(folder, recursive=recursive), [])

    def test_prefix_on_a_file_does_not_hide_an_ordinary_media_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            path = root / "_VacationMediaProcessor_photo.jpg"
            path.write_bytes(b"media")
            self.assertEqual([item.path for item in discover_media(root, recursive=False)], [path])

    def test_numbered_name_comes_after_the_plain_one(self) -> None:
        """Names are given out in this order; otherwise a correction would swap those of two versions."""
        names = ["20260531_133543.jpg", "20260531_133543-2.jpg", "20260531_133543-2.mp4", "b.jpg"]
        with tempfile.TemporaryDirectory() as tmp:
            for name in reversed(names):
                (Path(tmp) / name).touch()
            self.assertEqual([item.path.name for item in discover_media(Path(tmp))], names)
