"""Corrected capture times: what they change in analyses, plans and tags."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from pathlib import Path

from vmp.core.models import (
    ActionKind,
    AnalysisResult,
    ApplyMode,
    AppSettings,
    Confidence,
    MediaItem,
    MediaKind,
    PlanStatus,
    RawMetadata,
)
from vmp.gui.times.scope import possible_scopes
from vmp.metadata import analyze_item, metadata_write_tags
from vmp.planner import build_plans
from vmp.timestamps.correction import correct_capture_time, take_back_correction

_ROOT = Path.cwd()
_TOLERANCE = 180
_TWO_HOURS = timedelta(hours=2)
_NEW_TIME = datetime(2026, 5, 5, 15, 0, 0)


def analyze(name: str, tags: dict[str, object], kind: MediaKind = MediaKind.IMAGE) -> AnalysisResult:
    """Return the analysis of a file that does not have to exist."""
    path = _ROOT / name
    return analyze_item(
        MediaItem(path, _ROOT, kind), RawMetadata(str(path), dict(tags)), AppSettings(skip_backup=True).metadata
    )


def correct(result: AnalysisResult, offset: timedelta | None = None) -> AnalysisResult:
    """Correct a time without choosing a zone, unless one is given."""
    return correct_capture_time(result, _NEW_TIME, offset, _TOLERANCE)


def planned_kinds(result: AnalysisResult, mode: ApplyMode = ApplyMode.FULL_NORMALIZE) -> list[ActionKind]:
    """Return the steps planned for a file."""
    settings = AppSettings()
    settings.metadata.apply_mode = mode
    return [action.kind for action in build_plans([result], settings)[0].actions]


class CorrectionTests(unittest.TestCase):
    def test_file_with_only_a_date_becomes_ready_and_gets_a_name(self) -> None:
        result = analyze("IMG-20260505-WA0001.jpg", {})
        self.assertEqual(result.status, PlanStatus.WARN)
        corrected = correct(result)
        self.assertEqual((corrected.status, corrected.resolved.confidence), (PlanStatus.OK, Confidence.HIGH))
        plan = build_plans([corrected], AppSettings())[0]
        self.assertEqual(plan.final_path, _ROOT / "20260505_150000.jpg")
        self.assertIn(ActionKind.WRITE_CORRECTED_TIME, [action.kind for action in plan.actions])

    def test_taking_back_restores_the_analysis_even_after_two_corrections(self) -> None:
        result = analyze("a.jpg", {"ExifIFD:DateTimeOriginal": "2026:05:05 14:00:00"})
        twice = correct_capture_time(correct(result), _NEW_TIME + _TWO_HOURS, None, _TOLERANCE)
        self.assertEqual(take_back_correction(twice), result)

    def test_stated_zone_is_kept_and_a_chosen_one_wins(self) -> None:
        result = analyze(
            "a.jpg", {"ExifIFD:DateTimeOriginal": "2026:05:05 14:00:00", "ExifIFD:OffsetTimeOriginal": "+02:00"}
        )
        kept, chosen = correct(result), correct(result, timedelta(hours=9))
        self.assertEqual((kept.resolved.offset, kept.resolved.utc_dt), (_TWO_HOURS, _NEW_TIME - _TWO_HOURS))
        self.assertEqual(chosen.resolved.utc_dt, _NEW_TIME - timedelta(hours=9))

    def test_chosen_zone_survives_the_next_correction(self) -> None:
        tags = {
            "ExifIFD:DateTimeOriginal": "2026:05:05 16:00:00",
            "GPS:GPSDateStamp": "2026:05:05",
            "GPS:GPSTimeStamp": "13:00:00",
        }
        chosen = correct(analyze("DJI_0001.jpg", tags), timedelta(hours=9))
        again = correct_capture_time(chosen, _NEW_TIME + _TWO_HOURS, None, _TOLERANCE)
        self.assertEqual(again.resolved.offset, timedelta(hours=9))

    def test_satellites_know_the_zone_better_than_the_wrong_clock(self) -> None:
        tags = {
            "ExifIFD:DateTimeOriginal": "2026:05:05 16:00:00",
            "GPS:GPSDateStamp": "2026:05:05",
            "GPS:GPSTimeStamp": "13:00:00",
        }
        result = analyze("DJI_0001.jpg", tags)
        self.assertEqual(result.resolved.offset, timedelta(hours=3))
        self.assertEqual(correct(result).resolved.offset, _TWO_HOURS)

    def test_drift_between_clock_and_satellites_does_not_add_up(self) -> None:
        tags = {
            "ExifIFD:DateTimeOriginal": "2026:05:05 15:58:00",
            "GPS:GPSDateStamp": "2026:05:05",
            "GPS:GPSTimeStamp": "13:00:00",
        }
        corrected = correct_capture_time(
            analyze("DJI_0001.jpg", tags), _NEW_TIME + timedelta(minutes=2), None, _TOLERANCE
        )
        self.assertEqual(corrected.resolved.offset, _TWO_HOURS)

    def test_processed_files_are_renamed_but_never_encoded_again(self) -> None:
        note = "VacationMediaProcessor normalized timestamps; local=2026-05-05 14:00:00"
        for name, kind, tag in (
            ("a.jpg", MediaKind.IMAGE, "ExifIFD:UserComment"),
            ("a.mp4", MediaKind.VIDEO, "ItemList:Comment"),
        ):
            with self.subTest(name):
                result = analyze(name, {"ExifIFD:DateTimeOriginal": "2026:05:05 14:00:00", tag: note}, kind)
                self.assertEqual(result.status, PlanStatus.DONE)
                expected = [ActionKind.WRITE_CORRECTED_TIME, ActionKind.METADATA_NORMALIZE, ActionKind.RENAME]
                self.assertEqual(planned_kinds(correct(result)), expected)

    def test_cleanup_modes_say_that_they_do_not_write_the_time(self) -> None:
        corrected = correct(analyze("a.jpg", {"ExifIFD:DateTimeOriginal": "2026:05:05 14:00:00"}))
        for mode in (ApplyMode.SAMSUNG_CLEANUP, ApplyMode.GPS_CLEANUP):
            self.assertIn(ActionKind.REVIEW, planned_kinds(corrected, mode))
        self.assertEqual(planned_kinds(corrected, ApplyMode.RENAME_ONLY), [ActionKind.REVIEW, ActionKind.RENAME])


class WrittenTagTests(unittest.TestCase):
    def test_note_of_an_earlier_run_is_replaced_and_the_comment_kept(self) -> None:
        comment = "Screenshot; VacationMediaProcessor normalized timestamps; local=2026-05-05 14:00:00"
        result = analyze("a.jpg", {"ExifIFD:DateTimeOriginal": "2026:05:05 14:00:00", "ExifIFD:UserComment": comment})
        set_tags, _ = metadata_write_tags(correct(result), AppSettings().metadata)
        written = set_tags["EXIF:UserComment"]
        self.assertTrue(written.startswith("Screenshot; VacationMediaProcessor"), written)
        self.assertIn("local=2026-05-05 15:00:00", written)
        self.assertNotIn("14:00:00", written)

    def test_other_dates_that_would_contradict_are_removed(self) -> None:
        tags = {
            "ExifIFD:DateTimeOriginal": "2026:05:05 14:00:00",
            "XMP-exif:DateTimeOriginal": "2026:05:05 14:00:00",
            "XMP-photoshop:DateCreated": "2026:05:05 14:00:00",
            "XMP-xmp:MetadataDate": "2026:05:05 14:00:00",
            "PNG:CreationTime": "2026:05:05 14:00:00",
            "ExifIFD:SubSecTimeOriginal": "25",
        }
        settings = AppSettings().metadata
        settings.cleanup_enabled = False
        result = analyze("a.jpg", tags)
        self.assertEqual(metadata_write_tags(result, settings)[1], [])
        removed = metadata_write_tags(correct(result), settings)[1]
        self.assertEqual(set(removed), tags.keys() - {"ExifIFD:DateTimeOriginal"})

    def test_fraction_of_a_second_is_written_too(self) -> None:
        result = analyze("a.jpg", {"ExifIFD:DateTimeOriginal": "2026:05:05 14:00:00"})
        moment = _NEW_TIME.replace(microsecond=50_000)
        set_tags, _ = metadata_write_tags(
            correct_capture_time(result, moment, None, _TOLERANCE), AppSettings().metadata
        )
        self.assertEqual(set_tags["ExifIFD:SubSecTimeOriginal"], "05")

    def test_date_for_archives_follows_even_without_its_time(self) -> None:
        tags = {"ExifIFD:DateTimeOriginal": "2026:05:04 14:00:00", "IPTC:DateCreated": "2026:05:04"}
        set_tags, _ = metadata_write_tags(correct(analyze("a.jpg", tags)), AppSettings().metadata)
        self.assertEqual(set_tags["IPTC:DateCreated"], "2026:05:05")

    def test_video_without_zone_gets_the_new_time_but_no_claim_about_utc(self) -> None:
        result = analyze("DJI_0002.mp4", {"QuickTime:CreateDate": "2026:05:05 14:00:00"}, MediaKind.VIDEO)
        self.assertIsNone(result.resolved.offset)
        self.assertNotIn("QuickTime:CreateDate", metadata_write_tags(result, AppSettings().metadata)[0])
        set_tags, delete_tags = metadata_write_tags(correct(result), AppSettings().metadata)
        self.assertEqual(set_tags["QuickTime:CreateDate"], "2026:05:05 15:00:00")
        self.assertNotIn("Keys:CreationTime", set_tags)
        self.assertIn("Keys:CreationTime", delete_tags)

    def test_unknown_zone_of_a_video_stays_unknown_after_processing(self) -> None:
        result = analyze("DJI_0002.mp4", {"QuickTime:CreateDate": "2026:05:05 14:00:00"}, MediaKind.VIDEO)
        for processed in (result, correct(result)):
            set_tags, _ = metadata_write_tags(processed, AppSettings().metadata)
            moment = processed.resolved.local_dt
            tags = {
                "QuickTime:CreateDate": f"{moment:%Y:%m:%d %H:%M:%S}",
                "Track1:MediaCreateDate": f"{moment:%Y:%m:%d %H:%M:%S}",
                "ItemList:Comment": set_tags["QuickTime:Comment"],
            }
            again = analyze(f"{moment:%Y%m%d_%H%M%S}.mp4", tags, MediaKind.VIDEO).resolved
            self.assertEqual((again.local_dt, again.utc_dt, again.offset), (moment, None, None))

    def test_video_with_a_chosen_zone_is_stored_in_utc(self) -> None:
        result = analyze("DJI_0002.mp4", {"QuickTime:CreateDate": "2026:05:05 14:00:00"}, MediaKind.VIDEO)
        set_tags, _ = metadata_write_tags(correct(result, _TWO_HOURS), AppSettings().metadata)
        self.assertEqual(set_tags["QuickTime:CreateDate"], "2026:05:05 13:00:00")
        self.assertEqual(set_tags["Keys:CreationDate"], "2026-05-05T15:00:00+02:00")


class ScopeTests(unittest.TestCase):
    def test_drone_videos_without_a_model_belong_to_its_pictures(self) -> None:
        drone = {"IFD0:Model": "FC3582", "ExifIFD:DateTimeOriginal": "2026:05:05 14:00:00"}
        first, second = analyze("DJI_0001.jpg", drone), analyze("DJI_0002.jpg", drone)
        video = analyze("DJI_0003.mp4", {"QuickTime:CreateDate": "2026:05:05 14:00:00"}, MediaKind.VIDEO)
        phone = analyze("IMG_0001.jpg", {"IFD0:Model": "iPhone 15 Pro"})
        scopes = possible_scopes([first], [first, second, video, phone], first)
        self.assertEqual([scope.results for scope in scopes], [[first], [first, second], [first, second, video]])

    def test_groups_of_the_same_size_are_all_offered(self) -> None:
        drone = {"IFD0:Model": "FC3582"}
        lead, renamed = analyze("DJI_0001.jpg", drone), analyze("20260505_120000.jpg", drone)
        video = analyze("DJI_0002.mp4", {}, MediaKind.VIDEO)
        scopes = possible_scopes([lead], [lead, renamed, video], lead)
        self.assertEqual([scope.results for scope in scopes], [[lead], [lead, renamed], [lead, video]])

    def test_only_the_selection_is_offered_when_nothing_else_belongs_to_it(self) -> None:
        single = analyze("20260505.jpg", {})
        self.assertEqual(len(possible_scopes([single], [single, analyze("b.jpg", {})], single)), 1)


if __name__ == "__main__":
    unittest.main()
