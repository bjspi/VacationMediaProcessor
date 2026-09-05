"""Small real-tool roundtrips, skipped when the media CLIs are not installed."""

import shutil
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from vmp.core.models import ActionKind, AppSettings, PlanStatus
from vmp.core.processes import run_process
from vmp.pipeline import apply_plans, scan_and_plan


@unittest.skipUnless(all(shutil.which(tool) for tool in ("exiftool", "nconvert", "ffmpeg", "ffprobe")), "Media CLIs are required")
class MediaToolRoundtripTests(unittest.TestCase):
    def test_normalized_jpeg_and_video_are_done_on_next_scan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "IMG_1234.jpg"
            Image.effect_noise((96, 64), 50).convert("RGB").save(image, quality=95)
            run_process(["exiftool", "-overwrite_original", "-EXIF:DateTimeOriginal=2024:07:12 14:15:16", str(image)])
            video = root / "20240712_141517.mov"
            run_process([
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                "-i", "testsrc2=size=96x64:rate=25", "-t", "0.4", "-c:v", "libx264",
                "-metadata", "creation_time=2024-07-12T12:15:17Z", str(video),
            ])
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
                self.assertFalse({a.kind for a in plan.actions} & {ActionKind.IMAGE_CONVERT, ActionKind.VIDEO_TRANSCODE})
