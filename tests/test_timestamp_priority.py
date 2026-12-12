"""Capture evidence outranks edit dates and filename heuristics."""

import unittest
from datetime import datetime, timedelta
from pathlib import Path

from vmp.core.models import AppSettings, MediaItem, MediaKind, RawMetadata
from vmp.metadata import analyze_item


class CapturePriorityTests(unittest.TestCase):
    def _analyze(self, tags, name="photo.jpg", kind=MediaKind.IMAGE):
        root = Path.cwd()
        item = MediaItem(root / name, root, kind)
        return analyze_item(item, RawMetadata(str(item.path), tags), AppSettings().metadata)

    def test_original_date_beats_create_date_in_both_exif_group_formats(self) -> None:
        for group in ("EXIF", "ExifIFD"):
            for original, created in (
                ("2024:07:12 12:00:00", "2024:07:14 12:00:00"),
                ("2024-07-12T12:00:00", "2024-07-14T12:00:00"),
            ):
                with self.subTest(group=group, original=original):
                    result = self._analyze(
                        {
                            f"{group}:DateTimeOriginal": original,
                            f"{group}:CreateDate": created,
                            "IFD0:ModifyDate": created,
                        }
                    )
                    self.assertEqual(result.resolved.local_dt, datetime(2024, 7, 12, 12))
                    self.assertTrue(any("Conflicting local" in warning for warning in result.warnings))

    def test_real_video_capture_without_offset_beats_filename(self) -> None:
        for key in ("UserData:DateTimeOriginal", "Keys:CreationDate"):
            with self.subTest(key=key):
                result = self._analyze({key: "2024:07:12 10:15:16"}, "20240713_141516.mp4", MediaKind.VIDEO)
                self.assertEqual(result.resolved.local_dt, datetime(2024, 7, 12, 10, 15, 16))
                self.assertIn(key, result.resolved.local_sources)

    def test_subsecond_original_beats_subsecond_create_date(self) -> None:
        result = self._analyze(
            {
                "Composite:SubSecDateTimeOriginal": "2024:07:12 12:00:00.450+02:00",
                "Composite:SubSecCreateDate": "2024:07:14 12:00:00.900+02:00",
            }
        )
        self.assertEqual(result.resolved.local_dt, datetime(2024, 7, 12, 12, 0, 0, 450000))

    def test_cross_value_inference_cannot_shift_capture_within_sanity_tolerance(self) -> None:
        result = self._analyze(
            {
                "ExifIFD:DateTimeOriginal": "2024:07:12 12:00:00",
                "ExifIFD:CreateDate": "2024:07:12 12:02:00+02:00",
            }
        )
        self.assertEqual(result.resolved.local_dt, datetime(2024, 7, 12, 12))

    def test_spread_inference_cannot_replace_a_real_capture_time(self) -> None:
        result = self._analyze(
            {
                "ExifIFD:DateTimeOriginal": "2024:07:12 12:00:00",
                "QuickTime:CreateDate": "2024:07:12 12:00:00",
                "IFD0:ModifyDate": "2024:07:12 13:00:00",
            }
        )
        self.assertEqual(result.resolved.local_dt, datetime(2024, 7, 12, 12))
        self.assertEqual(result.resolved.offset, timedelta(0))

    def test_merged_date_sources_keep_original_priority(self) -> None:
        result = self._analyze(
            {
                "ExifIFD:CreateDate": "2024:07:12 12:00:00",
                "ExifIFD:DateTimeOriginal": "2024:07:12 12:00:00",
                "Composite:SubSecCreateDate": "2024:07:14 12:00:00.100",
            }
        )
        self.assertEqual(result.resolved.local_dt, datetime(2024, 7, 12, 12))
