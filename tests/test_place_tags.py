"""City and country as text: which files get them, and what ExifTool makes of them."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from vmp.core.discovery import discover_media
from vmp.core.heif import enable_heif_support
from vmp.core.models import (
    ActionKind,
    AnalysisResult,
    ApplyMode,
    AppSettings,
    MediaItem,
    MediaKind,
    MediaPlan,
    Place,
    PlanStatus,
    RawMetadata,
)
from vmp.core.processes import run_process
from vmp.metadata import analyze_item, metadata_write_tags
from vmp.metadata.place import stored_place
from vmp.pipeline import apply_plans, scan_files
from vmp.pipeline.shared import VideoNotSmallerError
from vmp.planner import build_plans

_FIESOLE = Place(name="Fiesole", city="Fiesole", state="Toskana", country="Italien", country_code="IT")
_FIESOLE_TAGS = {
    "XMP-photoshop:City": "Fiesole",
    "XMP-photoshop:State": "Toskana",
    "XMP-photoshop:Country": "Italien",
    "XMP-iptcCore:CountryCode": "IT",
}
_TOKYO = Place(name="東京", city="東京", country="日本", country_code="JP")
_DATED = {"ExifIFD:DateTimeOriginal": "2026:12:24 16:20:50"}


def _settings(mode: ApplyMode = ApplyMode.FULL_NORMALIZE, *, write_place: bool = True) -> AppSettings:
    settings = AppSettings(skip_backup=True)
    settings.metadata.apply_mode = mode
    settings.metadata.write_place = write_place
    return settings


def _picture(tags: dict[str, str], place: Place | None = _FIESOLE, name: str = "a.jpg") -> AnalysisResult:
    """Return the analysis of a picture whose place was looked up."""
    path = Path.cwd() / name
    item = MediaItem(path, path.parent, MediaKind.IMAGE)
    result = analyze_item(item, RawMetadata(str(path), dict(tags)), AppSettings().metadata)
    result.place = place
    return result


def _written_place(result: AnalysisResult, settings: AppSettings) -> dict[str, str]:
    """Return the tags of the place that a run writes; the plan has to announce them."""
    [plan] = build_plans([result], settings)
    set_tags, _delete_tags = metadata_write_tags(result, settings.metadata)
    written = {tag: value for tag, value in set_tags.items() if tag in _FIESOLE_TAGS}
    is_announced = any(action.kind == ActionKind.WRITE_PLACE for action in plan.actions)
    assert is_announced == bool(written), (is_announced, written)
    return written


class PlacePlanTests(unittest.TestCase):
    def test_place_is_written_only_by_the_full_workflow_and_if_wanted(self) -> None:
        for mode in ApplyMode:
            with self.subTest(mode):
                expected = _FIESOLE_TAGS if mode == ApplyMode.FULL_NORMALIZE else {}
                self.assertEqual(_written_place(_picture(_DATED), _settings(mode)), expected)
        self.assertEqual(_written_place(_picture(_DATED), _settings(write_place=False)), {})

    def test_a_place_somebody_entered_stays(self) -> None:
        for tag in ("XMP-photoshop:City", "IPTC:Country-PrimaryLocationName", "XMP-iptcCore:CountryCode"):
            with self.subTest(tag):
                self.assertEqual(_written_place(_picture({**_DATED, tag: "Zuhause"}), _settings()), {})

    def test_empty_field_does_not_hide_the_place_in_the_older_one(self) -> None:
        tags = {"XMP-photoshop:City": " ", "IPTC:City": "Bern"}
        self.assertEqual(stored_place(tags), Place(name="Bern", city="Bern"))
        self.assertIsNone(stored_place({"XMP-photoshop:City": ""}))

    def test_unknown_parts_are_left_out(self) -> None:
        for place, expected in (
            (None, {}),
            (Place(), {}),
            (Place(name="Nordsee"), {}),
            (
                Place("Berlin", "Berlin", "", "Deutschland", "DE"),
                {
                    "XMP-photoshop:City": "Berlin",
                    "XMP-photoshop:Country": "Deutschland",
                    "XMP-iptcCore:CountryCode": "DE",
                },
            ),
        ):
            with self.subTest(place=place):
                self.assertEqual(_written_place(_picture(_DATED, place), _settings()), expected)

    def test_finished_files_and_those_with_only_a_date_get_it_too(self) -> None:
        finished = _picture(_DATED)
        finished.status, finished.was_processed = PlanStatus.DONE, True
        only_date = _picture({}, name="IMG-20240712-WA0001.jpg")
        self.assertTrue(only_date.resolved.local_date_only)
        for result in (finished, only_date):
            self.assertEqual(_written_place(result, _settings()), _FIESOLE_TAGS)

    def test_files_that_no_run_touches_announce_nothing(self) -> None:
        self.assertEqual(_written_place(_picture({}, name="a.jpg"), _settings()), {})

    def test_answer_of_the_service_cannot_add_an_argument_for_exiftool(self) -> None:
        place = Place(city="Fiesole\n-EXIF:Artist=x")
        self.assertEqual(
            _written_place(_picture(_DATED, place), _settings()), {"XMP-photoshop:City": "Fiesole -EXIF:Artist=x"}
        )


@unittest.skipUnless(all(map(shutil.which, ("exiftool", "ffmpeg", "ffprobe"))), "Media CLIs are required")
class PlaceFileTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def _read(self, path: Path) -> dict[str, str]:
        """Return everything that is stored in a file, without its size, dates and structure."""
        groups = ("-File:all", "-System:all", "-ExifTool:all", "-Composite:all", "-QuickTime:MediaData*", "-XMPToolkit")
        arguments = ["exiftool", "-j", "-a", "-G1", *(f"-{group}" for group in groups)]
        return json.loads(run_process([*arguments, str(path)]).stdout)[0]

    def _create_files(self) -> None:
        """Create a file of every kind with a date in its metadata."""
        enable_heif_support()
        picture = Image.effect_mandelbrot((160, 96), (-2, -1, 1, 1), 20).convert("RGB")
        for name in ("a.jpg", "b.heic", "c.png"):
            picture.save(self.root / name)
        source = ["-f", "lavfi", "-i", "testsrc2=size=96x64:rate=25", "-t", "0.4", "-c:v", "libx264"]
        created = ["-metadata", "creation_time=2026-12-24T15:20:50Z", str(self.root / "d.mp4")]
        run_process(["ffmpeg", "-hide_banner", "-loglevel", "error", *source, *created])
        dates = ["-EXIF:DateTimeOriginal=2026:12:24 16:20:50", "-EXIF:OffsetTimeOriginal=+01:00"]
        pictures = [str(self.root / name) for name in ("a.jpg", "b.heic", "c.png")]
        position = [
            "-GPS:GPSLatitude=35.68",
            "-GPS:GPSLatitudeRef=N",
            "-GPS:GPSLongitude=139.7",
            "-GPS:GPSLongitudeRef=E",
        ]
        run_process(["exiftool", "-q", "-overwrite_original", *dates, *position, *pictures])
        coordinates = "-GPSCoordinates=35.68, 139.7"
        run_process(["exiftool", "-q", "-overwrite_original", coordinates, str(self.root / "d.mp4")])

    def _plan(self, place: Place, settings: AppSettings) -> list[MediaPlan]:
        """Scan all files and plan as if they had been taken at a place."""
        results = [plan.analysis for plan in scan_files(discover_media(self.root), settings)]
        for result in results:
            result.place = place
        return build_plans(results, settings)

    def _process(self, place: Place, settings: AppSettings) -> None:
        """Scan and process all files as if they had been taken at a place."""
        plans = self._plan(place, settings)
        report = apply_plans(self.root, plans, settings)
        self.assertEqual((report.changed, report.errors, report.warnings), (len(plans), [], []))

    def _create_video(self, path: Path) -> None:
        """Create a video with a date and a position."""
        source = ["-f", "lavfi", "-i", "testsrc2=size=96x64:rate=25", "-t", "0.4", "-c:v", "libx264"]
        created = ["-metadata", "creation_time=2026-12-24T15:20:50Z", str(path)]
        run_process(["ffmpeg", "-hide_banner", "-loglevel", "error", *source, *created])
        run_process(["exiftool", "-q", "-overwrite_original", "-GPSCoordinates=43.77, 11.26", str(path)])

    def _create_picture(self) -> Path:
        """Create a dated picture with a position."""
        path = self.root / "20261224_162050.jpg"
        Image.new("RGB", (64, 48)).save(path)
        position = [
            "-GPS:GPSLatitude=43.77",
            "-GPS:GPSLatitudeRef=N",
            "-GPS:GPSLongitude=11.26",
            "-GPS:GPSLongitudeRef=E",
        ]
        run_process(["exiftool", "-q", "-overwrite_original", *position, str(path)])
        return path

    def test_all_kinds_of_files_get_the_place_and_nothing_else_changes(self) -> None:
        self._create_files()
        settings = _settings(write_place=False)
        settings.images.heic_heif_to_jpg = False
        self._process(_TOKYO, settings)  # The first run encodes, so only the second one is compared.
        paths = sorted(path for path in self.root.iterdir() if path.is_file())
        before = {path: self._read(path) for path in paths}
        settings.metadata.write_place = True
        self._process(_TOKYO, settings)
        self.assertEqual({path.suffix for path in paths}, {".jpg", ".heic", ".png", ".mp4"})
        expected = {
            "XMP-photoshop:City": "東京",
            "XMP-photoshop:Country": "日本",
            "XMP-iptcCore:CountryCode": "JP",
        }
        for path in paths:
            with self.subTest(path.suffix):
                self.assertEqual(self._read(path), before[path] | expected)
        for plan in scan_files(discover_media(self.root), settings):
            self.assertEqual(stored_place(plan.analysis.metadata.tags), _TOKYO)

    def test_file_changed_after_the_scan_is_left_alone(self) -> None:
        for change in (
            "-XMP-photoshop:City=Bern",
            "-GPS:GPSLatitude=52.5",
            "-EXIF:DateTimeOriginal=2026:12:24 12:00:00",
        ):
            with self.subTest(change):
                path = self._create_picture()
                plans = self._plan(_FIESOLE, _settings())
                run_process(["exiftool", "-q", "-overwrite_original", change, str(path)])
                changed_elsewhere = path.read_bytes()
                report = apply_plans(self.root, plans, _settings())
                self.assertEqual((report.changed, len(report.errors)), (0, 1))
                self.assertIn("neu scannen", report.errors[0])
                self.assertEqual(path.read_bytes(), changed_elsewhere)

    def test_place_gets_into_a_video_that_is_not_worth_encoding(self) -> None:
        video = self.root / "20261224_162050.mov"
        self._create_video(video)
        with patch("vmp.pipeline.encode._require_worthwhile_size", side_effect=VideoNotSmallerError("larger")):
            report = apply_plans(self.root, self._plan(_FIESOLE, _settings()), _settings())
        self.assertEqual((report.changed, report.errors), (1, []))
        [plan] = scan_files(discover_media(self.root), _settings())
        self.assertEqual(stored_place(plan.analysis.metadata.tags), _FIESOLE)
        self.assertEqual((plan.analysis.item.suffix, plan.analysis.codec), (".mov", "avc1"))

    def test_place_in_old_iptc_tags_is_found(self) -> None:
        run_process(["exiftool", "-q", "-overwrite_original", "-IPTC:City=Bern", str(self._create_picture())])
        [plan] = scan_files(discover_media(self.root), _settings())
        self.assertEqual(stored_place(plan.analysis.metadata.tags), Place(name="Bern", city="Bern"))


if __name__ == "__main__":
    unittest.main()
