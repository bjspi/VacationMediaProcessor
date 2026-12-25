"""Compares pictures from real phones with the results they must have.

The pictures are too large and too private for the repository. They live in
``temp_samples``, one folder per collection; without them these tests are skipped.
Each folder describes its pictures in an ``expected.toml``::

    ["google-pixel-8__main.jpg"]
    name = "20231010_142304.jpg"    # left out: no capture time, the file must stay untouched
    offset = "+02:00"               # left out: unknown time zone, none may be claimed
    position = [48.13743, 11.57549] # left out: no GPS position
    size = [4080, 3072]             # upright, as a viewer shows it
    profile = "Display P3"          # left out: no color profile
    camera = { "ExifIFD:ISO" = 37 } # tags that must survive, by ExifTool name
    attached_bytes = 167369         # what the phone stores behind the picture, such as a depth map

The values are read from the camera tags and must never be copied from the output of the app.
"""

from __future__ import annotations

import json
import math
import shutil
import tempfile
import tomllib
import unittest
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from vmp.core.discovery import discover_media
from vmp.core.models import IMAGE_EXTENSIONS, AppSettings
from vmp.core.processes import run_process
from vmp.pipeline import apply_plans, scan_files
from vmp.pipeline.jpeg_maintenance import maintain_jpegs
from vmp.tools.image import display_size

_EXPECTATION_FILE = "expected.toml"
_COLLECTIONS = sorted(
    path.parent for path in (Path(__file__).parents[1] / "temp_samples").glob(f"*/{_EXPECTATION_FILE}")
)
_REQUIRED_TOOLS = ("exiftool", "nconvert")
# About one metre.
_POSITION_TOLERANCE_DEGREES = 0.00001
_QUARTER_TURN = 6
_ROUNDING_TOLERANCE = 0.0001
_PARALLEL_READS = 8
_READ_TAGS = (
    "-EXIF:all",
    "-MakerNotes:all",
    "-Composite:GPSLatitude",
    "-Composite:GPSLongitude",
    "-ICC_Profile:ProfileDescription",
    # Descriptions of attached pictures, which a new encode does not contain.
    "-MPF:all",
    "-XMP-GContainer:all",
    "-XMP-hdrgm:all",
    "-XMP-Device:all",
)
_DESCRIPTION_GROUPS = ("MPF", "MPImage", "XMP-GContainer", "XMP-hdrgm", "XMP-Device")
# Everything else in EXIF and the maker notes must survive full normalize.
_REMOVED_ON_PURPOSE = {
    "IFD0:Orientation": "the pixels are upright afterwards",
    "GPS:GPSDateStamp": "the clock of the GPS fix, which some apps mistake for the capture time",
    "GPS:GPSTimeStamp": "the clock of the GPS fix, which some apps mistake for the capture time",
    "ExifIFD:MaxApertureValue": "only in the second, nearly empty EXIF block of a Huawei Mate 50 Pro",
}
# Stored behind the picture, although ExifTool counts it among the maker notes.
_TRAILER_GROUPS = ("Samsung",)


@dataclass(frozen=True, slots=True)
class Expected:
    """What must come out for one picture."""

    size: list[int]
    attached_bytes: int
    name: str | None = None
    offset: str | None = None
    position: list[float] | None = None
    profile: str | None = None
    camera: dict[str, str | float] = field(default_factory=dict)


@unittest.skipUnless(_COLLECTIONS, "Local sample pictures are required")
@unittest.skipUnless(all(shutil.which(tool) for tool in _REQUIRED_TOOLS), "Media CLIs are required")
class RealSampleTests(unittest.TestCase):
    def test_every_picture_has_an_expected_result(self) -> None:
        for collection in _COLLECTIONS:
            pictures = {path.name for path in collection.iterdir() if path.suffix.lower() in IMAGE_EXTENSIONS}
            self.assertEqual(pictures, set(_expectations(collection)), collection)

    def test_full_normalize(self) -> None:
        for collection, root in self._working_copies():
            settings = AppSettings(skip_backup=True)
            # Some pictures have no capture time, which would hold back all others.
            settings.metadata.stop_on_conflict = False
            report = apply_plans(root, scan_files(discover_media(root), settings), settings)
            self.assertEqual(report.errors, [])
            original, written = _read_tags(collection), _read_tags(root)
            for source, expected in _expectations(collection).items():
                with self.subTest(source):
                    if expected.name is None:
                        self.assertEqual((root / source).read_bytes(), (collection / source).read_bytes())
                    else:
                        self._check_normalized(root / expected.name, written.get(expected.name, {}), expected)
                        self._check_nothing_got_lost(original[source], written[expected.name], expected)

    def test_jpg_fix_keeps_what_the_phone_attached(self) -> None:
        for collection, root in self._working_copies():
            turn = ["-n", f"-IFD0:Orientation={_QUARTER_TURN}"]
            run_process(["exiftool", "-q", "-overwrite_original", *turn, str(root)])
            report = maintain_jpegs(root, AppSettings(skip_backup=True))
            self.assertEqual(report.errors, [])
            for source, expected in _expectations(collection).items():
                with self.subTest(source):
                    self.assertEqual(_upright_size(root / source), expected.size[::-1])
                    self.assertEqual(
                        _ending(root / source, expected.attached_bytes),
                        _ending(collection / source, expected.attached_bytes),
                    )

    def _working_copies(self) -> Iterator[tuple[Path, Path]]:
        """Yield each collection together with a disposable copy of its pictures."""
        for collection in _COLLECTIONS:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / collection.name
                shutil.copytree(collection, root, ignore=shutil.ignore_patterns(_EXPECTATION_FILE))
                yield collection, root

    def _check_normalized(self, picture: Path, tags: dict[str, object], expected: Expected) -> None:
        """Compare a finished picture and its tags with the expected result."""
        self.assertTrue(picture.is_file(), f"{picture.name} is missing")
        self.assertEqual(_upright_size(picture), expected.size)
        self.assertEqual(tags.get("ExifIFD:OffsetTimeOriginal"), expected.offset)
        self.assertEqual(tags.get("ICC_Profile:ProfileDescription"), expected.profile)
        self.assertEqual([tag for tag in tags if tag.startswith(_DESCRIPTION_GROUPS)], [])
        position = [tags.get("Composite:GPSLatitude"), tags.get("Composite:GPSLongitude")]
        if expected.position is None:
            self.assertEqual(position, [None, None])
            return
        for actual, wanted in zip(position, expected.position, strict=True):
            self.assertAlmostEqual(actual, wanted, delta=_POSITION_TOLERANCE_DEGREES)

    def _check_nothing_got_lost(
        self, original: dict[str, object], written: dict[str, object], expected: Expected
    ) -> None:
        """Check the camera values and that only the intended tags are gone."""
        for tag, wanted in expected.camera.items():
            actual = written.get(tag)
            is_same = (
                math.isclose(actual, wanted, rel_tol=_ROUNDING_TOLERANCE)
                if isinstance(actual, (int, float)) and isinstance(wanted, (int, float))
                else str(actual) == wanted
            )
            self.assertTrue(is_same, f"{tag}: {actual!r} instead of {wanted!r}")
        lost = original.keys() - written.keys() - _REMOVED_ON_PURPOSE.keys() - {"SourceFile"}
        ignored_groups = (
            *_DESCRIPTION_GROUPS,
            *_TRAILER_GROUPS,
            *(("GPS", "Composite") if expected.position is None else ()),
        )
        self.assertEqual({tag for tag in lost if not tag.startswith(ignored_groups)}, set())


def _expectations(collection: Path) -> dict[str, Expected]:
    """Read the expected results of a collection."""
    entries = tomllib.loads((collection / _EXPECTATION_FILE).read_text(encoding="utf-8"))
    return {name: Expected(**entry) for name, entry in entries.items()}


def _read_tags(root: Path) -> dict[str, dict[str, object]]:
    """Return the tags of all pictures in a folder by file name.

    Each picture gets its own ExifTool: which undocumented tags of Google pictures it lists
    depends on the pictures it has read before (seen with 13.70).
    """
    pictures = sorted(root.glob("*.jpg"))
    with ThreadPoolExecutor(_PARALLEL_READS) as pool:
        return dict(zip((picture.name for picture in pictures), pool.map(_read_picture_tags, pictures), strict=True))


def _read_picture_tags(picture: Path) -> dict[str, object]:
    """Return the tags of one picture."""
    return json.loads(run_process(["exiftool", "-j", "-n", "-u", "-G1", *_READ_TAGS, str(picture)]).stdout)[0]


def _upright_size(picture: Path) -> list[int]:
    """Return width and height as a viewer shows them."""
    with Image.open(picture) as image:
        return list(display_size(image))


def _ending(file: Path, length: int) -> bytes:
    """Return the last bytes of a file."""
    content = file.read_bytes()
    return content[len(content) - length :]
