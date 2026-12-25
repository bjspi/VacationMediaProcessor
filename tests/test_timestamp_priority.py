"""Capture evidence outranks edit dates and filename heuristics."""

import unittest
from datetime import datetime, timedelta
from pathlib import Path

from vmp.core.models import AppSettings, MediaItem, MediaKind, PlanStatus, RawMetadata
from vmp.metadata import analyze_item

_CLIP_WITHOUT_ZONE = {
    "QuickTime:CreateDate": "2025:01:16 09:06:16",
    "Track1:MediaCreateDate": "2025:01:16 09:06:16",
    "QuickTime:ModifyDate": "2025:01:16 09:06:34",
    "Track1:TrackModifyDate": "2025:01:16 09:06:34",
    "Track1:MediaModifyDate": "2025:01:16 09:06:34",
}


def _analyze(tags, name="photo.jpg", kind=MediaKind.IMAGE):
    root = Path.cwd()
    item = MediaItem(root / name, root, kind)
    return analyze_item(item, RawMetadata(str(item.path), tags), AppSettings().metadata)


class CapturePriorityTests(unittest.TestCase):
    def test_original_date_beats_create_date_in_both_exif_group_formats(self) -> None:
        for group in ("EXIF", "ExifIFD"):
            for original, created in (
                ("2024:07:12 12:00:00", "2024:07:14 12:00:00"),
                ("2024-07-12T12:00:00", "2024-07-14T12:00:00"),
            ):
                with self.subTest(group=group, original=original):
                    result = _analyze(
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
                result = _analyze({key: "2024:07:12 10:15:16"}, "20240713_141516.mp4", MediaKind.VIDEO)
                self.assertEqual(result.resolved.local_dt, datetime(2024, 7, 12, 10, 15, 16))
                self.assertIn(key, result.resolved.local_sources)

    def test_subsecond_original_beats_subsecond_create_date(self) -> None:
        result = _analyze(
            {
                "Composite:SubSecDateTimeOriginal": "2024:07:12 12:00:00.450+02:00",
                "Composite:SubSecCreateDate": "2024:07:14 12:00:00.900+02:00",
            }
        )
        self.assertEqual(result.resolved.local_dt, datetime(2024, 7, 12, 12, 0, 0, 450000))

    def test_cross_value_inference_cannot_shift_capture_within_sanity_tolerance(self) -> None:
        result = _analyze(
            {
                "ExifIFD:DateTimeOriginal": "2024:07:12 12:00:00",
                "ExifIFD:CreateDate": "2024:07:12 12:02:00+02:00",
            }
        )
        self.assertEqual(result.resolved.local_dt, datetime(2024, 7, 12, 12))

    def test_spread_inference_cannot_replace_a_real_capture_time(self) -> None:
        result = _analyze(
            {
                "ExifIFD:DateTimeOriginal": "2024:07:12 12:00:00",
                "QuickTime:CreateDate": "2024:07:12 12:00:00",
                "IFD0:ModifyDate": "2024:07:12 13:00:00",
            }
        )
        self.assertEqual(result.resolved.local_dt, datetime(2024, 7, 12, 12))
        self.assertEqual(result.resolved.offset, timedelta(0))

    def test_merged_date_sources_keep_original_priority(self) -> None:
        result = _analyze(
            {
                "ExifIFD:CreateDate": "2024:07:12 12:00:00",
                "ExifIFD:DateTimeOriginal": "2024:07:12 12:00:00",
                "Composite:SubSecCreateDate": "2024:07:14 12:00:00.100",
            }
        )
        self.assertEqual(result.resolved.local_dt, datetime(2024, 7, 12, 12))


class RealDeviceTagTests(unittest.TestCase):
    """Tag combinations as phones, action cameras and messengers really write them."""

    def test_clip_edited_on_the_phone_keeps_its_stated_zone(self) -> None:
        exported_later = {
            "QuickTime:CreateDate": "2026:05:02 10:40:10",
            "Track1:MediaCreateDate": "2026:05:02 10:40:10",
        }
        resolved = _analyze(
            {**exported_later, "Keys:CreationDate": "2026:05:02 12:26:27+02:00"}, "a.mov", MediaKind.VIDEO
        ).resolved
        self.assertEqual(resolved.local_dt, datetime(2026, 5, 2, 12, 26, 27))
        self.assertEqual(resolved.offset, timedelta(hours=2))
        self.assertEqual(resolved.utc_dt, datetime(2026, 5, 2, 10, 26, 27))

    def test_utc_is_the_same_moment_as_the_local_time(self) -> None:
        """Samsung finishes the container a few seconds after the start in the file name."""
        tags = {"QuickTime:CreateDate": "2025:12:21 13:04:26", "Keys:SamsungAndroidUtcOffset": "+0700"}
        resolved = _analyze(tags, "20251221_200422.mp4", MediaKind.VIDEO).resolved
        self.assertEqual(resolved.local_dt, datetime(2025, 12, 21, 20, 4, 22))
        self.assertEqual(resolved.utc_dt, datetime(2025, 12, 21, 13, 4, 22))

    def test_renamed_samsung_clip_starts_before_its_container_date(self) -> None:
        """Phones and messengers rename clips; then only the date at the end of the recording is left."""
        tags = {
            "QuickTime:CreateDate": "2026:01:10 04:16:23",
            "Keys:SamsungAndroidUtcOffset": "+0800",
            "QuickTime:Duration": "7.61 s",
        }
        started = datetime(2026, 1, 10, 12, 16, 15)
        resolved = _analyze(tags, "BCYW5703.MP4", MediaKind.VIDEO).resolved
        self.assertEqual((resolved.local_dt, resolved.utc_dt), (started, started - timedelta(hours=8)))

        written = {"QuickTime:CreateDate": "2026:01:10 04:16:15", "Keys:CreationDate": "2026:01:10 12:16:15+08:00"}
        self.assertEqual(_analyze({**tags, **written}, "a.mp4", MediaKind.VIDEO).resolved.local_dt, started)
        apple = {"QuickTime:CreateDate": "2026:01:10 04:16:23", "QuickTime:Duration": "7.61 s"}
        apple_clip = _analyze({**apple, "Keys:TimeZone": "+0800"}, "a.mp4", MediaKind.VIDEO)
        self.assertEqual(apple_clip.resolved.local_dt, datetime(2026, 1, 10, 12, 16, 23))

    def test_name_in_utc_does_not_replace_the_right_time_in_the_container(self) -> None:
        tags = {"QuickTime:CreateDate": "2026:05:05 09:00:00", "Keys:SamsungAndroidUtcOffset": "+0200"}
        result = _analyze(tags, "20260505_090000.mp4", MediaKind.VIDEO)
        self.assertEqual(result.resolved.local_dt, datetime(2026, 5, 5, 11))
        self.assertEqual(result.resolved.utc_dt, datetime(2026, 5, 5, 9))
        self.assertEqual(result.warnings, [])

    def test_calculated_zone_has_no_seconds(self) -> None:
        tags = {"UserData:DateTimeOriginal": "2026:05:05 14:00:07", "QuickTime:CreateDate": "2026:05:05 12:00:00"}
        resolved = _analyze(tags, "a.mp4", MediaKind.VIDEO).resolved
        self.assertEqual(resolved.offset, timedelta(hours=2))
        self.assertEqual(resolved.utc_dt, datetime(2026, 5, 5, 12, 0, 7))

    def test_file_date_supplies_the_zone_of_a_clip_without_one(self) -> None:
        file_date = {"System:FileModifyDate": "2025:01:16 17:06:16+01:00"}
        resolved = _analyze({**_CLIP_WITHOUT_ZONE, **file_date}, "a.mp4", MediaKind.VIDEO).resolved
        self.assertEqual(resolved.local_dt, datetime(2025, 1, 16, 17, 6, 16))
        self.assertEqual(resolved.offset, timedelta(hours=8))

    def test_file_date_of_the_same_instant_proves_no_zone(self) -> None:
        file_date = {"System:FileModifyDate": "2025:01:16 10:06:16+01:00"}
        result = _analyze({**_CLIP_WITHOUT_ZONE, **file_date}, "a.mp4", MediaKind.VIDEO)
        self.assertEqual(result.resolved.local_dt, datetime(2025, 1, 16, 9, 6, 16))
        self.assertIsNone(result.resolved.offset)
        self.assertEqual(result.status, PlanStatus.WARN)

    def test_gps_placeholder_without_fix_is_no_conflict(self) -> None:
        tags = {
            "Composite:SubSecDateTimeOriginal": "2026:05:05 21:53:16.630+02:00",
            "GPS:GPSDateStamp": "1970:01:01",
            "GPS:GPSTimeStamp": "00:00:00",
        }
        self.assertEqual(_analyze(tags).warnings, [])
