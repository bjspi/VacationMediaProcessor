"""Small real-tool roundtrips, skipped when the media CLIs are not installed."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from vmp.core.models import ActionKind, AppSettings, PlanStatus
from vmp.core.processes import run_process
from vmp.pipeline import apply_plans, scan_and_plan


@unittest.skipUnless(
    all(shutil.which(tool) for tool in ("exiftool", "nconvert", "ffmpeg", "ffprobe")), "Media CLIs are required"
)
class MediaToolRoundtripTests(unittest.TestCase):
    def test_shortened_transcode_cannot_replace_an_original_without_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "20240712_141516.mov"
            run_process(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=96x64:rate=25",
                    "-t",
                    "2",
                    "-c:v",
                    "libx264",
                    "-metadata",
                    "creation_time=2024-07-12T12:15:16Z",
                    str(source),
                ]
            )
            original = source.read_bytes()
            settings = AppSettings(skip_backup=True)
            _, plans = scan_and_plan(root, settings)
            target = plans[0].final_path

            def shortened_transcode(src, dst, *args, **kwargs):
                dst.parent.mkdir(parents=True, exist_ok=True)
                run_process(
                    [
                        "ffmpeg",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-i",
                        str(src),
                        "-t",
                        "0.2",
                        "-c:v",
                        "libx265",
                        "-preset",
                        "ultrafast",
                        str(dst),
                    ]
                )

            with patch("vmp.pipeline.apply.transcode_video", side_effect=shortened_transcode):
                report = apply_plans(root, plans, settings)
            self.assertEqual(report.changed, 0)
            self.assertEqual(len(report.errors), 1)
            self.assertIn("duration", report.errors[0])
            self.assertEqual(source.read_bytes(), original)
            self.assertFalse(target.exists())

    def test_normalized_jpeg_and_video_are_done_on_next_scan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "IMG_1234.jpg"
            Image.effect_noise((96, 64), 50).convert("RGB").save(image, quality=95)
            run_process(["exiftool", "-overwrite_original", "-EXIF:DateTimeOriginal=2024:07:12 14:15:16", str(image)])
            video = root / "20240712_141517.mov"
            run_process(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=96x64:rate=25",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:sample_rate=48000",
                    "-t",
                    "0.4",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                    "-metadata",
                    "creation_time=2024-07-12T12:15:17Z",
                    str(video),
                ]
            )
            settings = AppSettings()
            settings.images.parallel_workers = 1
            _, plans = scan_and_plan(root, settings)
            report = apply_plans(root, plans, settings)
            self.assertEqual(report.errors, [])
            self.assertEqual(report.changed, 2)
            results, plans = scan_and_plan(root, settings)
            self.assertEqual(len(results), 2)
            for result, plan in zip(results, plans, strict=True):
                self.assertEqual(result.status, PlanStatus.DONE, result.metadata.tags)
                self.assertFalse(
                    {a.kind for a in plan.actions} & {ActionKind.IMAGE_CONVERT, ActionKind.VIDEO_TRANSCODE}
                )
