"""Corrected capture times in real files, skipped when the media CLIs are not installed."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from vmp.core.discovery import discover_media
from vmp.core.models import AnalysisResult, AppSettings, PlanStatus
from vmp.core.processes import run_process
from vmp.pipeline import apply_plans, scan_files
from vmp.pipeline.shared import VideoNotSmallerError
from vmp.planner import build_plans
from vmp.timestamps.correction import correct_capture_time

_WRONG_CLOCK = "2024:07:12 14:15:16"
_RIGHT_TIME = datetime(2024, 7, 13, 9, 30, 0)
_LATER = timedelta(hours=1)
_ZONE = timedelta(hours=2)
_VIDEO_CONTENT = ("-f", "lavfi", "-i", "testsrc2=size=96x64:rate=25", "-t", "1", "-c:v", "libx264")


def _wrong_header_dates() -> list[str]:
    """Return ExifTool arguments that give a video the wrong time everywhere, as a camera does."""
    tags = ("CreateDate", "ModifyDate", "TrackCreateDate", "TrackModifyDate", "MediaCreateDate", "MediaModifyDate")
    return [f"-QuickTime:{tag}={_WRONG_CLOCK}" for tag in tags]


@unittest.skipUnless(
    all(shutil.which(tool) for tool in ("exiftool", "nconvert", "ffmpeg", "ffprobe")), "Media CLIs are required"
)
class TimeRoundtripTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.settings = AppSettings(skip_backup=True)

    def _correct_and_process(self, new_time: datetime) -> dict[str, AnalysisResult]:
        """Correct all files to a time, process them and return what the next scan reads, by extension."""
        scanned = [plan.analysis for plan in scan_files(discover_media(self.root), self.settings)]
        tolerance = self.settings.metadata.sanity_tolerance_seconds
        corrected = [correct_capture_time(result, new_time, _ZONE, tolerance) for result in scanned]
        report = apply_plans(self.root, build_plans(corrected, self.settings), self.settings)
        self.assertEqual((report.errors, report.changed), ([], len(scanned)))
        plans = scan_files(discover_media(self.root), self.settings)
        return {plan.analysis.item.path.suffix: plan.analysis for plan in plans}

    def _track_dates(self, video: AnalysisResult) -> set[str]:
        """Return the different dates in the headers of all tracks."""
        return {
            value
            for tag, value in video.metadata.tags.items()
            if tag.startswith("Track") and tag.endswith(("CreateDate", "ModifyDate"))
        }

    def test_corrected_time_is_what_the_next_scan_reads(self) -> None:
        picture, video = self.root / "DJI_0001.jpg", self.root / "DJI_0002.mov"
        Image.effect_noise((96, 64), 50).convert("RGB").save(picture, quality=95)
        run_process(["exiftool", "-overwrite_original", f"-EXIF:DateTimeOriginal={_WRONG_CLOCK}", str(picture)])
        run_process(["ffmpeg", "-hide_banner", "-loglevel", "error", *_VIDEO_CONTENT, str(video)])
        run_process(["exiftool", "-overwrite_original", *_wrong_header_dates(), str(video)])

        pixels = {}
        for new_time in (_RIGHT_TIME, _RIGHT_TIME + _LATER):
            results = self._correct_and_process(new_time)
            for extension in (".jpg", ".mp4"):
                with self.subTest(new_time=new_time, extension=extension):
                    result = results[extension]
                    self.assertEqual((result.resolved.local_dt, result.resolved.offset), (new_time, _ZONE))
                    self.assertEqual(result.status, PlanStatus.DONE)
                    self.assertEqual(result.item.path.stem, f"{new_time:%Y%m%d_%H%M%S}")
            self.assertEqual(self._track_dates(results[".mp4"]), {f"{new_time - _ZONE:%Y:%m:%d %H:%M:%S}"})
            pixels[new_time] = Image.open(results[".jpg"].item.path).convert("RGB").tobytes()
        self.assertEqual(*pixels.values(), "Correcting a processed picture must not encode it again")

    def test_time_gets_into_a_video_that_is_not_worth_encoding(self) -> None:
        video = self.root / "DJI_0002.mov"
        run_process(["ffmpeg", "-hide_banner", "-loglevel", "error", *_VIDEO_CONTENT, str(video)])
        with patch("vmp.pipeline.encode._require_worthwhile_size", side_effect=VideoNotSmallerError("larger")):
            result = self._correct_and_process(_RIGHT_TIME)[".mov"]
        self.assertEqual((result.resolved.local_dt, result.resolved.offset), (_RIGHT_TIME, _ZONE))
        self.assertEqual((result.item.path.stem, result.codec), (f"{_RIGHT_TIME:%Y%m%d_%H%M%S}", "avc1"))


if __name__ == "__main__":
    unittest.main()
