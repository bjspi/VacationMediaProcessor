"""Regression tests for the media processing core."""

from __future__ import annotations

import itertools
import json
import logging
import os
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import ClassVar
from unittest.mock import MagicMock, patch

from PIL import ExifTags, Image
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QDialog, QMessageBox

from tests.main_window import WindowTestCase
from tests.qt_app import qt_application
from vmp.core.file_times import set_file_times
from vmp.core.i18n import DEFAULT_LANGUAGE
from vmp.core.models import (
    ActionKind,
    AnalysisResult,
    ApplyItemUpdate,
    ApplyMode,
    AppSettings,
    Confidence,
    MediaItem,
    MediaKind,
    MediaPlan,
    MetadataSettings,
    PipelineReport,
    PlannedAction,
    PlanStatus,
    RawMetadata,
    ResolvedTimestamp,
)
from vmp.core.processes import (
    ProcessResult,
    command_template_error,
    expand_command_template,
    launch_command_template,
)
from vmp.core.settings import load_settings, save_settings
from vmp.gps.positions import Position, distance_km
from vmp.gui.common.plan_display import action_label, codec_text
from vmp.gui.common.preview_pane import PreviewLabel
from vmp.gui.common.theme import apply_design
from vmp.gui.main.file_groups import FileGroup
from vmp.gui.main.plan_details import details_html
from vmp.gui.main.table import Column, MediaTable
from vmp.gui.main.table.cells import action_pills, cell_tooltip
from vmp.gui.main.table.columns import COLUMNS, fit_widths
from vmp.gui.main.table.filter import ColumnFilter
from vmp.gui.main.window import MainWindow, _missing_pipeline_tools
from vmp.gui.settings import SettingsDialog
from vmp.manifest import write_before_after_manifests, write_manifest
from vmp.metadata import (
    analyze_item,
    carry_over_probe_fields,
    gps_coordinates,
    metadata_write_tags,
)
from vmp.metadata.gps import placeholder_tags, position_edits
from vmp.pipeline import (
    PipelineCancelled,
    apply_plans,
    maintain_jpegs,
    scan_files,
)
from vmp.pipeline.apply_item import ApplyRun, apply_one_plan
from vmp.pipeline.scan import _enrich_video_with_ffprobe
from vmp.pipeline.shared import remove_empty_work_dirs
from vmp.planner import build_plans
from vmp.reports import (
    display_video_codec,
    plan_action_summary,
    preview_row,
    resolution_class,
)
from vmp.timestamps.evidence import TimeEvidence, maybe_derive_offset
from vmp.timestamps.resolution import resolve_timestamp
from vmp.timestamps.sanity import evaluate_sanity
from vmp.tools import convert_image, transcode_video, write_metadata
from vmp.video_rules import (
    crf_for_video,
    video_bucket,
    video_bucket_label,
    video_downscale_target,
    video_fps_limit,
)

_WRITTEN = ProcessResult(args=[], returncode=0, stdout="", stderr="")


class TimestampResolutionTests(unittest.TestCase):
    """Timestamp resolver regression tests."""

    def test_iso_without_offset_is_usable_local_candidate(self) -> None:
        """ISO datetimes without offsets must not crash or be discarded."""
        root = Path.cwd()
        item = MediaItem(root / "clip.mp4", root, MediaKind.VIDEO)
        raw = RawMetadata(
            source_file=str(item.path),
            tags={
                "Keys:CreationDate": "2024-01-02T03:04:05",
                "QuickTime:CreateDate": "2024:01:02 02:04:05",
            },
        )
        resolved = resolve_timestamp(item, raw, tolerance_seconds=180)
        self.assertEqual(resolved.local_dt.year, 2024)
        self.assertEqual(resolved.local_dt.hour, 3)

    def test_date_only_filename_is_marked_date_only(self) -> None:
        """Date-only filename matches must not become fabricated capture times."""
        root = Path.cwd()
        item = MediaItem(root / "IMG-20240102-WA0001.jpg", root, MediaKind.IMAGE)
        raw = RawMetadata(source_file=str(item.path), tags={})
        resolved = resolve_timestamp(item, raw, tolerance_seconds=180)
        self.assertTrue(resolved.local_date_only)

    def test_container_end_of_recording_is_corrected_to_start_via_duration(self) -> None:
        """Samsung containers hold the END time; duration must shift UTC to the start."""
        root = Path.cwd()
        # Filename start 19:23:52 local; container CreateDate is start_UTC (+2h) + 52s.
        item = MediaItem(root / "20240102_192352.mp4", root, MediaKind.VIDEO)
        raw = RawMetadata(
            source_file=str(item.path),
            tags={
                "QuickTime:CreateDate": "2024:01:02 17:24:44",
                "QuickTime:Duration": "0:00:52",
            },
        )
        resolved = resolve_timestamp(item, raw, tolerance_seconds=180)
        self.assertEqual(resolved.local_dt.strftime("%Y-%m-%d %H:%M:%S"), "2024-01-02 19:23:52")
        self.assertEqual(resolved.utc_dt.strftime("%Y-%m-%d %H:%M:%S"), "2024-01-02 17:23:52")
        self.assertEqual(resolved.offset, timedelta(hours=2))
        self.assertEqual(resolved.confidence, Confidence.HIGH)
        self.assertTrue(any("end-of-recording" in note for note in resolved.notes))
        self.assertEqual(resolved.recording_end, datetime(2024, 1, 2, 19, 24, 44))

        raw.tags["UserData:DateTimeOriginal"] = "2024:01:02 19:23:52"
        knows_its_start = resolve_timestamp(item, raw, tolerance_seconds=180)
        self.assertEqual(knows_its_start.utc_dt, resolved.utc_dt)
        self.assertIsNone(knows_its_start.recording_end)

    def test_end_of_a_short_clip_is_only_recognised_for_phones_that_store_it(self) -> None:
        """A few seconds could also be a clock that is off, except where the habit of the phone is known."""
        root = Path.cwd()
        item = MediaItem(root / "20261227_114930.mp4", root, MediaKind.VIDEO)
        samsung = {"UserData:Author": "Galaxy S23", "Keys:SamsungAndroidUtcOffset": "+0100"}
        for case, stored, phone, end in (
            ("Samsung, end", "10:49:35", samsung, datetime(2026, 12, 27, 11, 49, 35)),
            ("Samsung, start", "10:49:30", samsung, None),
            ("unknown phone", "10:49:35", {}, None),
        ):
            with self.subTest(case):
                tags = {"QuickTime:CreateDate": f"2026:12:27 {stored}", "QuickTime:Duration": "4.46 s", **phone}
                resolved = resolve_timestamp(item, RawMetadata(str(item.path), tags), tolerance_seconds=180)
                self.assertEqual(resolved.recording_end, end)
                self.assertEqual(resolved.local_dt, datetime(2026, 12, 27, 11, 49, 30))
                self.assertEqual(resolved.utc_dt, datetime(2026, 12, 27, 10, 49, 30))
                self.assertEqual(resolved.confidence, Confidence.HIGH)

    def test_container_start_time_is_not_shifted_by_duration(self) -> None:
        """When the container already holds the start, duration must not move UTC."""
        root = Path.cwd()
        item = MediaItem(root / "20240102_192352.mp4", root, MediaKind.VIDEO)
        raw = RawMetadata(
            source_file=str(item.path),
            tags={
                "QuickTime:CreateDate": "2024:01:02 17:23:52",  # already the start (local-2h)
                "QuickTime:Duration": "0:00:52",
            },
        )
        resolved = resolve_timestamp(item, raw, tolerance_seconds=180)
        self.assertEqual(resolved.utc_dt.strftime("%Y-%m-%d %H:%M:%S"), "2024-01-02 17:23:52")
        self.assertFalse(any("end-of-recording" in note for note in resolved.notes))
        self.assertIsNone(resolved.recording_end)
        # A real container timestamp that matches the filename start is corroboration.
        self.assertEqual(resolved.confidence, Confidence.HIGH)
        self.assertIn("passt zum Datum im Video", resolved.source)

    def test_oldest_datetime_is_ignored_as_only_source(self) -> None:
        """Custom OldestDateTime composites must not become capture-time evidence."""
        root = Path.cwd()
        item = MediaItem(root / "cryptic.jpg", root, MediaKind.IMAGE)
        raw = RawMetadata(
            source_file=str(item.path),
            tags={"Composite:OldestDateTime": "2024:01:02 03:04:05"},
        )

        resolved = resolve_timestamp(item, raw, tolerance_seconds=180)

        self.assertIsNone(resolved.local_dt)
        self.assertEqual(resolved.confidence, Confidence.ZERO)
        self.assertEqual(resolved.source, "unresolved")

    def test_icc_profile_datetime_is_ignored_as_only_source(self) -> None:
        """ICC profile timestamps are color-profile metadata, not capture time."""
        root = Path.cwd()
        item = MediaItem(root / "DZXNE2966.JPG", root, MediaKind.IMAGE)
        raw = RawMetadata(
            source_file=str(item.path),
            tags={"ICC-header:ProfileDateTime": "2022:01:01 00:00:00"},
        )

        resolved = resolve_timestamp(item, raw, tolerance_seconds=180)

        self.assertIsNone(resolved.local_dt)
        self.assertEqual(resolved.confidence, Confidence.ZERO)
        self.assertEqual(resolved.source, "unresolved")

    def test_oldest_datetime_does_not_override_filename_datetime(self) -> None:
        """Ignored OldestDateTime values must not override a full filename datetime."""
        root = Path.cwd()
        item = MediaItem(root / "IMG_20240102_030405.jpg", root, MediaKind.IMAGE)
        raw = RawMetadata(
            source_file=str(item.path),
            tags={"Composite:OldestDateTime": "1999:01:01 00:00:00"},
        )

        resolved = resolve_timestamp(item, raw, tolerance_seconds=180)

        self.assertEqual(resolved.local_dt.strftime("%Y-%m-%d %H:%M:%S"), "2024-01-02 03:04:05")
        self.assertEqual(resolved.confidence, Confidence.MEDIUM)
        self.assertEqual(resolved.source, "System:FileName")


class UtcFilenameSanityTests(unittest.TestCase):
    """UTC-based filenames must not masquerade as local timestamp conflicts."""

    def _analyze(
        self,
        filename: str,
        local_with_offset: str,
        *,
        tolerance: int = 180,
        extra_tags: dict[str, str] | None = None,
    ) -> tuple[AnalysisResult, AppSettings]:
        root = Path.cwd()
        item = MediaItem(root / filename, root, MediaKind.IMAGE)
        tags = {"Composite:SubSecDateTimeOriginal": local_with_offset}
        tags.update(extra_tags or {})
        settings = AppSettings()
        settings.metadata.sanity_tolerance_seconds = tolerance
        return analyze_item(item, RawMetadata(str(item.path), tags), settings.metadata), settings

    def test_pixel_utc_filename_is_ok_with_notice_and_local_target(self) -> None:
        result, settings = self._analyze(
            "PXL_20260815_080854614.jpg",
            "2026:08:15 10:08:54.614+02:00",
        )

        self.assertEqual(result.status, PlanStatus.OK)
        self.assertFalse(any("Filename timestamp differs" in warning for warning in result.warnings))
        self.assertEqual(
            result.notices,
            ["Dateiname entspricht UTC; für die lokale Zielzeit wird der Offset +02:00 angewendet."],
        )
        self.assertEqual(result.resolved.utc_dt, datetime(2026, 8, 15, 8, 8, 54, 614000))
        self.assertEqual(result.resolved.local_dt, datetime(2026, 8, 15, 10, 8, 54, 614000))

        plan = build_plans([result], settings)[0]
        self.assertEqual(plan.final_path.name, "20260815_100854.jpg")
        details = details_html(plan, AppSettings())
        self.assertIn("Hinweise", details)
        self.assertIn("Dateiname entspricht UTC", details)
        self.assertNotIn("Warnungen", details)

    def test_non_hour_timezone_offset_is_also_accepted(self) -> None:
        result, _settings = self._analyze(
            "IMG_20260815_043854.jpg",
            "2026:08:15 10:08:54+05:30",
        )

        self.assertEqual(result.status, PlanStatus.OK)
        self.assertIn("+05:30", result.notices[0])

    def test_configured_tolerance_controls_utc_filename_match(self) -> None:
        within, _settings = self._analyze(
            "IMG_20260815_081054.jpg",
            "2026:08:15 10:08:54+02:00",
            tolerance=180,
        )
        outside, _settings = self._analyze(
            "IMG_20260815_081200.jpg",
            "2026:08:15 10:08:54+02:00",
            tolerance=180,
        )

        self.assertEqual(within.status, PlanStatus.OK)
        self.assertTrue(within.notices)
        self.assertEqual(outside.status, PlanStatus.WARN)
        self.assertFalse(outside.notices)
        self.assertTrue(any("Filename timestamp differs" in warning for warning in outside.warnings))

    def test_filename_mismatch_without_utc_and_offset_remains_warning(self) -> None:
        root = Path.cwd()
        item = MediaItem(root / "IMG_20260815_080854.jpg", root, MediaKind.IMAGE)
        raw = RawMetadata(
            str(item.path),
            {"EXIF:DateTimeOriginal": "2026:08:15 10:08:54"},
        )

        result = analyze_item(item, raw, AppSettings().metadata)

        self.assertEqual(result.status, PlanStatus.WARN)
        self.assertFalse(result.notices)
        self.assertTrue(any("Filename timestamp differs" in warning for warning in result.warnings))

    def test_filename_matching_utc_with_inconsistent_offset_remains_warning(self) -> None:
        root = Path.cwd()
        raw = RawMetadata(str(root / "IMG_20260815_080854.jpg"), {})
        resolved = ResolvedTimestamp(
            local_dt=datetime(2026, 8, 15, 10, 8, 54),
            utc_dt=datetime(2026, 8, 15, 8, 8, 54),
            offset=timedelta(hours=1),
            confidence=Confidence.HIGH,
        )

        status, warnings = evaluate_sanity(
            resolved,
            raw,
            MediaKind.IMAGE,
            tolerance_seconds=180,
            evidence=TimeEvidence(),
        )

        self.assertEqual(status, PlanStatus.WARN)
        self.assertTrue(any("Filename timestamp differs" in warning for warning in warnings))

    def test_independent_gps_conflict_keeps_warn_status(self) -> None:
        result, _settings = self._analyze(
            "PXL_20260815_080854614.jpg",
            "2026:08:15 10:08:54.614+02:00",
            extra_tags={
                "GPS:GPSDateStamp": "2026:08:15",
                "GPS:GPSTimeStamp": "07:00:00",
            },
        )

        self.assertEqual(result.status, PlanStatus.WARN)
        self.assertTrue(result.notices)
        self.assertFalse(any("Filename timestamp differs" in warning for warning in result.warnings))
        self.assertTrue(any("GPS UTC differs" in warning for warning in result.warnings))

    def test_local_filename_needs_no_utc_notice(self) -> None:
        result, _settings = self._analyze(
            "IMG_20260815_100854.jpg",
            "2026:08:15 10:08:54+02:00",
        )

        self.assertEqual(result.status, PlanStatus.OK)
        self.assertFalse(result.notices)


class PlannerTests(unittest.TestCase):
    """Dry-run planner regression tests."""

    def _video_result(self, width: int | None, height: int | None) -> tuple[AppSettings, AnalysisResult]:
        root = Path.cwd()
        item = MediaItem(root / "clip.mp4", root, MediaKind.VIDEO)
        settings = AppSettings()
        result = analyze_item(
            item,
            RawMetadata(str(item.path), {"Keys:CreationDate": "2024-01-01T12:00:00+01:00"}),
            settings.metadata,
        )
        result.width = width
        result.height = height
        result.status = PlanStatus.OK
        return settings, result

    def _image_result(self, suffix: str) -> tuple[AppSettings, AnalysisResult]:
        root = Path.cwd()
        item = MediaItem(root / f"photo{suffix}", root, MediaKind.IMAGE)
        settings = AppSettings()
        result = analyze_item(
            item,
            RawMetadata(str(item.path), {"Keys:CreationDate": "2024-01-01T12:00:00+01:00"}),
            settings.metadata,
        )
        result.status = PlanStatus.OK
        return settings, result

    def test_default_buckets_cover_720p_1080p_qhd_and_4k_thresholds(self) -> None:
        """The default thresholds should split FHD, QHD, and 4K buckets predictably."""
        settings, result = self._video_result(1280, 720)
        self.assertEqual(video_bucket(result, settings), "FHD")
        settings, result = self._video_result(1920, 1080)
        self.assertEqual(video_bucket(result, settings), "FHD")
        settings, result = self._video_result(2560, 1440)
        self.assertEqual(video_bucket(result, settings), "QHD")
        settings, result = self._video_result(3840, 2160)
        self.assertEqual(video_bucket(result, settings), "4K")

    def test_resolution_class_thresholds(self) -> None:
        """The display resolution label should classify by the long edge."""
        self.assertEqual(resolution_class(3840, 2160), "4K")
        self.assertEqual(resolution_class(2560, 1440), "QHD")
        self.assertEqual(resolution_class(1920, 1080), "FHD")
        self.assertEqual(resolution_class(1280, 720), "HD")
        self.assertEqual(resolution_class(640, 480), "SD")
        self.assertEqual(resolution_class(None, None), "")
        # Portrait clips are classified by the long edge, too.
        self.assertEqual(resolution_class(1080, 1920), "FHD")

    def test_display_video_codec_normalizes_hevc_and_avc(self) -> None:
        """Codec ids from ExifTool/FFprobe should normalize to x264/x265."""
        for raw in ("hevc", "hvc1", "hev1", "H.265", "x265"):
            self.assertEqual(display_video_codec(raw), "x265")
        for raw in ("h264", "avc1", "AVC Coding", "x264"):
            self.assertEqual(display_video_codec(raw), "x264")
        self.assertEqual(display_video_codec("av1"), "AV1")
        self.assertEqual(display_video_codec(None), "")

    def test_codec_text_includes_resolution_and_rounded_fps(self) -> None:
        _settings, result = self._video_result(3840, 2160)
        result.codec = "hevc"
        result.fps = 60000 / 1001

        self.assertEqual(codec_text(result), "x265 · 4K · 60 fps")

    def test_codec_text_leaves_out_an_unknown_frame_rate(self) -> None:
        _settings, result = self._video_result(1920, 1080)
        result.codec = "h264"

        self.assertEqual(codec_text(result), "x264 · FHD")

    def test_ffprobe_enrichment_adds_frame_rate(self) -> None:
        """Video scan enrichment should retain FFprobe's average frame rate."""
        video = {"codec_type": "video", "width": 3840, "height": 2160, "codec_name": "hevc"}
        for rates, expected in (
            ({"avg_frame_rate": "60000/1001", "r_frame_rate": "60/1"}, 60000 / 1001),
            ({"avg_frame_rate": "0/0", "r_frame_rate": "30/1"}, 30.0),
            ({"avg_frame_rate": "0/0"}, None),
        ):
            with self.subTest(rates=rates):
                settings, result = self._video_result(3840, 2160)
                result.fps = None
                with patch("vmp.pipeline.scan.probe_video", return_value={"streams": [{**video, **rates}]}):
                    _enrich_video_with_ffprobe(result, settings)
                self.assertEqual(result.fps, expected)

    def test_qhd_bucket_uses_qhd_crf(self) -> None:
        """QHD videos should use the dedicated QHD CRF setting."""
        settings, result = self._video_result(2560, 1440)
        self.assertEqual(crf_for_video(result, settings), settings.videos.qhd_crf)

    def test_full_hd_limit_uses_fhd_bucket_and_crf_for_oversized_video(self) -> None:
        """Downscaled videos should use FHD encode settings while showing the source bucket."""
        settings, result = self._video_result(3840, 2160)
        settings.videos.limit_to_fhd = True
        settings.videos.fhd_crf = 23
        settings.videos.uhd_crf = 31
        self.assertEqual(video_bucket(result, settings), "4K")
        self.assertEqual(video_bucket_label(result, settings), "4K -> FHD")
        self.assertEqual(crf_for_video(result, settings), 23)

    def test_portrait_full_hd_keeps_its_long_edge(self) -> None:
        settings, result = self._video_result(1080, 1920)
        settings.videos.limit_to_fhd = True
        self.assertIsNone(video_downscale_target(result, settings))
        result.width, result.height = 1440, 2560
        self.assertEqual(video_downscale_target(result, settings), (1080, 1920))

    def test_video_action_description_mentions_bucket_and_crf(self) -> None:
        """Video plans should surface the selected bucket and CRF in their action text."""
        settings, result = self._video_result(2560, 1440)
        plan = build_plans([result], settings)[0]
        descriptions = " ".join(action.description for action in plan.actions)
        self.assertIn("Bucket QHD, CRF 26", descriptions)

    def test_video_action_description_mentions_audio_transcode_mode(self) -> None:
        """Video transcode actions should expose planned audio handling."""
        expected = {
            "aac": "Audio -> AAC 160k",
            "ac3": "Audio -> AC3 160k",
            "copy": "Audio-Kopie, falls MP4-kompatibel",
        }
        for codec, text in expected.items():
            settings, result = self._video_result(2560, 1440)
            settings.videos.audio_codec = codec
            settings.videos.audio_bitrate = "160k"

            plan = build_plans([result], settings)[0]
            descriptions = " ".join(action.description for action in plan.actions)

            self.assertIn(text, descriptions)

    def test_video_limit_to_full_hd_adds_downscale_action(self) -> None:
        """Enabling the video limit should add a separate downscale action for oversized videos."""
        settings, result = self._video_result(2560, 1440)
        settings.videos.limit_to_fhd = True
        plan = build_plans([result], settings)[0]
        action_kinds = [action.kind.value for action in plan.actions]
        self.assertIn("video_downscale", action_kinds)
        self.assertIn("Full HD", " ".join(action.description for action in plan.actions))

    def test_video_fps_limit_applies_only_above_30_fps(self) -> None:
        """The setting should cap high-frame-rate video without increasing lower rates."""
        settings, result = self._video_result(3840, 2160)
        settings.videos.limit_to_30_fps = True
        result.fps = 60000 / 1001
        self.assertEqual(video_fps_limit(result, settings), 30)

        result.fps = 30000 / 1001
        self.assertIsNone(video_fps_limit(result, settings))
        result.fps = 25
        self.assertIsNone(video_fps_limit(result, settings))

    def test_video_plan_describes_only_effective_frame_rate_limits(self) -> None:
        settings, result = self._video_result(1920, 1080)
        settings.videos.limit_to_30_fps = True
        for fps in (30, 60):
            result.fps = fps
            plan = build_plans([result], settings)[0]
            text = " ".join(action.description for action in plan.actions)
            self.assertEqual("max. 30 fps" in text, result.fps > 30)

    def test_heic_conversion_description_mentions_heic_to_jpeg(self) -> None:
        """HEIC source conversion should be labeled clearly for users."""
        settings, result = self._image_result(".heic")
        settings.images.heic_heif_jpeg_quality = 91
        plan = build_plans([result], settings)[0]
        descriptions = " ".join(action.description for action in plan.actions)
        self.assertIn("HEIC -> JPEG, Qualität 91", descriptions)

    def test_jpeg_conversion_description_mentions_reencode(self) -> None:
        """JPEG source conversion should be labeled as a re-encode."""
        settings, result = self._image_result(".jpg")
        plan = build_plans([result], settings)[0]
        descriptions = " ".join(action.description for action in plan.actions)
        self.assertIn("JPEG bleibt JPEG", descriptions)
        self.assertIn("Qualität 83", descriptions)

    def test_jpeg_metadata_only_summary_is_explicit(self) -> None:
        """JPEG rename-only plans should surface that they are metadata-only work."""
        settings, result = self._image_result(".jpg")
        settings.metadata.apply_mode = ApplyMode.RENAME_ONLY
        plan = build_plans([result], settings)[0]
        summary = plan_action_summary(plan)
        self.assertTrue(summary.startswith("Nur JPEG-Metadaten"))
        self.assertIn("Umbenennen zu", summary)

    def test_preview_row_includes_video_bucket_and_crf(self) -> None:
        """The dry-run preview row should expose the selected video bucket/CRF."""
        settings, result = self._video_result(2560, 1440)
        result.resolved = ResolvedTimestamp(
            local_dt=datetime(2024, 1, 1, 12, 0, 0),
            utc_dt=None,
            offset=None,
            confidence=Confidence.HIGH,
        )
        plan = build_plans([result], settings)[0]
        row = preview_row(plan, settings)
        self.assertEqual(row[7], "QHD / CRF 26")

    def test_preview_row_shows_source_to_effective_bucket_when_downscaling(self) -> None:
        """The dry-run preview row should expose the effective bucket after FHD limiting."""
        settings, result = self._video_result(3840, 2160)
        settings.videos.limit_to_fhd = True
        plan = build_plans([result], settings)[0]
        row = preview_row(plan, settings)
        self.assertEqual(row[7], "4K -> FHD / CRF 25")

    def test_full_normalize_adds_filename_exif_write_action_for_filename_only_image(self) -> None:
        """Full normalize should visibly write filename-derived dates into metadata."""
        root = Path.cwd()
        item = MediaItem(root / "IMG_20240102_030405.jpg", root, MediaKind.IMAGE)
        settings = AppSettings()
        result = analyze_item(item, RawMetadata(str(item.path), {}), settings.metadata)

        plan = build_plans([result], settings)[0]

        action_kinds = [action.kind for action in plan.actions]
        self.assertIn(ActionKind.WRITE_EXIF_FROM_FILENAME, action_kinds)
        self.assertLess(
            action_kinds.index(ActionKind.WRITE_EXIF_FROM_FILENAME),
            action_kinds.index(ActionKind.METADATA_NORMALIZE),
        )

    def test_new_name_with_minor_differences_is_left_out_of_the_table_but_explained(self) -> None:
        root = Path.cwd()
        settings = AppSettings()
        tags = {"EXIF:DateTimeOriginal": "2026:12:22 15:46:27"}
        note = "vernachlässigbar, daher nicht in der Tabelle"

        def plan_for(name: str) -> MediaPlan:
            item = MediaItem(root / name, root, MediaKind.IMAGE)
            return build_plans([analyze_item(item, RawMetadata(str(item.path), tags), settings.metadata)], settings)[0]

        for name, differences in (
            ("20261222_154628.jpg", "(nur 1 s Unterschied)"),
            ("20261222_154632.jpg", "(nur 5 s Unterschied)"),
            ("20261222_154633.jpg", ""),
            ("20261222_154627.jpeg", "(nur andere Endung)"),
            ("20261222_154627.heic", "(nur andere Endung)"),
            ("20261222_154628.jpeg", "(nur andere Endung, 1 s Unterschied)"),
            ("20261222_154628-2.jpg", ""),
            ("2026-12-22_15-46-28.jpg", ""),
            ("photo.jpg", ""),
        ):
            with self.subTest(name):
                plan = plan_for(name)
                self.assertEqual(plan.final_path.name, "20261222_154627.jpg", "it is renamed in any case")
                pills = [pill.text for pill in action_pills(plan, settings)]
                self.assertEqual("Umbenennen" in pills, not differences)
                for text in (details_html(plan, settings), cell_tooltip(plan, Column.ACTION)):
                    self.assertIn(f"Umbenennen zu 20261222_154627.jpg {differences}".strip(), text)
                    self.assertEqual(note in text, bool(differences))

        settings.metadata.apply_mode = ApplyMode.RENAME_ONLY
        only_step = plan_for("20261222_154628.jpg")
        self.assertEqual([pill.text for pill in action_pills(only_step, settings)], ["Umbenennen"])
        self.assertNotIn(note, details_html(only_step, settings))

    def test_close_name_is_kept_when_the_new_one_is_taken(self) -> None:
        settings = AppSettings()
        settings.metadata.rename_collision_use_subsec = True
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def names_after(*files: tuple[str, str]) -> list[str]:
                results = []
                for name, time in files:
                    (root / name).touch()
                    tags = {"EXIF:DateTimeOriginal": f"2026:12:27 {time}", "EXIF:SubSecTimeOriginal": "174"}
                    tags["Composite:SubSecDateTimeOriginal"] = f"2026:12:27 {time}.174"
                    item = MediaItem(root / name, root, MediaKind.IMAGE)
                    results.append(analyze_item(item, RawMetadata(str(item.path), tags), settings.metadata))
                names = [plan.final_path.name for plan in build_plans(results, settings)]
                for name, _time in files:
                    (root / name).unlink()
                return names

            one_second_off = ("20261227_115439.jpg", "11:54:40")
            taken = ("20261227_115440.jpg", "11:54:40")
            self.assertEqual(names_after(one_second_off, taken), [one_second_off[0], taken[0]])
            self.assertEqual(names_after(taken, one_second_off), [taken[0], one_second_off[0]])
            self.assertEqual(names_after(one_second_off), [taken[0]], "a free name is still corrected")
            far_off = ("20261227_115400.jpg", "11:54:40")
            self.assertEqual(names_after(far_off, taken), ["20261227_115440.174ms.jpg", taken[0]])
            wants_the_old_name = ("photo.jpg", "11:54:39")
            names = names_after(wants_the_old_name, one_second_off, taken)
            self.assertEqual(names, ["20261227_115439.174ms.jpg", one_second_off[0], taken[0]])

    def test_only_another_format_is_called_a_conversion(self) -> None:
        root = Path.cwd()
        settings = AppSettings()
        tags = {"EXIF:DateTimeOriginal": "2024:01:02 03:04:05"}
        for name, expected in (("a.jpg", "Komprimieren"), ("a.JPEG", "Komprimieren"), ("a.heic", "Konvertieren")):
            item = MediaItem(root / name, root, MediaKind.IMAGE)
            plan = build_plans([analyze_item(item, RawMetadata(str(item.path), tags), settings.metadata)], settings)[0]
            self.assertEqual(action_label(plan.actions[0], plan.analysis, settings), expected, name)

    def test_end_of_a_recording_is_explained_where_its_start_is_written(self) -> None:
        """Nobody can guess why a video that has a date takes its time from the file name."""
        tags = {"QuickTime:CreateDate": "2024:01:02 17:24:44", "QuickTime:Duration": "0:00:52"}
        root = Path.cwd()
        settings = AppSettings()

        def plan_for(name: str, extra_tags: dict[str, str]) -> MediaPlan:
            item = MediaItem(root / name, root, MediaKind.VIDEO)
            return build_plans(
                [analyze_item(item, RawMetadata(str(item.path), {**tags, **extra_tags}), settings.metadata)], settings
            )[0]

        named = plan_for("20240102_192352.mp4", {})
        labels = [action_label(action, named.analysis, settings) for action in named.actions]
        self.assertIn("Startzeit", labels)
        self.assertNotIn("Datum aus Name", labels)
        renamed = plan_for("holiday.mp4", {"Keys:SamsungAndroidUtcOffset": "+0200"})
        for plan, origin in ((named, "Der Beginn steht im Dateinamen"), (renamed, "aus dem Ende und der Videolänge")):
            for text in (details_html(plan, settings), cell_tooltip(plan, Column.ACTION)):
                self.assertIn("endete (19:24:44), nicht wann sie begann (19:23:52)", text)
                self.assertIn(origin, text)
                self.assertNotIn("weil im Bild", text)

    def test_rename_only_does_not_add_filename_exif_write_action(self) -> None:
        """Rename only must not write EXIF/container dates from filename."""
        root = Path.cwd()
        item = MediaItem(root / "IMG_20240102_030405.jpg", root, MediaKind.IMAGE)
        settings = AppSettings()
        settings.metadata.apply_mode = ApplyMode.RENAME_ONLY
        result = analyze_item(item, RawMetadata(str(item.path), {}), settings.metadata)

        plan = build_plans([result], settings)[0]

        self.assertNotIn(ActionKind.WRITE_EXIF_FROM_FILENAME, [action.kind for action in plan.actions])


class ScanPipelineTests(unittest.TestCase):
    def test_batch_previews_preserve_order_and_reserve_only_real_targets(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        items = [MediaItem(root / f"img{i}.jpg", root, MediaKind.IMAGE) for i in range(5)]

        def read(chunk: list[MediaItem], _tool: str) -> dict[Path, RawMetadata]:
            records = {}
            for item in reversed(chunk):
                tags = {"EXIF:DateTimeOriginal": "2024:01:01 12:00:00"}
                if item == items[0]:
                    tags["EXIF:UserComment"] = "VacationMediaProcessor normalized timestamps"
                records[item.path] = RawMetadata(str(item.path), tags)
            return records

        for workers in (1, 3):
            settings = AppSettings(exiftool_read_batch_size=2, exiftool_parallel_batches=workers)
            previews = []
            with (
                self.subTest(workers=workers),
                patch("vmp.pipeline.scan.resolve_required_tool"),
                patch("vmp.pipeline.scan.read_metadata_batch", side_effect=read),
            ):
                plans = scan_files(items, settings, scanned_callback=previews.append)
                self.assertEqual([plan.analysis.item for plan in plans], items)
                self.assertEqual(previews, plans)
                self.assertEqual(
                    [p.final_path.name for p in plans],
                    [
                        "img0.jpg",
                        "20240101_120000.jpg",
                        "20240101_120000-2.jpg",
                        "20240101_120000-3.jpg",
                        "20240101_120000-4.jpg",
                    ],
                )
                settings.metadata.apply_mode = ApplyMode.RENAME_ONLY
                renames = scan_files(items, settings)
                self.assertEqual(renames[1].final_path, plans[1].final_path)
                self.assertEqual(renames[0].final_path.name, "20240101_120000-5.jpg")


class ProbeFieldCarryOverTests(unittest.TestCase):
    """Re-analysis must not drop what FFprobe added after the ExifTool pass."""

    @staticmethod
    def _result(**overrides) -> AnalysisResult:
        root = Path("C:/trip")
        item = MediaItem(root / "clip.mp4", root, MediaKind.VIDEO)
        fields = {
            "item": item,
            "metadata": RawMetadata(str(item.path), {}),
            "resolved": ResolvedTimestamp(None, None, None, Confidence.LOW),
            "status": PlanStatus.OK,
        }
        return AnalysisResult(**{**fields, **overrides})

    def test_ffprobe_fields_survive_a_pure_exiftool_reanalysis(self) -> None:
        previous = self._result(width=3840, height=2160, codec="hevc", fps=59.94, has_depth=True)
        refreshed = carry_over_probe_fields(self._result(), previous)

        self.assertEqual(
            (refreshed.width, refreshed.height, refreshed.codec, refreshed.fps),
            (3840, 2160, "hevc", 59.94),
        )
        self.assertTrue(refreshed.has_depth)

    def test_freshly_analyzed_values_win_over_the_previous_ones(self) -> None:
        previous = self._result(width=1920, height=1080, codec="h264", fps=30.0)
        refreshed = carry_over_probe_fields(self._result(width=3840, height=2160, codec="hevc"), previous)

        self.assertEqual((refreshed.width, refreshed.height, refreshed.codec), (3840, 2160, "hevc"))
        self.assertEqual(refreshed.fps, 30.0)


class SettingsPersistenceTests(unittest.TestCase):
    """Settings persistence regression tests."""

    def test_load_settings_defaults_missing_skip_backup_to_false(self) -> None:
        """Old settings files without skip_backup must still load with the default off."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_file = root / "settings.json"
            settings_file.write_text(
                json.dumps(
                    {
                        "recursive": False,
                        "table_font_size": 12,
                        "videos": {
                            "fhd_crf": 24,
                            "uhd_crf": 30,
                        },
                    }
                ),
                encoding="utf-8",
            )
            with (
                patch("vmp.core.settings.settings_path", return_value=settings_file),
                patch(
                    "vmp.core.settings.fallback_settings_path",
                    return_value=root / "fallback.json",
                ),
            ):
                settings = load_settings()
        self.assertFalse(settings.skip_backup)
        self.assertEqual(settings.table_font_size, 12)
        self.assertEqual(settings.videos.fhd_crf, 24)
        self.assertEqual(settings.videos.qhd_crf, 26)
        self.assertEqual(settings.videos.uhd_crf, 30)
        self.assertEqual(settings.videos.qhd_long_edge_threshold, 2000)
        self.assertEqual(settings.videos.uhd_long_edge_threshold, 3000)
        self.assertEqual(settings.lasso_thumbnail_workers, 8)
        self.assertEqual(settings.exiftool_read_batch_size, 20)
        self.assertEqual(settings.exiftool_parallel_batches, 4)
        self.assertEqual(settings.folder_drop_behavior, "ask")

    def test_column_choice_from_before_the_designs_gets_the_new_default(self) -> None:
        """Back then nothing was hidden; since then an empty list is a choice of the user.

        The column for places is newer than that.
        """
        for payload, expected in (
            ({"table_hidden_columns": []}, AppSettings().table_hidden_columns),
            ({"table_hidden_columns": ["GPS"]}, ["GPS"]),
            ({"table_hidden_columns": [], "theme": "dark"}, []),
            ({"table_hidden_columns": ["GPS"], "metadata": {}}, ["GPS", "PLACE"]),
            ({"table_hidden_columns": ["GPS"], "metadata": {"write_place": True}}, ["GPS"]),
        ):
            with self.subTest(payload=payload), tempfile.TemporaryDirectory() as tmp:
                settings_file = Path(tmp) / "settings.json"
                settings_file.write_text(json.dumps(payload), encoding="utf-8")
                with patch("vmp.core.settings.settings_path", return_value=settings_file):
                    self.assertEqual(load_settings().table_hidden_columns, expected)

    def test_skip_backup_round_trips_through_save_and_load(self) -> None:
        """The skip-backup toggle must persist and restore through the JSON settings file."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_file = root / "settings.json"
            with (
                patch("vmp.core.settings.settings_dir", return_value=root),
                patch(
                    "vmp.core.settings.settings_path",
                    return_value=settings_file,
                ),
                patch(
                    "vmp.core.settings.fallback_settings_path",
                    return_value=root / "fallback.json",
                ),
            ):
                original = AppSettings(skip_backup=True, table_font_size=13)
                save_settings(original)
                loaded = load_settings()
        self.assertTrue(loaded.skip_backup)
        self.assertEqual(loaded.table_font_size, 13)

    def test_diff_tools_and_after_exif_round_trip_through_save_and_load(self) -> None:
        """The new after-EXIF and diff-tool settings must persist through JSON."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_file = root / "settings.json"
            with (
                patch("vmp.core.settings.settings_dir", return_value=root),
                patch(
                    "vmp.core.settings.settings_path",
                    return_value=settings_file,
                ),
                patch(
                    "vmp.core.settings.fallback_settings_path",
                    return_value=root / "fallback.json",
                ),
            ):
                original = AppSettings(
                    skip_backup=False,
                    read_after_exif=True,
                )
                original.videos.limit_to_fhd = True
                original.videos.limit_to_30_fps = True
                original.metadata.set_filesystem_dates = False
                original.diff_tools.image = '"imgdiff.exe" $source $target'
                original.diff_tools.video = '"viddiff.exe" $source $target'
                original.diff_tools.text = '"textdiff.exe" $source $target'
                save_settings(original)
                loaded = load_settings()
        self.assertTrue(loaded.read_after_exif)
        self.assertTrue(loaded.videos.limit_to_fhd)
        self.assertTrue(loaded.videos.limit_to_30_fps)
        self.assertFalse(loaded.metadata.set_filesystem_dates)
        self.assertEqual(loaded.diff_tools.image, '"imgdiff.exe" $source $target')
        self.assertEqual(loaded.diff_tools.video, '"viddiff.exe" $source $target')
        self.assertEqual(loaded.diff_tools.text, '"textdiff.exe" $source $target')

    def test_lasso_settings_round_trip_through_save_and_load(self) -> None:
        """Trip Lasso workflow/cache settings must persist through JSON."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_file = root / "settings.json"
            with (
                patch("vmp.core.settings.settings_dir", return_value=root),
                patch(
                    "vmp.core.settings.settings_path",
                    return_value=settings_file,
                ),
                patch(
                    "vmp.core.settings.fallback_settings_path",
                    return_value=root / "fallback.json",
                ),
            ):
                original = AppSettings()
                original.lasso_load_target_after_move = True
                original.lasso_thumbnail_cache_mode = "disk"
                original.lasso_thumbnail_workers = 6
                original.lasso_thumbnail_display_size = 180
                original.images.parallel_workers = 12
                original.exiftool_read_batch_size = 33
                original.exiftool_parallel_batches = 4
                original.folder_drop_behavior = "add"

                save_settings(original)
                loaded = load_settings()

        self.assertTrue(loaded.lasso_load_target_after_move)
        self.assertEqual(loaded.lasso_thumbnail_cache_mode, "disk")
        self.assertEqual(loaded.lasso_thumbnail_workers, 6)
        self.assertEqual(loaded.lasso_thumbnail_display_size, 180)
        self.assertEqual(loaded.images.parallel_workers, 12)
        self.assertEqual(loaded.exiftool_read_batch_size, 33)
        self.assertEqual(loaded.exiftool_parallel_batches, 4)
        self.assertEqual(loaded.folder_drop_behavior, "add")

    def test_parallel_worker_settings_are_clamped_on_load(self) -> None:
        """Persisted worker counts must stay inside safe ranges."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_file = root / "settings.json"
            settings_file.write_text(
                json.dumps(
                    {
                        "lasso_thumbnail_workers": 99,
                        "exiftool_read_batch_size": 0,
                        "exiftool_parallel_batches": 99,
                        "images": {"parallel_workers": 0},
                    }
                ),
                encoding="utf-8",
            )
            with (
                patch("vmp.core.settings.settings_path", return_value=settings_file),
                patch(
                    "vmp.core.settings.fallback_settings_path",
                    return_value=root / "fallback.json",
                ),
            ):
                loaded = load_settings()

        self.assertEqual(loaded.lasso_thumbnail_workers, 12)
        self.assertEqual(loaded.images.parallel_workers, 1)
        self.assertEqual(loaded.exiftool_read_batch_size, 1)
        self.assertEqual(loaded.exiftool_parallel_batches, 8)


class CommandTemplateTests(unittest.TestCase):
    """External tool template regression tests."""

    def test_expand_command_template_substitutes_source_and_target(self) -> None:
        """The diff template helper must substitute both placeholders."""
        args = expand_command_template(
            '"tool.exe" --left "$source" --right "$target"',
            source=Path("backup file.jpg"),
            target=Path("current file.jpg"),
        )
        self.assertEqual(args[0], "tool.exe")
        self.assertIn("backup file.jpg", args)
        self.assertIn("current file.jpg", args)

    def test_command_template_rejects_directory_as_executable(self) -> None:
        """A tool folder is not a runnable diff command."""
        with tempfile.TemporaryDirectory() as tmp:
            error = command_template_error(f'"{tmp}" "$source" "$target"')
        self.assertIsNotNone(error)
        self.assertIn("Ordner", str(error))

    def test_launch_command_template_uses_executable_parent_as_cwd(self) -> None:
        """Portable GUI tools should start from their own directory so adjacent DLLs are found."""
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "video-compare.exe"
            exe.write_bytes(b"fake")
            with patch("vmp.core.processes.subprocess.Popen") as popen:
                popen.return_value.pid = 123
                popen.return_value.wait.side_effect = subprocess.TimeoutExpired(cmd=str(exe), timeout=2.0)
                launch_command_template(
                    f'"{exe}" -W "$source" "$target"', source=Path("left.mp4"), target=Path("right.mp4")
                )

        args, kwargs = popen.call_args
        self.assertEqual(Path(args[0][0]).resolve(), exe.resolve())
        self.assertEqual(Path(kwargs["cwd"]).resolve(), exe.parent.resolve())


class ToolStartupTests(unittest.TestCase):
    """Startup tool-check regression tests."""

    def test_missing_pipeline_tools_checks_only_required_paths(self) -> None:
        """Startup checks must ignore optional helper launchers."""
        settings = AppSettings()
        settings.tools.exiftool = "exiftool-bin"
        settings.tools.ffmpeg = "ffmpeg-bin"
        settings.tools.ffprobe = "ffprobe-bin"
        settings.tools.xnconvert = "nconvert-bin"
        settings.tools.xnconvert_gui = "xnconvert-gui"
        settings.tools.xnviewmp = "xnviewmp"
        settings.tools.shutter_encoder = "shutter-encoder"
        seen: list[str] = []

        def fake_resolve(value: str) -> str | None:
            seen.append(value)
            return None

        with patch("vmp.gui.main.window.resolve_executable", side_effect=fake_resolve):
            missing = _missing_pipeline_tools(settings)

        self.assertEqual(
            seen,
            ["exiftool-bin", "ffmpeg-bin", "ffprobe-bin", "nconvert-bin"],
        )
        self.assertEqual(
            missing,
            [
                ("ExifTool", "exiftool-bin"),
                ("FFmpeg", "ffmpeg-bin"),
                ("FFprobe", "ffprobe-bin"),
                ("NConvert", "nconvert-bin"),
            ],
        )


class SettingsDialogTests(unittest.TestCase):
    """Settings dialog validation regression tests."""

    def test_diff_tool_template_directory_shows_error_and_does_not_save(self) -> None:
        """Saving should reject a diff template whose command points at a folder."""
        qt_application()
        with tempfile.TemporaryDirectory() as tmp:
            settings = AppSettings()
            settings.diff_tools.video = f'"{tmp}" "$source" "$target"'
            dialog = SettingsDialog(settings)
            with (
                patch("vmp.gui.settings.dialog.QMessageBox.warning") as warning,
                patch("vmp.gui.settings.dialog.save_settings") as save_settings_mock,
            ):
                dialog.save()

        warning.assert_called_once()
        save_settings_mock.assert_not_called()

    def test_surface_settings_save_parallel_worker_values(self) -> None:
        """The settings dialog should persist UI/parallelism settings into AppSettings."""
        qt_application()
        settings = AppSettings()
        with patch("vmp.gui.settings.dialog.save_settings") as save_settings_mock:
            dialog = SettingsDialog(settings)
            dialog.misc.table_font_spin.setValue(14)
            dialog.misc.image_workers_spin.setValue(11)
            dialog.misc.lasso_workers_spin.setValue(5)
            dialog.misc.exiftool_batch_size_spin.setValue(37)
            dialog.misc.exiftool_parallel_batches_spin.setValue(3)
            dialog.misc.lasso_cache_combo.setCurrentIndex(dialog.misc.lasso_cache_combo.findData("disk"))
            dialog.misc.folder_drop_combo.setCurrentIndex(dialog.misc.folder_drop_combo.findData("replace"))

            dialog.save()

        self.assertEqual(settings.table_font_size, 14)
        self.assertEqual(settings.images.parallel_workers, 11)
        self.assertEqual(settings.lasso_thumbnail_workers, 5)
        self.assertEqual(settings.exiftool_read_batch_size, 37)
        self.assertEqual(settings.exiftool_parallel_batches, 3)
        self.assertEqual(settings.lasso_thumbnail_cache_mode, "disk")
        self.assertEqual(settings.folder_drop_behavior, "replace")
        save_settings_mock.assert_called_once_with(settings)


class MainWindowCloseEventTests(WindowTestCase):
    """GUI close-path regression tests."""

    def test_close_event_syncs_sidebar_settings_before_save(self) -> None:
        """Closing the main window must persist current right-sidebar state."""
        window = self._window()
        with patch("vmp.gui.main.settings_flow.save_settings") as save_settings:
            window.workflow.run.backup_check.setChecked(False)
            window.workflow.run.recursive_check.setChecked(False)
            window.workflow.run.readback_check.setChecked(True)
            window.workflow.metadata.filesystem_dates_check.setChecked(False)
            window.workflow.images.quality_spin.setValue(91)
            event = QCloseEvent()
            window.closeEvent(event)

        self.assertTrue(window.settings_model.skip_backup)
        self.assertFalse(window.settings_model.recursive)
        self.assertTrue(window.settings_model.read_after_exif)
        self.assertFalse(window.settings_model.metadata.set_filesystem_dates)
        self.assertEqual(window.settings_model.images.jpeg_quality, 91)
        save_settings.assert_called_once()


class MainWindowPostApplyTests(WindowTestCase):
    """GUI regression tests for post-apply state updates."""

    def test_apply_completion_leaves_untouched_date_only_plans_pending(self) -> None:
        window = self._window()
        item = MediaItem(Path.cwd() / "IMG_20240102.jpg", Path.cwd(), MediaKind.IMAGE)
        settings = window.settings_model
        settings.metadata.apply_mode = ApplyMode.RENAME_ONLY
        result = analyze_item(item, RawMetadata(str(item.path), {}), settings.metadata)
        window.plans = build_plans([result], settings)
        self.assertIsNone(window.plans[0].final_path)
        window._applied_plans = window.plans.copy()
        with patch.object(QMessageBox, "information"):
            window.on_apply_finished(PipelineReport("run"))
        self.assertNotEqual(result.status, PlanStatus.DONE)

    def test_stats_show_delta_only_for_applied_category(self) -> None:
        """The status bar should show a before/after delta only for touched media kinds."""
        window = self._window()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image_path = root / "photo.jpg"
            video_path = root / "clip.mp4"
            image_path.write_bytes(b"a" * 80)
            video_path.write_bytes(b"b" * 200)
            image_plan = MediaPlan(
                analysis=AnalysisResult(
                    item=MediaItem(image_path, root, MediaKind.IMAGE, size=80),
                    metadata=RawMetadata(str(image_path), {}),
                    resolved=ResolvedTimestamp(None, None, None, Confidence.LOW),
                    status=PlanStatus.OK,
                ),
                final_path=image_path,
            )
            video_plan = MediaPlan(
                analysis=AnalysisResult(
                    item=MediaItem(video_path, root, MediaKind.VIDEO, size=200),
                    metadata=RawMetadata(str(video_path), {}),
                    resolved=ResolvedTimestamp(None, None, None, Confidence.LOW),
                    status=PlanStatus.OK,
                ),
                final_path=video_path,
            )
            window.plans = [image_plan, video_plan]
            window._original_sizes = {image_path: 100}

            window._update_stats()

            stats = window.stats_label.text()

        self.assertIn("Bilder: 1 (100 B -> 80 B)", stats)
        self.assertIn("Videos: 1 (200 B)", stats)
        self.assertIn("Gesamt: 2 (300 B -> 280 B)", stats)

    def test_remove_active_paths_drops_results_plans_and_updates_stats(self) -> None:
        """Removing rows from the table must remove them from the active pipeline state."""
        window = self._window()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image_path = root / "IMG_20240101_120000.jpg"
            video_path = root / "VID_20240101_120000.mp4"
            image_path.write_bytes(b"a" * 80)
            video_path.write_bytes(b"b" * 200)
            img_result = AnalysisResult(
                item=MediaItem(image_path, root, MediaKind.IMAGE),
                metadata=RawMetadata(str(image_path), {"EXIF:DateTimeOriginal": "2024:01:01 12:00:00"}),
                resolved=ResolvedTimestamp(datetime(2024, 1, 1, 12, 0, 0), None, None, Confidence.HIGH),
                status=PlanStatus.OK,
            )
            vid_result = AnalysisResult(
                item=MediaItem(video_path, root, MediaKind.VIDEO),
                metadata=RawMetadata(str(video_path), {"QuickTime:CreateDate": "2024:01:01 11:00:00"}),
                resolved=ResolvedTimestamp(datetime(2024, 1, 1, 12, 0, 0), None, None, Confidence.HIGH),
                status=PlanStatus.OK,
            )
            window.results = [img_result, vid_result]
            window.plans = [
                MediaPlan(img_result, final_path=image_path),
                MediaPlan(vid_result, final_path=video_path),
            ]
            window.populate_table()

            removed = window._remove_active_paths([image_path], "Test")

        self.assertEqual(removed, 1)
        self.assertEqual([result.item.path for result in window.results], [video_path])
        self.assertEqual([plan.analysis.item.path for plan in window.plans], [video_path])
        self.assertEqual(window.table.model().rowCount(), 1)
        self.assertIn("Bilder: 0", window.stats_label.text())
        self.assertIn("Videos: 1", window.stats_label.text())

    def test_remove_selected_rows_ignores_hidden_filtered_rows(self) -> None:
        """Ctrl+A/range selections with filters must act only on visible rows."""
        window = self._window()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = [root / f"IMG_20240101_12000{idx}.dat" for idx in range(3)]
            for path in paths:
                path.write_bytes(b"data")
            results = [
                AnalysisResult(
                    item=MediaItem(path, root, MediaKind.IMAGE),
                    metadata=RawMetadata(str(path), {"EXIF:DateTimeOriginal": "2024:01:01 12:00:00"}),
                    resolved=ResolvedTimestamp(datetime(2024, 1, 1, 12, 0, 0), None, None, Confidence.HIGH),
                    status=PlanStatus.OK,
                )
                for path in paths
            ]
            window.results = results
            window.plans = [MediaPlan(result, final_path=result.item.path) for result in results]
            window.populate_table()
            window.table.setRowHidden(1, True)
            window.table.selectAll()

            with patch(
                "vmp.gui.main.window.QMessageBox.question",
                return_value=QMessageBox.StandardButton.Yes,
            ):
                window.remove_selected_rows_from_table()

        self.assertEqual([result.item.path for result in window.results], [paths[1]])
        self.assertEqual(window.table.model().rowCount(), 1)
        self.assertIn("Bilder: 1", window.stats_label.text())

    def test_workflow_refresh_is_debounced_for_repeated_sidebar_changes(self) -> None:
        """Repeated sidebar edits should restart one timer instead of rebuilding immediately."""
        window = self._window()
        with patch.object(window._workflow_refresh_timer, "start") as start:
            window._schedule_workflow_refresh()
            window._schedule_workflow_refresh()
            window._schedule_workflow_refresh()
        self.assertEqual(start.call_count, 3)

    def test_changed_settings_update_the_table_and_keep_the_selection(self) -> None:
        window = self._window()
        root = Path.cwd()
        tags = {"EXIF:DateTimeOriginal": "2024:01:01 12:00:00"}
        items = [MediaItem(root / name, root, MediaKind.IMAGE) for name in ("a.heic", "b.heic", "c.heic")]
        window.results = [
            analyze_item(item, RawMetadata(str(item.path), tags), window.settings_model.metadata) for item in items
        ]
        window._refresh_plans_from_results()
        window.table.selectRow(1)
        self.assertTrue(window.table.text(1, Column.TARGET).endswith(".jpg"))

        window.settings_model.images.heic_heif_to_jpg = False
        window._refresh_plans_from_results()

        self.assertTrue(window.table.text(1, Column.TARGET).endswith(".heic"))
        self.assertEqual(window.table.selected_rows(), [1])

    def _window_with_two_files(self) -> MainWindow:
        """Open a window with a picture that is ready and one without a date."""
        window = self._window()
        root = Path.cwd()
        for name, tags in (("a.jpg", {"EXIF:DateTimeOriginal": "2024:01:01 12:00:00"}), ("b.jpg", {})):
            item = MediaItem(root / name, root, MediaKind.IMAGE)
            window.results.append(analyze_item(item, RawMetadata(name, tags), window.settings_model.metadata))
        window._refresh_plans_from_results()
        window.populate_table()
        return window

    def test_card_of_the_overview_reduces_the_table_to_its_group(self) -> None:
        window = self._window_with_two_files()
        table = window.table
        for group, hidden in ((FileGroup.REVIEW, [True, False]), (FileGroup.READY, [False, True])):
            window.overview.groupChosen.emit(group)
            self.assertEqual([table.isRowHidden(row) for row in range(2)], hidden)
        window.overview.groupChosen.emit(FileGroup.ALL)
        self.assertFalse(table.isRowHidden(0) or table.isRowHidden(1))

    def test_choice_of_finished_files_ends_when_there_are_none(self) -> None:
        window = self._window_with_two_files()
        window.plans[0].analysis.status = PlanStatus.DONE
        window.populate_table()
        window.overview._cards[FileGroup.DONE].click()
        self.assertTrue(window.table.isRowHidden(1))
        window.plans[0].analysis.status = PlanStatus.OK
        window.populate_table()
        self.assertFalse(window.table.isRowHidden(0) or window.table.isRowHidden(1))

    def test_card_without_files_cannot_be_clicked(self) -> None:
        window = self._window_with_two_files()
        cards = window.overview._cards
        self.assertEqual(
            {group for group, card in cards.items() if card.isEnabled()},
            {FileGroup.IMAGES, FileGroup.READY, FileGroup.REVIEW, FileGroup.WITHOUT_GPS, FileGroup.ALL},
        )
        cards[FileGroup.WITHOUT_GPS].click()
        for result in window.results:
            result.metadata.tags["Composite:GPSPosition"] = "43.77, 11.26"
        window.populate_table()
        self.assertFalse(cards[FileGroup.WITHOUT_GPS].isEnabled())
        self.assertEqual(window.overview.chosen, FileGroup.ALL)

    def test_position_beside_a_placeholder_is_corrected_in_finished_files_too(self) -> None:
        """Earlier versions added a position to a video and left 0/0 beside it."""
        window = self._window_with_two_files()
        [_picture, video] = window.plans
        video.analysis.status = window.plans[0].analysis.status = PlanStatus.DONE
        video.analysis.item = MediaItem(Path("a.mp4").resolve(), Path.cwd(), MediaKind.VIDEO)
        video.analysis.metadata.tags.update({"Keys:GPSCoordinates": "43.77 11.26", "UserData:GPSCoordinates": "0 0"})
        self.assertEqual(window._open_plans(), [video])
        mode = window.workflow.run.apply_mode_combo
        mode.setCurrentIndex(mode.findData(ApplyMode.RENAME_ONLY.value))
        self.assertEqual(window._open_plans(), [])
        mode.setCurrentIndex(mode.findData(ApplyMode.FULL_NORMALIZE.value))
        self.assertEqual(window._open_plans(), [video])
        window._mark_applied(1, ApplyItemUpdate("run", video.analysis.item.path))
        self.assertEqual(window._open_plans(), [])

    def test_removed_position_without_a_hemisphere_does_not_disturb_a_run(self) -> None:
        window = self._window_with_two_files()
        tags = window.plans[0].analysis.metadata.tags
        tags.update({"GPS:GPSLatitude": "", "GPS:GPSLongitude": ""})
        window._mark_applied(0, ApplyItemUpdate("run", window.plans[0].analysis.item.path))
        self.assertNotIn("GPS:GPSLatitude", tags)

    def test_choice_survives_while_the_files_are_read_again(self) -> None:
        window = self._window_with_two_files()
        window.overview.choose(FileGroup.WITHOUT_GPS)
        plans = window.plans
        window.overview.count([])
        window.overview.count(plans)
        self.assertEqual(window.overview.chosen, FileGroup.WITHOUT_GPS)

    def test_other_design_keeps_the_open_files_and_what_is_shown_of_them(self) -> None:
        self.addCleanup(apply_design, qt_application(), "light")
        window = self._window_with_two_files()
        window.settings_model.language = DEFAULT_LANGUAGE  # Filters only stay while the texts are the same.
        window.overview.choose(FileGroup.IMAGES)
        window.table._set_filter(Column.FILE, ColumnFilter(contains="b"))
        window.table.selectRow(1)
        window.workflow._sections[window.workflow.images].header.click()
        settings = window.settings_model
        replacements: list[MainWindow] = []
        window.replaced.connect(replacements.append)
        with (
            patch("vmp.gui.main.window.load_settings", return_value=settings),
            patch("vmp.gui.main.window.configure_logging", return_value=Path("log.txt")),
            patch("vmp.gui.main.window.setup_gui_logging"),
            patch("vmp.gui.main.window.resolve_executable", return_value="tool"),
            patch("vmp.gui.main.settings_flow.save_settings"),
        ):
            settings.theme = "light"
            window.toggle_design()
            replacement = replacements[0]
            self.addCleanup(replacement.close)
            self.assertEqual(replacement.table.model().rowCount(), 2)
            self.assertEqual(set(replacement._row_by_path), {result.item.path for result in window.results})
            self.assertEqual(replacement.overview.chosen, FileGroup.IMAGES)
            self.assertTrue(replacement.table.isRowHidden(0))
            self.assertEqual(replacement.table.selected_rows(), [1])
            self.assertIn("b.jpg", replacement.details.toPlainText())
            self.assertTrue(replacement.workflow._sections[replacement.workflow.images].header.isChecked())
        self.assertEqual(settings.theme, "dark")

    def test_division_between_table_and_sidebar_is_remembered(self) -> None:
        window = self._window(AppSettings(sidebar_width=370))
        self.addCleanup(window.close)
        window.resize(1600, 800)
        window.show()
        self.assertEqual(window.splitter.sizes()[1], 370)
        window.splitter.setSizes([1, 0])  # What dragging the edge to the right border does.
        with patch("vmp.gui.main.settings_flow.save_settings"):
            window._save_settings()
        self.assertEqual(window.settings_model.sidebar_width, 0)

    def test_double_click_on_the_large_preview_opens_the_selected_file(self) -> None:
        window = self._window()
        self.addCleanup(window.close)
        root = Path.cwd()
        items = [MediaItem(root / name, root, MediaKind.IMAGE) for name in ("a.jpg", "b.jpg")]
        window.results = [analyze_item(item, RawMetadata(str(item.path), {}), MetadataSettings()) for item in items]
        window.plans = build_plans(window.results, window.settings_model)
        window.populate_table()
        preview = window.findChild(PreviewLabel)
        with patch("vmp.gui.main.table_actions.open_in_default_app") as open_file:
            QTest.mouseDClick(preview, Qt.MouseButton.LeftButton)
            open_file.assert_not_called()
            window.table.selectRow(1)
            QTest.mouseDClick(preview, Qt.MouseButton.LeftButton)
        open_file.assert_called_once_with(window, items[1].path)

    def test_dragged_and_hidden_columns_survive_resizing_and_restart(self) -> None:
        """Only automatic columns follow the window; the user's choices stay as they are."""
        settings = AppSettings()

        def show_table() -> MediaTable:
            table = MediaTable(settings)
            self.addCleanup(table.close)
            table.resize(1600, 400)
            table.show()
            return table

        table = show_table()
        automatic_width = table.columnWidth(Column.ACTION)
        table.setColumnWidth(Column.FILE, 222)  # What dragging the edge does.
        table.show_column(Column.GPS, False)
        table.resize(1300, 400)
        self.assertEqual(table.columnWidth(Column.FILE), 222)
        self.assertLess(table.columnWidth(Column.ACTION), automatic_width)
        self.assertEqual(sum(table.columnWidth(column) for column in Column), table.viewport().width())

        restarted = show_table()
        self.assertEqual(restarted.columnWidth(Column.FILE), 222)
        self.assertTrue(restarted.isColumnHidden(Column.GPS))
        restarted._fit_automatically(Column.FILE)
        self.assertNotEqual(restarted.columnWidth(Column.FILE), 222)

    def test_tolerance_change_reanalyzes_existing_scan_results(self) -> None:
        """The live tolerance control must update WARN/OK decisions without a rescan."""
        window = self._window()
        root = Path.cwd()
        item = MediaItem(root / "photo.jpg", root, MediaKind.IMAGE)
        raw = RawMetadata(
            str(item.path),
            {
                "EXIF:DateTimeOriginal": "2026:01:02 03:04:05",
                "EXIF:CreateDate": "2026:01:02 03:05:05",
            },
        )
        initial = analyze_item(item, raw, window.settings_model.metadata)
        self.assertEqual(initial.status, PlanStatus.OK)
        window.results = [initial]

        window.workflow.metadata.tolerance_spin.setValue(0)
        window._apply_workflow_refresh()

        self.assertEqual(window.results[0].status, PlanStatus.WARN)
        self.assertTrue(any("Conflicting local" in warning for warning in window.results[0].warnings))

    def test_apply_flushes_debounced_workflow_plan_before_starting_worker(self) -> None:
        """Apply must use the current sidebar settings, never the stale pre-debounce plan."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "photo.heic"
            source.write_bytes(b"image")
            result = AnalysisResult(
                item=MediaItem(source, root, MediaKind.IMAGE),
                metadata=RawMetadata(str(source), {}),
                resolved=ResolvedTimestamp(datetime(2026, 1, 2, 3, 4, 5), None, None, Confidence.HIGH),
                status=PlanStatus.OK,
            )
            stale = MediaPlan(
                analysis=result,
                actions=[PlannedAction(ActionKind.IMAGE_CONVERT, "stale conversion", source)],
                final_path=root / "20260102_030405.jpg",
            )
            current = MediaPlan(
                analysis=result,
                actions=[PlannedAction(ActionKind.METADATA_NORMALIZE, "current metadata", source)],
                final_path=root / "20260102_030405.heic",
            )
            window = self._window()
            window.roots = [root]
            window.results = [result]
            window.plans = [stale]

            def install_current_plan() -> None:
                window.plans = [current]

            with (
                patch.object(window, "_refresh_plans_from_results", side_effect=install_current_plan) as refresh,
                patch.object(window, "_start_worker") as start_worker,
                patch("vmp.gui.main.apply_flow.RunConfirmation.exec", return_value=QDialog.DialogCode.Accepted),
            ):
                window.run_plans([stale], "Apply?")

        refresh.assert_called_once()
        worker = start_worker.call_args.args[0]
        self.assertEqual(worker._plans, [current])

    def test_failed_file_stays_planned_and_can_be_retried(self) -> None:
        """One failure must neither lose the source path nor block the next run."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "photo.jpg"
            target = root / "20260102_030405.jpg"
            source.write_bytes(b"source")
            result = AnalysisResult(
                item=MediaItem(source, root, MediaKind.IMAGE),
                metadata=RawMetadata(str(source), {}),
                resolved=ResolvedTimestamp(None, None, None, Confidence.LOW),
                status=PlanStatus.OK,
            )
            window = self._window()
            window.results = [result]
            window.plans = [MediaPlan(analysis=result, final_path=target)]
            window.populate_table()
            window.on_apply_item_updated(ApplyItemUpdate("run", source))
            self.assertEqual(window.plans[0].final_path, target)
            self.assertEqual(result.status, PlanStatus.OK)
            window.on_apply_item_updated(
                ApplyItemUpdate(
                    run_id="run",
                    source_path=source,
                    final_path=None,
                    errors=["target appeared"],
                )
            )

        self.assertEqual(window.plans[0].final_path, target)
        self.assertEqual(window.plans[0].analysis.item.path, source)
        self.assertEqual(window.plans[0].analysis.status, PlanStatus.WARN)
        self.assertIn("target appeared", window.plans[0].analysis.warnings)

    def test_diff_backup_is_discovered_from_manifest_when_memory_map_is_empty(self) -> None:
        """Diff actions should remain available after a rescan/restart when a backup exists."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            original = root / "clip.mov"
            current = root / "20260606_105018.mp4"
            backup = root / "_VacationMediaProcessor_Backup" / "20260606_110000" / "clip.mov"
            manifest = root / "_VacationMediaProcessor_Manifest" / "20260606_110000_after.json"
            current.write_bytes(b"current")
            backup.parent.mkdir(parents=True)
            backup.write_bytes(b"backup")
            manifest.parent.mkdir(parents=True)
            manifest.write_text(
                json.dumps(
                    {
                        "files": {
                            "clip.mov": {
                                "original_path": str(original),
                                "file_path": str(current),
                                "final_path": str(current),
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            window = self._window()
            window.settings_model.skip_backup = True
            plan = MediaPlan(
                analysis=AnalysisResult(
                    item=MediaItem(current, root, MediaKind.VIDEO),
                    metadata=RawMetadata(str(current), {}),
                    resolved=ResolvedTimestamp(None, None, None, Confidence.LOW),
                    status=PlanStatus.DONE,
                ),
                final_path=current,
            )

            self.assertEqual(window._original_of(plan).resolve(), backup.resolve())

    def test_apply_item_update_refreshes_only_finished_row_and_enables_diff(self) -> None:
        """A per-file apply update should patch the row and expose diff only after DONE."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "photo.heic"
            final = root / "20260425_191502.jpg"
            backup = root / "_VacationMediaProcessor_Backup" / "20260606_110000" / "photo.heic"
            source.write_bytes(b"original")
            final.write_bytes(b"converted-jpeg")
            backup.parent.mkdir(parents=True)
            backup.write_bytes(b"backup")
            settings = AppSettings()
            settings.diff_tools.image = '"diff.exe" "$source" "$target"'
            window = self._window(settings)
            plan = MediaPlan(
                analysis=AnalysisResult(
                    item=MediaItem(source, root, MediaKind.IMAGE),
                    metadata=RawMetadata(str(source), {}),
                    resolved=ResolvedTimestamp(None, None, None, Confidence.LOW),
                    status=PlanStatus.OK,
                ),
                final_path=final,
            )
            window.plans = [plan]
            window.populate_table()

            self.assertIsNone(window._original_of(plan))
            with patch.object(window, "populate_table") as populate_table:
                window.on_apply_item_updated(
                    ApplyItemUpdate(
                        run_id="20260606_110000",
                        source_path=source,
                        final_path=final,
                        backup_path=backup,
                        changed=True,
                        original_size=100,
                        current_size=14,
                    )
                )

            populate_table.assert_not_called()
            self.assertEqual(plan.analysis.status, PlanStatus.DONE)
            self.assertEqual(plan.analysis.item.path, final)
            self.assertEqual(window.table.text(0, Column.STATUS), "Fertig")
            self.assertEqual(window.table.text(0, Column.FILE), "20260425_191502.jpg")
            self.assertEqual(window._original_of(plan), backup)

    def test_readback_diff_button_opens_before_after_json_with_textdiff(self) -> None:
        """The post-readback diff button should launch Textdiff with before/after JSONs."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before_json = root / "_VacationMediaProcessor_Manifest" / "20260606_110000_before.json"
            after_json = root / "_VacationMediaProcessor_Manifest" / "20260606_110000_after.json"
            before_json.parent.mkdir(parents=True)
            before_json.write_text("{}", encoding="utf-8")
            after_json.write_text("{}", encoding="utf-8")
            settings = AppSettings()
            settings.diff_tools.text = '"diff.exe" "$source" "$target"'
            window = self._window(settings)
            with patch("vmp.gui.main.diff_actions.launch_command_template") as launch_command_template:
                window.roots = [root]

                paths = window._readback_manifest_paths_for_run("20260606_110000")
                window._set_readback_diff_paths(paths)
                window.open_readback_diff()

        expected_paths = (before_json, after_json)
        self.assertEqual(paths, expected_paths)
        self.assertTrue(window.workflow.run.readback_diff_button.isEnabled())
        launch_command_template.assert_called_once_with(
            settings.diff_tools.text,
            source=expected_paths[0],
            target=expected_paths[1],
        )

    def test_row_textdiff_reads_fresh_exif_snapshots_then_launches_textdiff(self) -> None:
        """The row textdiff action should compare fresh ExifTool JSON for backup/current files."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backup = root / "_VacationMediaProcessor_Backup" / "20260606_110000" / "clip.mov"
            current = root / "clip.mp4"
            backup.parent.mkdir(parents=True)
            backup.write_bytes(b"backup")
            current.write_bytes(b"current")
            settings = AppSettings()
            settings.diff_tools.text = '"textdiff.exe" "$source" "$target"'
            window = self._window(settings)
            with (
                patch("vmp.gui.main.diff_actions.run_exiftool") as run_process,
                patch("vmp.gui.main.diff_actions.launch_command_template") as launch_command_template,
            ):
                run_process.return_value.stdout = '[{"ZZZ:LastTag":"last","AAA:FirstTag":"first","SourceFile":"clip"}]'
                plan = MediaPlan(
                    analysis=AnalysisResult(
                        item=MediaItem(current, root, MediaKind.VIDEO),
                        metadata=RawMetadata(str(current), {}),
                        resolved=ResolvedTimestamp(None, None, None, Confidence.LOW),
                        status=PlanStatus.DONE,
                    ),
                    final_path=current,
                )
                window.plans = [plan]
                window._backup_paths[current] = backup

                window._open_exif_diff(plan)

                self.assertEqual(run_process.call_count, 2)
                args_before = run_process.call_args_list[0].args[0]
                args_after = run_process.call_args_list[1].args[0]
                self.assertIn("-all:all", args_before)
                self.assertEqual(args_before[-1], str(backup))
                self.assertEqual(args_after[-1], str(current))
                launch_command_template.assert_called_once()
                _, kwargs = launch_command_template.call_args
                self.assertTrue(kwargs["source"].name.endswith("_before_exif.json"))
                self.assertTrue(kwargs["target"].name.endswith("_after_exif.json"))
                self.assertTrue(kwargs["source"].exists())
                self.assertTrue(kwargs["target"].exists())
                before_text = kwargs["source"].read_text(encoding="utf-8")
                self.assertLess(before_text.index('"AAA:FirstTag"'), before_text.index('"SourceFile"'))
                self.assertLess(before_text.index('"SourceFile"'), before_text.index('"ZZZ:LastTag"'))


class ManifestSnapshotTests(unittest.TestCase):
    """Before/after manifest regression tests."""

    def test_before_after_manifests_share_original_filename_keys_and_entry_shape(self) -> None:
        """Before/after manifests should be easy to compare side by side in diff tools."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before_file = root / "IMG_0001.heic"
            after_file = root / "20260425_191502.jpg"
            before_file.write_bytes(b"before")
            after_file.write_bytes(b"after")
            item = MediaItem(before_file, root, MediaKind.IMAGE)
            analysis = AnalysisResult(
                item=item,
                metadata=RawMetadata(
                    str(before_file),
                    {
                        "ZZZ:LastTag": "last",
                        "AAA:FirstTag": "first",
                        "EXIF:DateTimeOriginal": "2026:04:25 19:15:02",
                    },
                ),
                resolved=ResolvedTimestamp(None, None, None, Confidence.HIGH),
                status=PlanStatus.OK,
            )
            plan = MediaPlan(analysis=analysis, final_path=after_file)
            after_metadata = {
                after_file: RawMetadata(
                    str(after_file),
                    {
                        "ZZZ:LastTag": "last",
                        "AAA:FirstTag": "first",
                        "EXIF:DateTimeOriginal": "2026:04:25 19:15:02",
                    },
                )
            }
            before_manifest = root / "run_before.json"
            after_manifest = root / "run_after.json"

            settings = AppSettings()
            settings.maps.mapy_api_key = "private-test-value"
            manifest = root / "run.json"
            write_manifest(manifest, root=root, settings=settings, plans=[plan], report=None)
            write_before_after_manifests(
                before_manifest,
                after_manifest,
                root=root,
                settings=settings,
                plans=[plan],
                report=None,
                after_metadata=after_metadata,
            )

            self.assertEqual(settings.maps.mapy_api_key, "private-test-value")
            for path in (manifest, before_manifest, after_manifest):
                self.assertNotIn(settings.maps.mapy_api_key, path.read_text(encoding="utf-8"))
            before_payload = json.loads(before_manifest.read_text(encoding="utf-8"))
            after_payload = json.loads(after_manifest.read_text(encoding="utf-8"))
            before_text = before_manifest.read_text(encoding="utf-8")

        self.assertEqual(before_payload["files"].keys(), after_payload["files"].keys())
        self.assertIn("IMG_0001.heic", before_payload["files"])
        self.assertNotIn("IMG_0001.heic -> 20260425_191502.jpg", before_payload["files"])
        before_entry = before_payload["files"]["IMG_0001.heic"]
        after_entry = after_payload["files"]["IMG_0001.heic"]
        self.assertEqual(before_entry.keys(), after_entry.keys())
        self.assertEqual(before_entry["file_path"], str(before_file))
        self.assertEqual(after_entry["file_path"], str(after_file))
        self.assertEqual(before_entry["metadata"]["source_file"], str(before_file))
        self.assertEqual(after_entry["metadata"]["source_file"], str(after_file))
        self.assertLess(before_text.index('"AAA:FirstTag"'), before_text.index('"EXIF:DateTimeOriginal"'))
        self.assertLess(before_text.index('"EXIF:DateTimeOriginal"'), before_text.index('"ZZZ:LastTag"'))


class ApplyParallelismTests(unittest.TestCase):
    """Apply orchestration regression tests."""

    def setUp(self) -> None:
        # These tests stub media tools to exercise scheduling/reporting only.
        # Real output integrity is covered by test_media_validation and roundtrips.
        validation = patch("vmp.pipeline.apply_item.validate_media_output")
        validation.start()
        self.addCleanup(validation.stop)

    def _make_plan(self, root: Path, name: str, kind: MediaKind) -> MediaPlan:
        source = root / name
        if not source.exists():
            source.write_bytes(b"original fixture")
        item = MediaItem(source, root, kind)
        analysis = analyze_item(
            item,
            RawMetadata(str(source), {}),
            AppSettings().metadata,
        )
        analysis.status = PlanStatus.OK
        analysis.resolved = ResolvedTimestamp(None, None, None, Confidence.LOW)
        return MediaPlan(analysis=analysis, final_path=source)

    def test_image_plans_use_executor_and_videos_stay_serial(self) -> None:
        """Image plans should go through the bounded pool before serial video work starts."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image_one = self._make_plan(root, "img1.jpg", MediaKind.IMAGE)
            image_two = self._make_plan(root, "img2.jpg", MediaKind.IMAGE)
            video = self._make_plan(root, "clip.mp4", MediaKind.VIDEO)
            settings = AppSettings()
            settings.skip_backup = True
            settings.images.parallel_workers = 8
            call_order: list[str] = []
            item_updates: list[ApplyItemUpdate] = []
            progress_events = []

            def fake_encode(plan, *args):
                call_order.append(plan.analysis.item.path.name)
                return False

            with (
                patch("vmp.pipeline.shared.ThreadPoolExecutor", wraps=ThreadPoolExecutor) as pool,
                patch("vmp.pipeline.apply._preflight_apply_tools"),
                patch("vmp.pipeline.apply_item.encode_media", side_effect=fake_encode),
                patch("vmp.pipeline.apply_item.write_metadata"),
                patch("vmp.pipeline.apply_item.back_up_source") as backup_source,
                patch("vmp.pipeline.apply.write_manifest"),
            ):
                report = apply_plans(
                    root,
                    [image_one, image_two, video],
                    settings,
                    callback=progress_events.append,
                    item_callback=item_updates.append,
                )

        pool.assert_called_once_with(max_workers=2)
        self.assertCountEqual(call_order[:2], ["img1.jpg", "img2.jpg"])
        self.assertEqual(call_order[2:], ["clip.mp4"])
        self.assertEqual(report.changed, 3)
        self.assertCountEqual(
            [update.source_path.name for update in item_updates], ["img1.jpg", "img2.jpg", "clip.mp4"]
        )
        self.assertTrue(all(update.changed for update in item_updates))
        backup_source.assert_not_called()
        self.assertNotIn("video_transcode", [event.phase.value for event in progress_events])

    def test_video_skip_and_failed_encode_advance_progress_and_keep_originals(self) -> None:
        """A larger output and a partial encode both leave the next clip on schedule."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plans = [self._make_plan(root, name, MediaKind.VIDEO) for name in ("large.mov", "broken.mov", "ok.mov")]
            for plan in plans:
                source = plan.analysis.item.path
                plan.final_path = source.with_suffix(".mp4")
                plan.actions = [PlannedAction(ActionKind.VIDEO_TRANSCODE, "transcode", source)]
            settings = AppSettings(skip_backup=True)
            settings.videos.always_replace_below_mb = 0
            events = []

            def encode(
                source: Path, target: Path, _crf: int, _settings: AppSettings, _size, progress, **kwargs
            ) -> None:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"large" * 100 if source.stem == "large" else b"output")
                seconds = 20 if source.stem == "large" else 10
                progress(0, seconds, "1.0x")
                if source.stem == "broken":
                    raise RuntimeError("interrupted encoder")
                progress(seconds, seconds, "1.0x")

            with (
                patch("vmp.pipeline.apply._preflight_apply_tools"),
                patch("vmp.pipeline.apply.video_duration", side_effect=[20, 10, 10]),
                patch("vmp.pipeline.encode.transcode_video", side_effect=encode),
                patch("vmp.pipeline.apply_item.write_metadata"),
            ):
                report = apply_plans(root, plans, settings, callback=events.append)

            self.assertEqual((report.changed, report.skipped), (1, 2))
            self.assertEqual(len(report.errors), 1)
            self.assertIn("interrupted encoder", report.errors[0])
            self.assertEqual(len(report.warnings), 1)
            self.assertIn("original kept", report.warnings[0])
            self.assertEqual([e.current for e in events if e.phase.value == "video_transcode"], [0, 50, 50, 75, 100])
            self.assertEqual(list(root.rglob("*.mp4")), [root / "ok.mp4"])
            for name in ("large.mov", "broken.mov"):
                self.assertEqual((root / name).read_bytes(), b"original fixture")

    def test_image_plans_fall_back_to_serial_when_workers_is_one(self) -> None:
        """A worker count of one must keep image work serial and still succeed."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image_one = self._make_plan(root, "img1.jpg", MediaKind.IMAGE)
            image_two = self._make_plan(root, "img2.jpg", MediaKind.IMAGE)
            settings = AppSettings()
            settings.skip_backup = False
            settings.images.parallel_workers = 1
            call_order: list[str] = []

            def fake_encode(plan, *args):
                call_order.append(plan.analysis.item.path.name)
                return False

            with (
                patch("vmp.pipeline.shared.ThreadPoolExecutor") as executor_mock,
                patch("vmp.pipeline.apply._preflight_apply_tools"),
                patch("vmp.pipeline.apply_item.encode_media", side_effect=fake_encode),
                patch("vmp.pipeline.apply_item.write_metadata"),
                patch("vmp.pipeline.apply_item.back_up_source") as backup_source,
                patch("vmp.pipeline.apply.write_manifest"),
            ):
                report = apply_plans(root, [image_one, image_two], settings)

        executor_mock.assert_not_called()
        self.assertEqual(call_order, ["img1.jpg", "img2.jpg"])
        self.assertEqual(report.changed, 2)
        self.assertEqual(backup_source.call_count, 2)

    def test_external_edits_during_processing_survive_publication(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plan = self._make_plan(Path(tmp), "photo.jpg", MediaKind.IMAGE)
            source = plan.analysis.item.path
            with patch(
                "vmp.pipeline.apply_item.write_metadata",
                side_effect=lambda *_, **__: source.write_bytes(b"external edit"),
            ):
                outcome = apply_one_plan(plan, ApplyRun("run", AppSettings(skip_backup=True)))
            self.assertFalse(outcome.changed)
            self.assertIn("Source changed", outcome.errors[0])
            self.assertEqual(source.read_bytes(), b"external edit")

    def test_stale_rename_target_is_never_overwritten(self) -> None:
        """A file created after planning must survive a metadata-only rename apply."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "photo.jpg"
            target = root / "20260102_030405.jpg"
            source.write_bytes(b"original source")
            target.write_bytes(b"new unrelated file")
            plan = self._make_plan(root, source.name, MediaKind.IMAGE)
            plan.final_path = target
            settings = AppSettings(skip_backup=True)

            with (
                patch("vmp.pipeline.apply_item.encode_media") as produce,
                patch("vmp.pipeline.apply_item.write_metadata") as write_metadata,
            ):
                outcome = apply_one_plan(plan, ApplyRun("run", settings))

            self.assertFalse(outcome.changed)
            self.assertIn("refusing to overwrite", outcome.errors[0])
            self.assertEqual(source.read_bytes(), b"original source")
            self.assertEqual(target.read_bytes(), b"new unrelated file")
            produce.assert_not_called()
            write_metadata.assert_not_called()

    def test_failed_item_readback_uses_actual_source_not_missing_target(self) -> None:
        """Before/after readback must follow the surviving path after an item failure."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "photo.jpg"
            target = root / "20260102_030405.jpg"
            source.write_bytes(b"original source")
            target.write_bytes(b"new unrelated file")
            plan = self._make_plan(root, source.name, MediaKind.IMAGE)
            plan.final_path = target
            settings = AppSettings(skip_backup=True, read_after_exif=True)
            settings.images.parallel_workers = 1
            read_paths: list[Path] = []

            def capture_readback(items, _exiftool):
                read_paths.extend(item.path for item in items)
                return {}

            with (
                patch("vmp.pipeline.apply._preflight_apply_tools"),
                patch("vmp.pipeline.apply.write_manifest"),
                patch("vmp.pipeline.apply.write_before_after_manifests"),
                patch("vmp.pipeline.apply.read_metadata_batch", side_effect=capture_readback),
            ):
                report = apply_plans(root, [plan], settings)

        self.assertEqual(len(report.errors), 1)
        self.assertEqual(read_paths, [source])
        self.assertEqual(plan.final_path, source)

    def test_cancelled_plan_does_not_start_output_or_file_mutation(self) -> None:
        """Queued image tasks should become harmless skips after cancellation."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = self._make_plan(root, "photo.jpg", MediaKind.IMAGE)
            plan.analysis.item.path.write_bytes(b"source")
            with (
                patch("vmp.pipeline.apply_item.encode_media") as produce,
                patch("vmp.pipeline.apply_item.back_up_source") as backup,
                patch("vmp.pipeline.apply_item.write_metadata") as write_metadata,
            ):
                outcome = apply_one_plan(plan, ApplyRun("run", AppSettings(), cancel_callback=lambda: True))

        self.assertFalse(outcome.changed)
        produce.assert_not_called()
        backup.assert_not_called()
        write_metadata.assert_not_called()

    def test_cancelled_apply_records_published_images_and_unstarted_video(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plans = [self._make_plan(root, name, MediaKind.IMAGE) for name in ("a.jpg", "b.jpg")]
            plans.append(self._make_plan(root, "clip.mov", MediaKind.VIDEO))
            for plan in plans:
                source = plan.analysis.item.path
                plan.final_path = root / f"new-{source.name}"
            settings = AppSettings(skip_backup=True)
            settings.metadata.apply_mode = ApplyMode.RENAME_ONLY
            updates: list[ApplyItemUpdate] = []
            with patch("vmp.pipeline.apply._preflight_apply_tools"), self.assertRaises(PipelineCancelled):
                apply_plans(root, plans, settings, item_callback=updates.append, cancel_callback=lambda: bool(updates))
            manifest = next((root / "_VacationMediaProcessor_Manifest").glob("*.json"))
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertTrue(payload["report"]["cancelled"])
            self.assertEqual(payload["report"]["changed"], sum(u.changed for u in updates))
            self.assertTrue(any(u.changed for u in updates))
            self.assertEqual(len(updates), 2)
            self.assertEqual(payload["plans"][-1]["final_path"], str(root / "clip.mov"))
            self.assertTrue(all(Path(p["final_path"]).exists() for p in payload["plans"]))

    def test_after_exif_readback_failure_is_reported_without_failing_apply(self) -> None:
        """Post-apply EXIF readback is optional and must not invalidate a completed apply."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = self._make_plan(root, "img1.jpg", MediaKind.IMAGE)
            settings = AppSettings()
            settings.skip_backup = True
            settings.read_after_exif = True

            with (
                patch("vmp.pipeline.apply._preflight_apply_tools"),
                patch("vmp.pipeline.apply_item.encode_media", return_value=False),
                patch("vmp.pipeline.apply_item.write_metadata"),
                patch("vmp.pipeline.apply.write_manifest") as write_manifest,
                patch(
                    "vmp.pipeline.apply.read_metadata_batch",
                    side_effect=RuntimeError("exiftool readback failed"),
                ) as read_metadata_batch,
                patch("vmp.pipeline.apply.write_before_after_manifests") as write_before_after_manifests_mock,
            ):
                report = apply_plans(root, [image], settings)

        self.assertEqual(report.changed, 1)
        self.assertEqual(report.skipped, 0)
        self.assertEqual(len(report.errors), 0)
        self.assertTrue(any("Post-apply EXIF readback" in warning for warning in report.warnings))
        read_metadata_batch.assert_called_once()
        write_before_after_manifests_mock.assert_not_called()
        self.assertGreaterEqual(write_manifest.call_count, 2)

    def test_empty_work_tree_is_removed_after_apply(self) -> None:
        """A completed run should remove empty _VacationMediaProcessor_Work directories."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_id = "20240624_120000"
            work_root = root / "_VacationMediaProcessor_Work"
            (work_root / run_id / "Rome" / "Day 1").mkdir(parents=True)

            remove_empty_work_dirs(root, run_id)

            self.assertFalse(work_root.exists())


class JpegMaintenanceTests(unittest.TestCase):
    """JPEG maintenance command regression tests."""

    def setUp(self) -> None:
        validation = patch("vmp.pipeline.jpeg_maintenance.validate_media_output")
        validation.start()
        self.addCleanup(validation.stop)

    def test_maintenance_respects_backup_setting(self) -> None:
        def fix(source: Path, target: Path, settings: AppSettings) -> bool:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"fixed")
            return True

        for skip in (False, True):
            with self.subTest(skip=skip), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source = root / "photo.jpg"
                source.write_bytes(b"original")
                with (
                    patch("vmp.pipeline.jpeg_maintenance.resolve_required_tool"),
                    patch("vmp.pipeline.jpeg_maintenance.maintain_jpeg", side_effect=fix),
                ):
                    report = maintain_jpegs(root, AppSettings(skip_backup=skip))
                self.assertEqual(report.changed, 1)
                self.assertEqual(source.read_bytes(), b"fixed")
                backups = (root / "_VacationMediaProcessor_Backup").rglob(source.name)
                self.assertEqual([path.read_bytes() for path in backups], [] if skip else [b"original"])


class MetadataFilesystemDateTests(unittest.TestCase):
    """Filesystem timestamp write regression tests."""

    def _analysis(self, path: Path) -> AnalysisResult:
        item = MediaItem(path, path.parent, MediaKind.IMAGE)
        return AnalysisResult(
            item=item,
            metadata=RawMetadata(str(path), {}),
            resolved=ResolvedTimestamp(
                local_dt=datetime(2026, 1, 13, 15, 21, 0),
                utc_dt=None,
                offset=None,
                confidence=Confidence.HIGH,
            ),
            status=PlanStatus.OK,
        )

    def test_result_is_dated_with_the_capture_time_or_like_the_original(self) -> None:
        """Explorer shows the capture wall time; without it, the old date must not become today's."""
        captured, before = datetime(2026, 1, 13, 15, 21, 0).timestamp(), datetime(2025, 5, 6, 7, 8, 9).timestamp()
        for enabled, date_only, expected in ((True, False, captured), (False, False, before), (True, True, before)):
            with self.subTest(enabled=enabled, date_only=date_only), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "photo.jpg"
                path.write_bytes(b"data")
                set_file_times(path, before)
                settings = AppSettings(skip_backup=True)
                settings.metadata.set_filesystem_dates = enabled
                analysis = self._analysis(path)
                analysis.resolved.local_date_only = date_only
                with (
                    patch("vmp.pipeline.apply_item.encode_media", return_value=False),
                    patch(
                        "vmp.pipeline.apply_item.write_metadata",
                        side_effect=lambda _, working_copy, *__, **___: working_copy.write_bytes(b"edited"),
                    ),
                    patch("vmp.pipeline.apply_item.validate_media_output"),
                ):
                    outcome = apply_one_plan(MediaPlan(analysis, final_path=path), ApplyRun("run", settings))
                self.assertEqual(outcome.errors, [])
                written = path.stat()
                self.assertEqual(written.st_mtime, expected)
                if os.name == "nt":
                    self.assertEqual(written.st_ctime, expected)


class MetadataCleanupTests(unittest.TestCase):
    """Metadata cleanup regression tests."""

    def test_video_cleanup_does_not_emit_noisy_samsung_trailer_pseudo_tags(self) -> None:
        """Samsung trailer pseudo tags are not writable and should not be sent blindly."""
        root = Path.cwd()
        item = MediaItem(root / "clip.mov", root, MediaKind.VIDEO)
        analysis = AnalysisResult(
            item=item,
            metadata=RawMetadata(str(item.path), {"QuickTime:CreateDate": "2026:05:03 18:47:51"}),
            resolved=ResolvedTimestamp(
                local_dt=datetime(2026, 5, 3, 19, 46, 21),
                utc_dt=datetime(2026, 5, 3, 18, 47, 51),
                offset=timedelta(hours=2),
                confidence=Confidence.HIGH,
            ),
            status=PlanStatus.OK,
        )

        _set_tags, delete_tags = metadata_write_tags(analysis, AppSettings().metadata)

        self.assertEqual(delete_tags, ["Trailer:All"])

    def test_video_without_known_zone_does_not_claim_utc(self) -> None:
        """FFmpeg copies the header date of a transcoded clip into a tag that says UTC."""
        root = Path.cwd()
        item = MediaItem(root / "clip.mp4", root, MediaKind.VIDEO)
        resolved = ResolvedTimestamp(datetime(2017, 4, 17, 19, 27, 57), None, None, Confidence.MEDIUM)
        analysis = AnalysisResult(item, RawMetadata(str(item.path), {}), resolved, PlanStatus.WARN)

        set_tags, delete_tags = metadata_write_tags(analysis, AppSettings().metadata)

        self.assertIn("Keys:CreationTime", delete_tags)
        self.assertFalse([tag for tag in set_tags if tag.startswith("Keys:Creation")])

    def _picture_edits(self, tags: dict[str, str], offset: timedelta | None) -> tuple[dict[str, str], list[str]]:
        """Return the tags set and deleted for a picture with these extra tags."""
        item = MediaItem(Path("photo.jpg"), Path(), MediaKind.IMAGE)
        resolved = ResolvedTimestamp(datetime(2025, 10, 11, 12, 6, 36), None, offset, Confidence.HIGH)
        analysis = AnalysisResult(item, RawMetadata("photo.jpg", tags), resolved, PlanStatus.OK)
        return metadata_write_tags(analysis, AppSettings().metadata)

    def test_existing_comment_is_kept_in_front_of_the_note(self) -> None:
        for comment, kept in (
            ("Screenshot", "Screenshot"),
            ("mode: 1;\n-delete_original!\0", "mode: 1; -delete_original!"),
        ):
            set_tags, _delete_tags = self._picture_edits({"ExifIFD:UserComment": comment}, timedelta(hours=2))
            self.assertRegex(set_tags["EXIF:UserComment"], f"^{kept}; VacationMediaProcessor normalized")

    def test_position_without_a_fix_is_removed(self) -> None:
        """Huawei stores an empty position, vivo 0/0, which maps show off the coast of Africa."""
        for latitude, longitude, is_removed in (
            ("", "", True),
            ("0 deg 0' 0.00\"", "0 deg 0' 0.00\"", True),
            ("48 deg 8' 14.00\" N", "11 deg 34' 31.00\" E", False),
        ):
            tags = {"GPS:GPSLatitude": latitude, "GPS:GPSLongitude": longitude}
            _set_tags, delete_tags = self._picture_edits(tags, timedelta(hours=2))
            self.assertEqual("GPS:All" in delete_tags, is_removed, latitude)

    def test_placeholder_for_a_missing_position_never_stays(self) -> None:
        """No matter where it is: other programs may read it before the real position."""
        zero = "0 deg 0' 0.00\" N, 0 deg 0' 0.00\" E"
        placeholders = (
            {"GPS:GPSLatitude": "", "GPS:GPSLongitude": ""},
            {"XMP-exif:GPSLatitude": "0 deg 0' 0.00\" N", "XMP-exif:GPSLongitude": "0 deg 0' 0.00\" E"},
            {"Keys:GPSCoordinates": zero},
            {"UserData:GPSCoordinates": zero, "Composite:GPSPosition": zero},
            {"ItemList:GPSCoordinates": ", "},
            {"UserData:LocationInformation": "(none) Role=shooting Lat=0.00000 Lon=0.00000 Alt=0.00 Body=earth Notes="},
        )
        real_positions = (
            {},
            {"XMP:GPSLatitude": "43 deg 46' 23.16\" N", "XMP:GPSLongitude": "11 deg 15' 21.60\" E"},
            {"QuickTime:GPSCoordinates": "43 deg 46' 23.16\" N, 11 deg 15' 21.60\" E, 50 m Above Sea Level"},
        )
        for placeholder, real in itertools.product(placeholders, real_positions):
            is_picture = any(tag.endswith("GPSLatitude") for tag in placeholder)
            path = Path("20261227_112808.jpg" if is_picture else "20261227_112808.mp4").resolve()
            item = MediaItem(path, path.parent, MediaKind.IMAGE if is_picture else MediaKind.VIDEO)
            with self.subTest(placeholder=placeholder, real=real):
                tags = placeholder | real
                result = analyze_item(item, RawMetadata(str(path), tags), MetadataSettings())
                set_tags, delete_tags = metadata_write_tags(result, MetadataSettings())
                stored = {tag: value for tag, value in tags.items() if tag not in delete_tags} | set_tags
                self.assertEqual(placeholder_tags(stored), [])
                self.assertEqual(stored | real, stored, "What was real stays as it was")
                position = gps_coordinates({tag: value for tag, value in stored.items() if tag not in real})
                self.assertEqual(position is not None, bool(real))
                if position is not None:
                    self.assertLess(distance_km(position, Position(43.7731, 11.256)), 0.001)

    def test_two_real_positions_stay_as_they_are(self) -> None:
        real = {"Keys:GPSCoordinates": "43.7731 11.256 50", "UserData:GPSCoordinates": "-33.4489 -70.6693 570"}
        set_tags, delete_tags = position_edits(
            MediaKind.VIDEO, real | {"ItemList:GPSCoordinates": "0 0"}, gps_coordinates(real)
        )
        self.assertEqual(set_tags, {})
        self.assertTrue(real.keys().isdisjoint(delete_tags))

    def test_placeholder_in_xmp_costs_no_other_gps_data(self) -> None:
        tags = {"XMP-exif:GPSLatitude": "0", "XMP-exif:GPSLongitude": "0", "GPS:GPSImgDirection": "155"}
        _set_tags, delete_tags = self._picture_edits(tags, timedelta(hours=2))
        self.assertIn("XMP-exif:GPSLatitude", delete_tags)
        self.assertNotIn("GPS:All", delete_tags)

    def test_position_is_only_written_against_a_placeholder(self) -> None:
        path = Path("20261227_112808.mp4").resolve()
        item = MediaItem(path, path.parent, MediaKind.VIDEO)
        real, empty = {"Keys:GPSCoordinates": "43.7731 11.256"}, {"UserData:GPSCoordinates": "0 0"}
        settings = MetadataSettings(cleanup_enabled=False)
        for tags, is_written in ((real, False), (empty, False), (empty | real, True)):
            result = analyze_item(item, RawMetadata(str(path), tags), settings)
            set_tags, delete_tags = metadata_write_tags(result, settings)
            self.assertEqual("UserData:GPSCoordinates" in set_tags, is_written, tags)
            self.assertNotIn("Keys:GPSCoordinates", set_tags)
            self.assertFalse(any("GPS" in tag for tag in delete_tags), tags)

    def test_what_is_no_placeholder_is_never_deleted(self) -> None:
        half = {"GPS:GPSLatitude": "47 deg 54' 0.00\"", "GPS:GPSAltitude": "250 m"}
        self.assertEqual(self._picture_edits(half, timedelta(hours=2))[1], [])
        other = {
            "UserData:LocationInformation": "(none) Role=shooting Lat=-33.44890 Lon=-70.66930 Alt=570.00 Body=earth"
        }
        empty, real = {"ItemList:GPSCoordinates": "0 0"}, {"Keys:GPSCoordinates": "43.7731 11.256"}
        self.assertEqual(position_edits(MediaKind.VIDEO, empty | real | other, None)[1], ["ItemList:GPSCoordinates"])

    def test_encoding_does_not_leave_a_copy_of_the_placeholder(self) -> None:
        for tag in ("UserData:GPSCoordinates", "ItemList:GPSCoordinates"):
            _set_tags, delete_tags = position_edits(MediaKind.VIDEO, {tag: "0 0"}, None)
            self.assertEqual(delete_tags, [tag, "UserData:LocationInformation"])

    def test_iptc_time_never_gets_the_zone_of_this_computer(self) -> None:
        for date_tag, time_tag in (
            ("IPTC:DateCreated", "IPTC:TimeCreated"),
            ("IPTC:DigitalCreationDate", "IPTC:DigitalCreationTime"),
        ):
            with self.subTest(time_tag=time_tag):
                tags = {date_tag: "2025:10:11", time_tag: "12:06:36"}
                set_tags, _delete_tags = self._picture_edits(tags, timedelta(hours=2))
                self.assertEqual(set_tags[time_tag], "12:06:36+02:00")

                set_tags, delete_tags = self._picture_edits(tags, None)
                self.assertNotIn(time_tag, set_tags)
                self.assertIn(time_tag, delete_tags)


class ImageConversionOrientationTests(unittest.TestCase):
    """Regression tests for the double-rotation fix during image conversion."""

    def _nconvert_command(self, name: str, settings: AppSettings, orientation: int = 1) -> list[str]:
        """Return the single NConvert command used to convert a small sample picture."""
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / name
            exif = Image.Exif()
            exif[ExifTags.Base.Orientation] = orientation
            Image.new("RGB", (8, 8)).save(source, format="JPEG", exif=exif)
            with patch("vmp.tools.image.run_process") as run_process:
                convert_image(source, Path(tmp) / "out.jpg", settings)
        run_process.assert_called_once()
        return run_process.call_args.args[0]

    def test_exif_orientation_is_baked_only_for_jpeg_sources(self) -> None:
        """HEIC is already rotated while decoding; rotating it again would tip it over."""
        self.assertIn("-rotate", self._nconvert_command("photo.jpg", AppSettings(), orientation=6))
        self.assertNotIn("-rotate", self._nconvert_command("photo.jpg", AppSettings(), orientation=1))
        self.assertNotIn("-rotate", self._nconvert_command("photo.heic", AppSettings(), orientation=6))

    def test_heic_conversion_uses_dedicated_heic_quality(self) -> None:
        """HEIC/HEIF conversions must use the dedicated HEIC/JPEG quality setting."""
        settings = AppSettings()
        settings.images.jpeg_quality = 74
        settings.images.heic_heif_jpeg_quality = 92
        for name, quality in (("photo.heic", "92"), ("photo.jpg", "74")):
            command = self._nconvert_command(name, settings)
            self.assertEqual(command[command.index("-q") + 1], quality)

    def test_metadata_copy_drops_orientation_only_for_images(self) -> None:
        """The pixels are already upright, so a copied Orientation tag would rotate them twice."""
        for name, kind in (("a.jpg", MediaKind.IMAGE), ("a.mov", MediaKind.VIDEO)):
            item = MediaItem(Path(name), Path(), kind)
            result = analyze_item(item, RawMetadata(name, {"IFD0:Orientation": "Rotate 90 CW"}), MetadataSettings())
            with (
                self.subTest(name=name),
                patch("vmp.tools.tag_writing.run_exiftool", return_value=_WRITTEN) as run_exiftool,
            ):
                write_metadata(result, Path("out"), AppSettings(), copy_from=item.path)
            args = [arg for command in run_exiftool.call_args.args for arg in command]
            for expected in ("-IFD0:Orientation=", "-IFD1:All=", "-ICC_Profile", "-EXIF"):
                self.assertEqual(expected in args, kind == MediaKind.IMAGE)

    def test_encoded_video_keeps_a_camera_that_exiftool_cannot_copy(self) -> None:
        for tags, expected in (
            ({"GoPro:Model": "HERO8 Black"}, ["-Keys:Model=HERO8 Black"]),
            ({"Samsung:SamsungModel": "SM-S918B"}, ["-Keys:Make=samsung", "-Keys:Model=SM-S918B"]),
            (
                {"Samsung:SamsungModel": "SM-S911B", "UserData:Author": "Galaxy S23"},
                ["-Keys:Make=samsung", "-Keys:Model=Galaxy S23"],
            ),
            ({"Keys:Make": "Apple", "Keys:Model": "iPhone 15 Pro Max"}, []),
        ):
            item = MediaItem(Path("a.mp4"), Path(), MediaKind.VIDEO)
            result = analyze_item(item, RawMetadata("a.mp4", tags), MetadataSettings())
            with (
                self.subTest(tags=tags),
                patch("vmp.tools.tag_writing.run_exiftool", return_value=_WRITTEN) as run_exiftool,
            ):
                write_metadata(result, Path("out"), AppSettings(), copy_from=item.path)
                camera = [arg for arg in run_exiftool.call_args.args[0] if arg.startswith("-Keys:M")]
                self.assertEqual(camera, expected)


class VideoTranscodeCommandTests(unittest.TestCase):
    """FFmpeg arguments for the stream layouts that phones and drones really produce."""

    VIDEO: ClassVar[dict] = {"index": 0, "codec_type": "video", "codec_name": "hevc", "pix_fmt": "yuv420p"}
    AUDIO: ClassVar[dict] = {"index": 1, "codec_type": "audio", "codec_name": "aac"}

    def _command(self, streams: list[dict], settings: AppSettings | None = None, **options) -> list[str]:
        with (
            patch("vmp.tools.video.probe_video", return_value={"streams": streams}),
            patch("vmp.tools.video.run_process") as run_process,
        ):
            transcode_video(Path("src.mov"), Path("dst.mp4"), 25, settings or AppSettings(), **options)
        return run_process.call_args.args[0]

    def test_scale_and_30_fps_share_one_filter_graph(self) -> None:
        args = self._command([self.VIDEO], max_dimensions=(1920, 1080), max_fps=30)
        filter_graph = args[args.index("-vf") + 1]
        self.assertIn("if(gte(iw,ih),1920,1080)", filter_graph)
        self.assertIn("if(gte(iw,ih),1080,1920)", filter_graph)
        self.assertIn("force_divisible_by=2,fps=30,format=yuv420p", filter_graph)

    def test_hdr_stays_10_bit_and_alpha_is_dropped(self) -> None:
        for source_format, expected in (
            ("yuv420p10le", "yuv420p10le"),
            ("yuva420p", "yuv420p"),
            ("yuvj420p", "yuv420p"),
        ):
            args = self._command([{**self.VIDEO, "pix_fmt": source_format}])
            self.assertEqual(args[args.index("-vf") + 1], f"format={expected}")

    def test_cover_art_and_undecodable_spatial_audio_are_left_out(self) -> None:
        """DJI embeds a cover picture, recent iPhones an extra audio track FFmpeg cannot decode."""
        cover = {"index": 3, "codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}}
        spatial_audio = {"index": 2, "codec_type": "audio"}
        args = self._command([self.VIDEO, self.AUDIO, spatial_audio, cover])
        self.assertEqual([args[i + 1] for i, arg in enumerate(args) if arg == "-map"], ["0:0", "0:1"])

    def test_gopro_telemetry_is_copied_but_no_other_data(self) -> None:
        """The GPS track exists nowhere else; FFmpeg cannot write the other data tracks to MP4."""
        timecode, telemetry, recovery = (
            {"index": index, "codec_type": "data", "codec_tag_string": tag}
            for index, tag in enumerate(("tmcd", "gpmd", "fdsc"), start=2)
        )
        args = self._command([self.VIDEO, self.AUDIO, timecode, telemetry, recovery])
        self.assertEqual([args[i + 1] for i, arg in enumerate(args) if arg == "-map"], ["0:0", "0:1", "0:3"])
        self.assertEqual(args[args.index("-c:d") + 1], "copy")
        self.assertIn("-copy_unknown", args)

    def test_audio_copy_reencodes_only_tracks_mp4_cannot_hold(self) -> None:
        settings = AppSettings()
        settings.videos.audio_codec = "copy"
        pcm = {**self.AUDIO, "codec_name": "pcm_s16le"}
        for tracks, expected in (
            ([pcm], ["-c:a", "aac", "-b:a", "160k"]),
            ([self.AUDIO], ["-c:a", "copy"]),
            ([self.AUDIO, pcm], ["-c:a:0", "copy", "-c:a:1", "aac", "-b:a:1", "160k"]),
        ):
            command = " ".join(self._command([self.VIDEO, *tracks], settings))
            self.assertIn(" ".join(expected), command)


class ColumnWidthTests(unittest.TestCase):
    """Automatic columns share the width; some give way sooner than others."""

    WANTED: ClassVar[dict[Column, int]] = {Column.STATUS: 120, Column.FILE: 180, Column.ACTION: 200}

    def test_columns_share_the_available_width(self) -> None:
        minimum = {column: COLUMNS[column].minimum for column in self.WANTED}
        for available, expected in (
            (600, {**self.WANTED, Column.ACTION: 300}),
            (500, self.WANTED),
            (460, {**self.WANTED, Column.ACTION: 160}),
            # Action is at its minimum, so the file name has to give way as well.
            (400, {**self.WANTED, Column.ACTION: minimum[Column.ACTION], Column.FILE: 280 - minimum[Column.ACTION]}),
            (50, minimum),
        ):
            with self.subTest(available=available):
                self.assertEqual(fit_widths(self.WANTED, available), expected)

    def test_other_columns_fill_the_table_when_action_is_missing(self) -> None:
        self.assertEqual(fit_widths({Column.STATUS: 120, Column.FILE: 180}, 500)[Column.FILE], 380)
        self.assertEqual(fit_widths({}, 500), {})


class PngConversionToggleTests(unittest.TestCase):
    """PNG conversion must keep extension and conversion action consistent."""

    def _png_result(self) -> AnalysisResult:
        root = Path.cwd()
        item = MediaItem(root / "graphic.png", root, MediaKind.IMAGE)
        settings = AppSettings()
        result = analyze_item(
            item,
            RawMetadata(str(item.path), {"EXIF:DateTimeOriginal": "2024:01:01 12:00:00"}),
            settings.metadata,
        )
        result.status = PlanStatus.OK
        return result

    def test_png_kept_as_png_and_not_converted_when_toggle_off(self) -> None:
        """With the PNG toggle off, a PNG must not be renamed to .jpg without conversion."""
        settings = AppSettings()
        settings.images.png_to_jpg = False
        plan = build_plans([self._png_result()], settings)[0]
        self.assertIsNotNone(plan.final_path)
        self.assertEqual(plan.final_path.suffix, ".png")
        self.assertNotIn(ActionKind.IMAGE_CONVERT, {action.kind for action in plan.actions})

    def test_png_converted_to_jpg_when_toggle_on(self) -> None:
        """With the PNG toggle on, a PNG becomes .jpg and gets a conversion action."""
        settings = AppSettings()
        settings.images.png_to_jpg = True
        plan = build_plans([self._png_result()], settings)[0]
        self.assertIsNotNone(plan.final_path)
        self.assertEqual(plan.final_path.suffix, ".jpg")
        self.assertIn(ActionKind.IMAGE_CONVERT, {action.kind for action in plan.actions})


class TimestampInferencePriorityTests(unittest.TestCase):
    """Real capture-time tags must win over the cross-value offset heuristic."""

    def test_real_datetime_original_wins_over_later_modify_date(self) -> None:
        """DateTimeOriginal must not be overridden by a ModifyDate an hour later."""
        root = Path.cwd()
        item = MediaItem(root / "IMG_0001.jpg", root, MediaKind.IMAGE)
        raw = RawMetadata(
            source_file=str(item.path),
            tags={
                "EXIF:DateTimeOriginal": "2024:07:01 12:00:00",
                "EXIF:CreateDate": "2024:07:01 12:00:00",
                "IFD0:ModifyDate": "2024:07:01 13:00:00",
            },
        )
        resolved = resolve_timestamp(item, raw, tolerance_seconds=180)
        self.assertEqual(resolved.local_dt, datetime(2024, 7, 1, 12, 0, 0))
        self.assertIsNone(resolved.offset)

    def test_conflicting_local_values_warn_even_when_offset_inferable(self) -> None:
        """A capture/modify conflict must surface as a WARN, not be silently swallowed."""
        root = Path.cwd()
        item = MediaItem(root / "IMG_0002.jpg", root, MediaKind.IMAGE)
        raw = RawMetadata(
            source_file=str(item.path),
            tags={
                "EXIF:DateTimeOriginal": "2024:07:01 12:00:00",
                "IFD0:ModifyDate": "2024:07:01 13:00:00",
            },
        )
        result = analyze_item(item, raw, AppSettings().metadata)
        self.assertEqual(result.status, PlanStatus.WARN)
        self.assertTrue(any("Conflicting local metadata" in w for w in result.warnings))


class OffsetBoundTests(unittest.TestCase):
    """Derived timezone offsets must stay within ±14:00."""

    def test_derive_offset_rejects_implausibly_large_offset(self) -> None:
        local_dt = datetime(2024, 7, 1, 23, 0, 0)
        utc_dt = datetime(2024, 7, 1, 4, 0, 0)  # 19h apart, a multiple of 15 min
        self.assertIsNone(maybe_derive_offset(local_dt, utc_dt, tolerance_seconds=180))

    def test_derive_offset_accepts_normal_offset(self) -> None:
        local_dt = datetime(2024, 7, 1, 13, 0, 0)
        utc_dt = datetime(2024, 7, 1, 12, 0, 0)  # +01:00
        self.assertEqual(maybe_derive_offset(local_dt, utc_dt, tolerance_seconds=180), timedelta(hours=1))


class MetadataBatchRobustnessTests(unittest.TestCase):
    """A failed ExifTool batch must degrade to SKIP, not crash the scan."""

    def _run(self, returncode: int, stdout: str) -> dict:
        from vmp.metadata import read_metadata_batch

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        items = [MediaItem(root / f"img{i}.jpg", root, MediaKind.IMAGE) for i in range(3)]
        fake = ProcessResult(args=[], returncode=returncode, stdout=stdout, stderr="boom")
        with patch("vmp.metadata.run_exiftool", return_value=fake):
            return read_metadata_batch(items, "exiftool")

    def test_empty_output_returns_no_records_instead_of_raising(self) -> None:
        self.assertEqual(self._run(1, ""), {})

    def test_unparseable_output_returns_no_records(self) -> None:
        self.assertEqual(self._run(1, "not json at all"), {})

    def test_partial_output_keeps_good_records(self) -> None:
        root = Path.cwd()
        good = str(root / "img1.jpg")
        payload = json.dumps([{"SourceFile": good, "EXIF:DateTimeOriginal": "2024:01:01 12:00:00"}])
        records = self._run(1, payload)
        self.assertIn(Path(good).resolve(), records)


class HeicOrientationGuardTests(unittest.TestCase):
    """The HEIC output orientation guard must catch only clear transpose mismatches."""

    def test_flags_transposed_output(self) -> None:
        from vmp.tools.image import _output_needs_orientation_fix

        # Correct display is portrait 3024x4032; nconvert left it landscape 4032x3024.
        self.assertTrue(_output_needs_orientation_fix((3024, 4032), (4032, 3024)))

    def test_does_not_flag_correct_output(self) -> None:
        from vmp.tools.image import _output_needs_orientation_fix

        self.assertFalse(_output_needs_orientation_fix((3024, 4032), (3024, 4032)))

    def test_does_not_flag_square_or_missing(self) -> None:
        from vmp.tools.image import _output_needs_orientation_fix

        self.assertFalse(_output_needs_orientation_fix((1000, 1000), (1000, 1000)))
        self.assertFalse(_output_needs_orientation_fix(None, (4032, 3024)))
        self.assertFalse(_output_needs_orientation_fix((3024, 4032), None))


class ReentrancyGuardTests(WindowTestCase):
    def test_scan_is_blocked_while_work_is_running(self) -> None:
        window = self._window()
        with (
            patch.object(MainWindow, "_has_running_work", return_value=True),
            patch("vmp.gui.main.worker_lifecycle.QThread") as thread_cls,
            patch.object(QMessageBox, "information") as info,
        ):
            window.scan()
        thread_cls.assert_not_called()
        info.assert_called_once()

    def test_abort_waits_for_safe_unwind_without_terminating_qthread(self) -> None:
        """Closing during Apply must never hard-kill a thread inside file I/O."""
        window = self._window()
        thread = MagicMock()
        thread.isRunning.side_effect = [True, False]
        thread.wait.return_value = False
        window.worker_thread = thread
        window.worker = MagicMock()

        with patch("vmp.gui.main.worker_lifecycle.kill_active_processes", return_value=2):
            window._abort_running_work()

        window.worker.cancel.assert_called_once()
        thread.quit.assert_called_once()
        thread.wait.assert_called_once_with(1000)
        thread.terminate.assert_not_called()


class FolderDropTests(WindowTestCase):
    def setUp(self) -> None:
        super().setUp()
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folders = [root / name for name in ("one", "two", "three")]
        for folder in self.folders:
            folder.mkdir()
            (folder / f"{folder.name}.jpg").write_bytes(b"image")
        self.window = self._window()
        self.start_worker = self.enterContext(patch.object(self.window, "_start_worker"))

    def _finish_scan(self) -> None:
        """Do what the worker thread would do, without reading any metadata."""
        worker = self.start_worker.call_args.args[0]
        items = worker._find_files()
        self.window.on_files_found(items)
        self.assertEqual(self.window.table.model().rowCount(), len(self.window.plans))
        plans = [
            MediaPlan(
                AnalysisResult(
                    item, RawMetadata("", {}), ResolvedTimestamp(None, None, None, Confidence.LOW), PlanStatus.OK
                )
            )
            for item in items
        ]
        for plan in plans:
            self.window.on_item_scanned(plan)
        final_plans = [replace(plan, final_path=Path("final.jpg")) for plan in plans]
        self.window.on_scan_finished(final_plans)
        self.assertEqual(self.window.table.text(len(self.window.plans) - 1, Column.TARGET), "final.jpg")

    def _shown_files(self) -> list[str]:
        table = self.window.table
        rows = range(table.model().rowCount())
        self.assertEqual({table.text(row, Column.STATUS) for row in rows}, {"Bereit"})
        return [table.text(row, Column.FILE) for row in rows]

    def test_dropped_folders_are_scanned_together_and_can_be_scanned_again(self) -> None:
        self.window._open_dropped_folders([*self.folders, self.folders[0] / "one.jpg"])
        self._finish_scan()
        self.assertEqual(self._shown_files(), ["one.jpg", "two.jpg", "three.jpg"])
        self.window.scan()
        self._finish_scan()
        self.assertEqual(self._shown_files(), ["one.jpg", "two.jpg", "three.jpg"])
        self.assertEqual(self.start_worker.call_count, 2)

    def test_added_folder_keeps_the_known_files(self) -> None:
        self.window._open_dropped_folders(self.folders[:1])
        self._finish_scan()
        self.window.settings_model.folder_drop_behavior = "add"
        # The parent contains the open folder too, whose file must not appear twice.
        self.window._open_dropped_folders([self.folders[0].parent])
        self._finish_scan()
        self.assertEqual(self._shown_files(), ["one.jpg", str(Path("three/three.jpg")), str(Path("two/two.jpg"))])

    def test_question_decides_for_the_whole_drop(self) -> None:
        buttons = QMessageBox.StandardButton
        for answer, roots in (
            (buttons.Cancel, self.folders[:1]),
            (buttons.No, self.folders),
            (buttons.Yes, self.folders[1:]),
        ):
            self.window.roots = self.folders[:1]
            with self.subTest(answer=answer), patch.object(QMessageBox, "question", return_value=answer) as question:
                self.window._open_dropped_folders(self.folders[1:])
                question.assert_called_once()
                self.assertEqual(self.window.roots, roots)

    def test_folders_dropped_during_a_scan_wait_for_it(self) -> None:
        self.window._open_dropped_folders(self.folders[:1])
        self.window.settings_model.folder_drop_behavior = "add"
        with (
            patch.object(self.window, "_is_scanning", return_value=True),
            patch.object(self.window, "_has_running_work", return_value=True),
        ):
            self.window._open_dropped_folders(self.folders[1:])
        self.start_worker.assert_called_once()

        self._finish_scan()
        # The buttons stay disabled until the waiting folders are scanned as well.
        self.assertFalse(self.window.scan_button.isEnabled())
        self.window._load_waiting_folders()
        self._finish_scan()

        self.assertTrue(self.window.scan_button.isEnabled())
        self.assertEqual(self._shown_files(), ["one.jpg", "two.jpg", "three.jpg"])

    def test_folders_open_at_once_when_the_scan_ends_before_the_question_is_answered(self) -> None:
        """Otherwise they would replace the files much later, after the next work of any kind."""
        self.window._open_dropped_folders(self.folders[:1])
        self._finish_scan()
        answer = patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes)
        with patch.object(self.window, "_is_scanning", return_value=True), answer:
            self.window._open_dropped_folders(self.folders[1:])
        self.assertEqual(self.window.roots, self.folders[1:])


class LoggingTests(unittest.TestCase):
    """PID-specific log files and stale-log pruning."""

    def test_log_filename_is_pid_specific(self) -> None:
        import os

        from vmp.core.logging_config import _log_filename

        self.assertEqual(_log_filename(), f"vmp.{os.getpid()}.log")

    def test_only_the_newest_window_receives_log_messages(self) -> None:
        """Switching language or design replaces the window; the old one no longer exists."""
        from vmp.core.logging_config import LOG_NAME, setup_gui_logging

        old_window, new_window = MagicMock(), MagicMock()
        setup_gui_logging(old_window)
        self.addCleanup(logging.getLogger(LOG_NAME).removeHandler, setup_gui_logging(new_window))
        logging.getLogger(LOG_NAME).warning("message")
        old_window.assert_not_called()
        new_window.assert_called_once()

    def test_run_ids_include_microseconds_for_same_second_runs(self) -> None:
        """Fast or concurrent runs must not share work, backup, or manifest paths."""
        from vmp.pipeline import make_run_id

        with patch("vmp.pipeline.shared.datetime") as mocked_datetime:
            mocked_datetime.now.side_effect = [
                datetime(2026, 7, 16, 12, 0, 0, 1),
                datetime(2026, 7, 16, 12, 0, 0, 2),
            ]
            first = make_run_id()
            second = make_run_id()

        self.assertEqual(first, "20260716_120000_000001")
        self.assertEqual(second, "20260716_120000_000002")
        self.assertLess(first, second)

    def test_prune_removes_only_stale_foreign_logs(self) -> None:
        import os
        import time

        from vmp.core.logging_config import _prune_stale_logs

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            mine = directory / f"vmp.{os.getpid()}.log"
            mine.write_text("mine", encoding="utf-8")
            old = directory / "vmp.999999.log"
            old_rot = directory / "vmp.999999.log.1"
            fresh = directory / "vmp.888888.log"
            for path in (old, old_rot, fresh):
                path.write_text("x", encoding="utf-8")
            stale = time.time() - 10 * 86400
            os.utime(old, (stale, stale))
            os.utime(old_rot, (stale, stale))

            _prune_stale_logs(directory)

            self.assertTrue(mine.exists())
            self.assertTrue(fresh.exists())
            self.assertFalse(old.exists())
            self.assertFalse(old_rot.exists())

    def test_resilient_handler_survives_locked_rotation(self) -> None:
        import logging
        from unittest.mock import patch

        from vmp.core.logging_config import _ResilientRotatingFileHandler

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "app.log"
            handler = _ResilientRotatingFileHandler(str(path), maxBytes=50, backupCount=3, encoding="utf-8")
            logger = logging.getLogger("vmp_test_resilient")
            logger.handlers = [handler]
            logger.setLevel(logging.INFO)
            with patch("os.rename", side_effect=PermissionError(32, "in use")):
                for index in range(20):
                    logger.info("padding padding padding line %d", index)
            handler.close()
            self.assertGreater(path.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
