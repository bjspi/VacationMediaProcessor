"""Cleanup and rename modes perform only their advertised changes."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from vmp.core.file_times import set_windows_creation_time
from vmp.core.models import (
    ActionKind,
    ApplyMode,
    AppSettings,
    MediaItem,
    MediaKind,
    PlanStatus,
    RawMetadata,
)
from vmp.core.processes import run_process
from vmp.metadata import analyze_item, metadata_write_tags
from vmp.pipeline.apply_item import ApplyRun, apply_one_plan
from vmp.planner import build_plans


def make_plan(source, settings, kind=MediaKind.IMAGE):
    item = MediaItem(source, source.parent, kind)
    raw = RawMetadata(str(source), {"ExifIFD:DateTimeOriginal": "2024:07:12 14:15:16"})
    return build_plans([analyze_item(item, raw, settings.metadata)], settings)[0]


class ApplyModeTests(unittest.TestCase):
    def test_cleanup_plans_keep_exact_filename_for_images_videos_and_done_files(self) -> None:
        for mode in (ApplyMode.SAMSUNG_CLEANUP, ApplyMode.GPS_CLEANUP):
            for name, kind in (("Original.JPEG", MediaKind.IMAGE), ("Clip.MOV", MediaKind.VIDEO)):
                for status in (PlanStatus.OK, PlanStatus.DONE):
                    with self.subTest(mode=mode, name=name, status=status):
                        settings = AppSettings()
                        settings.metadata.apply_mode = mode
                        source = Path.cwd() / name
                        analysis = make_plan(source, settings, kind).analysis
                        analysis.status = status
                        plan = build_plans([analysis], settings)[0]
                        self.assertEqual(plan.final_path, source)
                        self.assertEqual([a.kind for a in plan.actions], [ActionKind.METADATA_NORMALIZE])
                        self.assertNotIn("normalisieren", plan.actions[0].description)

    def test_samsung_cleanup_leaves_hdr_and_depth_data_of_other_brands_alone(self) -> None:
        for make, is_cleaned in (("samsung", True), ("Google", False)):
            tags = {"IFD0:Make": make, "XMP-hdrgm:Version": "1.0", "XMP-GDepth:Format": "RangeInverse"}
            item = MediaItem(Path("a.jpg"), Path(), MediaKind.IMAGE)
            settings = AppSettings().metadata
            result = analyze_item(item, RawMetadata("a.jpg", tags), settings)
            with self.subTest(make=make):
                settings.apply_mode = ApplyMode.SAMSUNG_CLEANUP
                self.assertEqual(bool(metadata_write_tags(result, settings)[1]), is_cleaned)
                settings.apply_mode = ApplyMode.GPS_CLEANUP
                gps_tags = {"GPS:GPSDateStamp", "GPS:GPSTimeStamp"}
                self.assertEqual(set(metadata_write_tags(result, settings)[1]) > gps_tags, is_cleaned)

    def test_gps_cleanup_keeps_a_zone_that_only_the_satellites_tell(self) -> None:
        tags = {
            "ExifIFD:DateTimeOriginal": "2025:11:17 12:13:04",
            "GPS:GPSDateStamp": "2025:11:17",
            "GPS:GPSTimeStamp": "11:12:50",
        }
        settings = AppSettings().metadata
        settings.apply_mode = ApplyMode.GPS_CLEANUP
        item = MediaItem(Path("a.jpg"), Path(), MediaKind.IMAGE)
        for stated, expected in (({}, "+01:00"), ({"ExifIFD:OffsetTimeOriginal": "+01:00"}, None)):
            with self.subTest(stated=stated):
                result = analyze_item(item, RawMetadata("a.jpg", {**tags, **stated}), settings)
                self.assertEqual(metadata_write_tags(result, settings)[0].get("EXIF:OffsetTimeOriginal"), expected)

    def test_rename_only_preserves_contents_and_times_without_writing_or_decoding(self) -> None:
        for skip_backup in (False, True):
            with self.subTest(skip_backup=skip_backup), tempfile.TemporaryDirectory() as tmp:
                source = Path(tmp) / "Clip.MOV"
                original = b"Unmodified container and metadata"
                source.write_bytes(original)
                os.utime(source, (1_600_000_000, 1_600_000_100))
                before = source.stat()
                settings = AppSettings(skip_backup=skip_backup)
                settings.metadata.apply_mode = ApplyMode.RENAME_ONLY
                plan = make_plan(source, settings, MediaKind.VIDEO)
                self.assertEqual([a.kind for a in plan.actions], [ActionKind.RENAME])
                with (
                    patch("vmp.pipeline.apply_item.write_metadata") as write,
                    patch("vmp.pipeline.apply_item.validate_media_output") as validate,
                ):
                    outcome = apply_one_plan(plan, ApplyRun("test", settings))
                self.assertTrue(outcome.changed, outcome.errors)
                write.assert_not_called()
                validate.assert_not_called()
                after = plan.final_path.stat()
                self.assertEqual(after.st_mtime_ns, before.st_mtime_ns)
                if os.name == "nt":
                    self.assertEqual(after.st_ctime_ns, before.st_ctime_ns)
                self.assertEqual(plan.final_path.read_bytes(), original)
                self.assertFalse(source.exists())

    def test_date_only_rename_is_a_noop_and_cleanup_keeps_review(self) -> None:
        settings = AppSettings()
        source = Path.cwd() / "photo.jpg"
        analysis = make_plan(source, settings).analysis
        analysis.resolved.local_date_only = True
        for mode in (ApplyMode.RENAME_ONLY, ApplyMode.SAMSUNG_CLEANUP, ApplyMode.GPS_CLEANUP):
            settings.metadata.apply_mode = mode
            plan = build_plans([analysis], settings)[0]
            self.assertFalse(any(a.kind == ActionKind.RENAME for a in plan.actions))
            if mode == ApplyMode.RENAME_ONLY:
                self.assertIsNone(plan.final_path)
                self.assertEqual(plan.actions, [])
            else:
                self.assertEqual(plan.final_path, source)
                self.assertTrue(any(a.kind == ActionKind.REVIEW for a in plan.actions))


@unittest.skipUnless(shutil.which("exiftool"), "ExifTool is required")
class CleanupRoundtripTests(unittest.TestCase):
    def test_cleanup_preserves_capture_metadata_name_pixels_and_filesystem_times(self) -> None:
        for mode in (ApplyMode.SAMSUNG_CLEANUP, ApplyMode.GPS_CLEANUP):
            for set_dates in (False, True):
                with self.subTest(mode=mode, set_dates=set_dates), tempfile.TemporaryDirectory() as tmp:
                    source = Path(tmp) / "Original.JPEG"
                    Image.new("RGB", (32, 24), "red").save(source)
                    run_process(
                        [
                            "exiftool",
                            "-overwrite_original",
                            "-DateTimeOriginal=2024:07:12 14:15:16",
                            "-CreateDate=2024:07:13 14:15:16",
                            "-UserComment=Original comment",
                            "-GPSDateStamp=2024:07:12",
                            "-GPSTimeStamp=12:15:16",
                            str(source),
                        ]
                    )
                    with Image.open(source) as image:
                        original_pixels = image.tobytes()
                    os.utime(source, (1_600_000_000, 1_600_000_100))
                    if os.name == "nt":
                        set_windows_creation_time(source, 1_500_000_000)
                    before = source.stat()
                    self.assertEqual(before.st_mtime, 1_600_000_100)
                    settings = AppSettings(skip_backup=True)
                    settings.metadata.apply_mode = mode
                    settings.metadata.set_filesystem_dates = set_dates
                    outcome = apply_one_plan(make_plan(source, settings), ApplyRun("test", settings))
                    self.assertTrue(outcome.changed, outcome.errors)
                    self.assertEqual(outcome.final_path, source)
                    after = source.stat()
                    self.assertEqual(after.st_mtime_ns, before.st_mtime_ns)
                    self.assertEqual(after.st_atime_ns, before.st_atime_ns)
                    if os.name == "nt":
                        self.assertAlmostEqual(after.st_ctime, before.st_ctime, places=5)
                    tags = json.loads(run_process(["exiftool", "-j", str(source)]).stdout)[0]
                    self.assertEqual(tags["DateTimeOriginal"], "2024:07:12 14:15:16")
                    self.assertEqual(tags["CreateDate"], "2024:07:13 14:15:16")
                    self.assertEqual(tags["UserComment"], "Original comment")
                    self.assertEqual("GPSDateStamp" in tags, mode == ApplyMode.SAMSUNG_CLEANUP)
                    self.assertEqual("GPSTimeStamp" in tags, mode == ApplyMode.SAMSUNG_CLEANUP)
                    with Image.open(source) as image:
                        self.assertEqual(image.tobytes(), original_pixels)
