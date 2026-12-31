"""Tests for writing tags, above all into pictures with damaged EXIF data."""

import shutil
import struct
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import ExifTags, Image

from vmp.core.discovery import discover_media
from vmp.core.heif import enable_heif_support
from vmp.core.models import ActionKind, AppSettings, PlanStatus
from vmp.core.processes import ExternalToolError, ProcessResult, run_exiftool, run_process
from vmp.gps.positions import Position
from vmp.gps.records import GpsAssignment, GpsSuggestionMethod, record_from_result
from vmp.metadata import gps_coordinates
from vmp.pipeline import apply_plans, scan_files
from vmp.pipeline.gps_repair import apply_gps_assignments
from vmp.tools import tag_writing
from vmp.tools.tag_writing import replace_thumbnail, write_tags

_EDIT = ["-EXIF:Artist=x"]
_EXIF_HEADER = b"Exif\0\0"


def _save_with_missing_thumbnail(path: Path, **more_tags: str) -> None:
    """Save a picture whose main EXIF directory points behind the end of the EXIF data."""
    exif = Image.Exif()
    exif[ExifTags.Base.Make] = "samsung"
    exif[ExifTags.Base.Model] = "SM-S911B"
    exif[ExifTags.Base.Compression] = 6
    exif[ExifTags.Base.JpegIFOffset] = 978
    exif[ExifTags.Base.JpegIFByteCount] = 44215
    for name, value in more_tags.items():
        exif[ExifTags.Base[name]] = value
    exif[ExifTags.IFD.Exif] = {
        int(ExifTags.Base.DateTimeOriginal): "2024:07:12 14:15:16",
        int(ExifTags.Base.ExposureTime): 0.0599,
    }
    enable_heif_support()
    Image.effect_noise((640, 480), 50).convert("RGB").save(path, quality=100, exif=exif)


def _save_with_wrong_length(path: Path) -> None:
    """Save a picture with an embedded one whose length in the EXIF data is one byte too high."""
    embedded = BytesIO()
    Image.effect_noise((32, 24), 50).save(embedded, "JPEG")
    exif = Image.Exif()
    exif[ExifTags.Base.Compression] = 6
    exif[ExifTags.Base.JpegIFByteCount] = len(embedded.getvalue()) + 1
    exif[ExifTags.Base.JpegIFOffset] = 0
    exif[ExifTags.Base.JpegIFOffset] = len(exif.tobytes().removeprefix(_EXIF_HEADER))
    Image.new("RGB", (64, 48)).save(path, exif=exif.tobytes() + embedded.getvalue())


@contextmanager
def _empty_file(name: str) -> Iterator[Path]:
    """Provide a file for tests in which ExifTool does not really run."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / name
        path.touch()
        yield path


class RefusedWriteTests(unittest.TestCase):
    """EXIF data is only touched if it is the reason why ExifTool refuses to write."""

    def _calls(self, name: str, stderr: str, returncode: int = 1) -> int:
        """Return how often ExifTool runs before the write fails."""
        refused = ProcessResult(args=[], returncode=returncode, stdout="[{}]", stderr=stderr)
        with (
            _empty_file(name) as path,
            patch("vmp.tools.tag_writing.run_exiftool", return_value=refused) as run,
            self.assertRaises(ExternalToolError),
        ):
            write_tags(path, AppSettings(), _EDIT)
        return run.call_count

    def test_only_a_missing_embedded_picture_starts_a_repair(self) -> None:
        damage = "Error: Error reading OtherImageStart data in IFD0 - "
        with patch("vmp.tools.tag_writing._thumbnail_command", return_value=[]):
            self.assertGreater(self._calls("a.jpg", f"{damage}a.jpg"), 1)
            # ExifTool 13.71 claims success for such a HEIC file.
            warning = "Warning: [error] Error reading ThumbnailImage data in IFD0 - a.heic"
            self.assertGreater(self._calls("a.heic", warning, returncode=0), 1)
            # ExifTool 13.72 edits such a JPEG, but leaves the wrong reference in it.
            # It names IFD1 if there is a thumbnail already or one is added.
            for directory in ("IFD0", "IFD1"):
                warning = f"Warning: Error reading OtherImageStart data in {directory} - a.jpg"
                self.assertGreater(self._calls("a.jpg", warning, returncode=0), 1)
        for name, stderr in (
            ("a.mp4", f"{damage}a.mp4"),
            ("a.jpg", "Error: Error opening file - a.jpg"),
            ("a.jpg", ""),
        ):
            with self.subTest(name=name, stderr=stderr):
                self.assertEqual(self._calls(name, stderr), 1)

    def test_a_warning_about_data_of_the_camera_does_not_reject_a_written_file(self) -> None:
        for name, warning in (
            ("a.mov", "Warning: [error] Error reading ThumbnailImage data in IFD1 - a.mov"),
            ("a.jpg", "Warning: Error reading PreviewImageStart data in MakerNotes - a.jpg"),
        ):
            written = ProcessResult(args=[], returncode=0, stdout="    1 image files updated", stderr=warning)
            with (
                self.subTest(name=name),
                _empty_file(name) as path,
                patch("vmp.tools.tag_writing.run_exiftool", return_value=written) as run,
            ):
                self.assertIs(write_tags(path, AppSettings(), _EDIT), written)
                run.assert_called_once()


@unittest.skipUnless(all(shutil.which(tool) for tool in ("exiftool", "nconvert")), "Media CLIs are required")
class DamagedExifTests(unittest.TestCase):
    def _values(self, picture: Path, *tags: str) -> list[str]:
        """Return all values of some tags, one per line of ExifTool."""
        return run_exiftool(["exiftool", "-a", "-s3", *(f"-{tag}" for tag in tags), str(picture)]).stdout.splitlines()

    def _thumbnail_size(self, picture: Path) -> tuple[int, int]:
        """Return the size of the EXIF thumbnail."""
        thumbnail = picture.with_name("extracted.jpg")
        run_process(["exiftool", "-b", "-ThumbnailImage", "-W", str(thumbnail), str(picture)])
        with Image.open(thumbnail) as image:
            return image.size

    def test_a_missing_thumbnail_is_replaced_and_everything_else_stays(self) -> None:
        for suffix in (".jpg", ".heic"):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as tmp:
                picture = Path(tmp) / f"photo{suffix}"
                # ExifTool can read an ImageID, but not write it.
                _save_with_missing_thumbnail(picture, ImageID="album-42")
                pixels = Image.open(picture).tobytes()
                write_tags(picture, AppSettings(), _EDIT)
                self.assertEqual(self._values(picture, "ImageID", "Model", "Artist"), ["album-42", "SM-S911B", "x"])
                self.assertEqual(self._values(picture, "OtherImageStart", "OtherImageLength"), [])
                self.assertEqual(self._thumbnail_size(picture), (160, 120))
                self.assertEqual(Image.open(picture).tobytes(), pixels)

    def test_a_new_thumbnail_takes_the_place_of_a_missing_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            picture = Path(tmp) / "photo.jpg"
            _save_with_missing_thumbnail(picture)
            replace_thumbnail(picture, AppSettings())
            self.assertEqual(self._values(picture, "OtherImageStart", "OtherImageLength"), [])
            self.assertEqual(self._thumbnail_size(picture), (160, 120))

    def test_an_embedded_picture_that_can_be_read_is_not_given_up(self) -> None:
        """Its length is wrong by one byte; ExifTool reads it, but drops it when it writes."""
        with tempfile.TemporaryDirectory() as tmp:
            picture = Path(tmp) / "photo.jpg"
            _save_with_wrong_length(picture)
            with self.assertRaisesRegex(ExternalToolError, "OtherImageStart"):
                write_tags(picture, AppSettings(), _EDIT)

    def test_a_second_warning_does_not_hide_the_missing_thumbnail(self) -> None:
        """ExifTool only shows the first warning of a file by default."""
        with tempfile.TemporaryDirectory() as tmp:
            picture = Path(tmp) / "photo.heic"
            _save_with_missing_thumbnail(picture)
            data = picture.read_bytes()
            make = struct.pack("<HH", ExifTags.Base.Make, 2)
            order = "<" if make in data else ">"
            model, make = (struct.pack(f"{order}HH", tag, 2) for tag in (ExifTags.Base.Model, ExifTags.Base.Make))
            self.assertEqual(data.count(model), 1)
            picture.write_bytes(data.replace(model, make))  # Now there are two entries for the make.
            write_tags(picture, AppSettings(), _EDIT)
            self.assertEqual(self._values(picture, "Artist"), ["x"])

    def test_both_exif_blocks_of_a_picture_are_kept(self) -> None:
        """Some Huawei phones write two."""
        with tempfile.TemporaryDirectory() as tmp:
            picture, other = Path(tmp) / "photo.jpg", Path(tmp) / "other.jpg"
            _save_with_missing_thumbnail(picture)
            exif = Image.Exif()
            exif[ExifTags.Base.Software] = "only here"
            Image.new("RGB", (16, 16)).save(other, exif=exif)
            first, second = picture.read_bytes(), other.read_bytes()
            end = second.index(b"\xff\xe1") + 2
            segment = second[end - 2 : end + int.from_bytes(second[end : end + 2], "big")]
            begin = first.index(b"\xff\xe1") + 2
            behind = begin + int.from_bytes(first[begin : begin + 2], "big")
            picture.write_bytes(first[:behind] + segment + first[behind:])
            write_tags(picture, AppSettings(), ["-IFD0:Orientation#=1"])
            self.assertEqual(self._values(picture, "Model", "Software"), ["SM-S911B", "only here"])

    def test_a_repair_works_when_the_app_is_in_a_folder_with_a_foreign_name(self) -> None:
        """Windows hands ExifTool its command line in the ANSI code page, which has no such letters."""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "Český Krumlov 日本"
            folder.mkdir()
            config = Path(shutil.copy(tag_writing._MISSING_PICTURE_CONFIG, folder))
            picture = folder / "photo.jpg"
            _save_with_missing_thumbnail(picture)
            with patch.object(tag_writing, "_MISSING_PICTURE_CONFIG", config):
                write_tags(picture, AppSettings(), _EDIT)
            self.assertEqual(self._values(picture, "OtherImageStart"), [])

    def test_a_repair_that_loses_a_value_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            picture = Path(tmp) / "photo.jpg"
            _save_with_missing_thumbnail(picture)
            destructive = [*tag_writing._DELETE_PICTURE_REFERENCES, "-IFD0:Model="]
            with (
                patch.object(tag_writing, "_DELETE_PICTURE_REFERENCES", destructive),
                self.assertRaisesRegex(ExternalToolError, "OtherImageStart"),
            ):
                write_tags(picture, AppSettings(), _EDIT)

    def test_a_picture_whose_exif_points_to_a_missing_thumbnail_can_be_encoded(self) -> None:
        """Samsung's gallery leaves such a pointer in cropped pictures."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            picture = root / "20240712_141516.jpg"
            _save_with_missing_thumbnail(picture)
            self.assertEqual(self._values(picture, "OtherImageLength"), ["44215"])
            settings = AppSettings()
            plans = scan_files(discover_media(root), settings)
            self.assertIn(ActionKind.IMAGE_CONVERT, {action.kind for action in plans[0].actions})
            report = apply_plans(root, plans, settings)
            self.assertEqual((report.errors, report.changed), ([], 1))
            result = scan_files(discover_media(root), settings)[0].analysis
            self.assertEqual(result.status, PlanStatus.DONE)
            self.assertEqual(result.metadata.tags["IFD0:Model"], "SM-S911B")
            self.assertEqual(result.metadata.tags["ExifIFD:DateTimeOriginal"], "2024:07:12 14:15:16")
            self.assertNotIn("IFD0:OtherImageStart", result.metadata.tags)
            exposure = run_process(["exiftool", "-n", "-s3", "-ExposureTime", str(result.item.path)]).stdout
            self.assertAlmostEqual(float(exposure), 0.0599, places=6)

    def test_a_position_reaches_a_picture_whose_exif_points_to_a_missing_thumbnail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _save_with_missing_thumbnail(root / "20240712_141516.jpg")
            settings = AppSettings()
            record = record_from_result(scan_files(discover_media(root), settings)[0].analysis)
            position = Position(43.7731, 11.256)
            report = apply_gps_assignments(
                [GpsAssignment(record, position, GpsSuggestionMethod.MANUAL)], settings, create_backups=False
            )
            self.assertEqual([entry.error for entry in report.entries if entry.error], [])
            tags = scan_files(discover_media(root), settings)[0].analysis.metadata.tags
            self.assertAlmostEqual(gps_coordinates(tags).latitude, position.latitude, places=4)
            self.assertEqual(tags["IFD0:Model"], "SM-S911B")

    def test_the_reason_of_exiftool_is_reported_without_its_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "broken.jpg"
            broken.write_bytes(b"no picture")
            with self.assertRaises(ExternalToolError) as failure:
                write_tags(broken, AppSettings(), ["-EXIF:Artist=x"])
            self.assertIn("Not a valid JPG", str(failure.exception))
            self.assertNotIn("overwrite_original", str(failure.exception))
            self.assertNotIn("broken.jpg", str(failure.exception))


if __name__ == "__main__":
    unittest.main()
