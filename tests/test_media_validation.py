"""Media completeness checks before replacing original files."""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from vmp.core.models import AppSettings, MediaItem, MediaKind, RawMetadata
from vmp.core.processes import ExternalToolError
from vmp.metadata import analyze_item
from vmp.pipeline import maintain_jpegs
from vmp.pipeline.apply_item import ApplyRun, apply_one_plan
from vmp.planner import build_plans
from vmp.tools.validation import validate_media_output


class ImageValidationTests(unittest.TestCase):
    def test_invalid_outputs_leave_the_original_in_place(self) -> None:
        for invalid in ("empty", "truncated", "wrong_size"):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source, candidate = root / "IMG_1234.jpg", root / "candidate.jpg"
                Image.effect_noise((64, 32), 50).convert("RGB").save(source)
                original = source.read_bytes()
                if invalid == "wrong_size":
                    Image.new("RGB", (8, 8), "red").save(candidate)
                else:
                    candidate.write_bytes(b"" if invalid == "empty" else original[:-20])
                settings = AppSettings(skip_backup=True)
                item = MediaItem(source, root, MediaKind.IMAGE)
                result = analyze_item(
                    item,
                    RawMetadata(str(source), {"ExifIFD:DateTimeOriginal": "2024:07:12 14:15:16"}),
                    settings.metadata,
                )
                plan = build_plans([result], settings)[0]

                def convert(src, dst, run_settings, candidate=candidate):
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_bytes(candidate.read_bytes())

                with (
                    patch("vmp.pipeline.encode.convert_image", side_effect=convert),
                    patch("vmp.pipeline.apply_item.write_metadata"),
                ):
                    outcome = apply_one_plan(plan, ApplyRun("test", settings))
                self.assertFalse(outcome.changed)
                self.assertTrue(outcome.errors)
                self.assertEqual(source.read_bytes(), original)
                self.assertFalse(plan.final_path.exists())

    def test_baked_orientation_is_compared_in_display_coordinates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source, target = Path(tmp) / "source.jpg", Path(tmp) / "target.jpg"
            exif = Image.Exif()
            exif[274] = 6
            Image.new("RGB", (64, 32), "red").save(source, exif=exif)
            Image.new("RGB", (32, 64), "red").save(target)
            validate_media_output(source, target, AppSettings(), MediaKind.IMAGE)

    def test_jpg_fix_rejects_a_corrupt_output_without_replacing_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "photo.jpg"
            Image.new("RGB", (32, 32), "red").save(source)
            original = source.read_bytes()

            def broken_fix(src, dst, settings):
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(b"broken JPEG")

            with (
                patch("vmp.pipeline.jpeg_maintenance.resolve_required_tool"),
                patch("vmp.pipeline.jpeg_maintenance.maintain_jpeg", side_effect=broken_fix),
            ):
                report = maintain_jpegs(root, AppSettings(skip_backup=True))
            self.assertEqual(report.changed, 0)
            self.assertEqual(len(report.errors), 1)
            self.assertEqual(source.read_bytes(), original)


class VideoValidationTests(unittest.TestCase):
    def _probe(self):
        return {
            "format": {"duration": "2.000"},
            "streams": [
                {"codec_type": "video", "duration": "2.000", "avg_frame_rate": "25/1"},
                {"codec_type": "audio", "codec_name": "aac", "duration": "2.000"},
            ],
        }

    def _validate(self, before, after, decode_error=None):
        with tempfile.TemporaryDirectory() as tmp:
            source, target = Path(tmp) / "source.mov", Path(tmp) / "target.mp4"
            source.write_bytes(b"original")
            target.write_bytes(b"encoded")
            with (
                patch("vmp.tools.validation.probe_video", side_effect=[before, after]),
                patch("vmp.tools.validation.run_process", side_effect=decode_error) as decode,
            ):
                validate_media_output(source, target, AppSettings(), MediaKind.VIDEO)
            return decode.call_args.args[0]

    def test_shortened_video_is_rejected(self) -> None:
        before, after = self._probe(), self._probe()
        after["streams"][0]["duration"] = "0.2"
        with self.assertRaisesRegex(ValueError, "video duration changed"):
            self._validate(before, after)

    def test_gopro_telemetry_may_outlast_the_picture(self) -> None:
        before, after = self._probe(), self._probe()
        before["format"]["duration"] = "3.000"
        before["streams"].append({"codec_type": "data", "duration": "3.000"})
        self._validate(before, after)

    def test_total_counts_where_the_tracks_have_no_own_length(self) -> None:
        before, after = self._probe(), self._probe()
        for stream in before["streams"]:
            del stream["duration"]
        self._validate(before, after)
        after["format"]["duration"] = "0.2"
        with self.assertRaisesRegex(ValueError, "video duration changed"):
            self._validate(before, after)

    def test_missing_audio_track_is_rejected(self) -> None:
        before, after = self._probe(), self._probe()
        after["streams"].pop()
        with self.assertRaisesRegex(ValueError, "streams changed"):
            self._validate(before, after)

    def test_shortened_audio_is_rejected_even_when_total_matches(self) -> None:
        before, after = self._probe(), self._probe()
        after["streams"][1]["duration"] = "0.2"
        with self.assertRaisesRegex(ValueError, "audio duration changed"):
            self._validate(before, after)

    def test_unknown_or_invalid_duration_fails_closed(self) -> None:
        for duration in (None, "N/A", "nan", "inf", "0"):
            with self.subTest(duration=duration):
                before, after = self._probe(), self._probe()
                after["streams"][0]["duration"] = duration
                with self.assertRaisesRegex(ValueError, "Cannot verify"):
                    self._validate(before, after)

    def test_complete_output_still_requires_a_strict_decode(self) -> None:
        args = self._validate(self._probe(), self._probe())
        self.assertIn("-xerror", args)
        self.assertEqual(args[args.index("-err_detect") + 1], "explode")
        self.assertEqual(args[-3:], ["-f", "null", "-"])
        with self.assertRaises(ExternalToolError):
            self._validate(self._probe(), self._probe(), ExternalToolError("Invalid packet"))

    def test_frame_rounding_and_audio_padding_are_allowed(self) -> None:
        before = self._probe()
        after = copy.deepcopy(before)
        after["format"]["duration"] = "2.04"
        after["streams"][1]["duration"] = "2.04"
        self._validate(before, after)
