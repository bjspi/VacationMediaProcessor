"""Small real-tool roundtrips, skipped when the media CLIs are not installed."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import ExifTags, Image

from vmp.core.discovery import discover_media
from vmp.core.models import ActionKind, AppSettings, PlanStatus
from vmp.core.processes import run_process
from vmp.gps.positions import Position
from vmp.gps.records import GpsAssignment, GpsSuggestionMethod, record_from_result
from vmp.metadata import gps_coordinates
from vmp.metadata.gps import placeholder_tags
from vmp.pipeline import apply_plans, scan_files
from vmp.pipeline.gps_repair import apply_gps_assignments
from vmp.tools import maintain_jpeg
from vmp.tools.video import probe_video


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
            plans = scan_files(discover_media(root), settings)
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

            with patch("vmp.pipeline.encode.transcode_video", side_effect=shortened_transcode):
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
            plans = scan_files(discover_media(root), settings)
            report = apply_plans(root, plans, settings)
            self.assertEqual(report.errors, [])
            self.assertEqual(report.changed, 2)
            plans = scan_files(discover_media(root), settings)
            self.assertEqual(len(plans), 2)
            for plan in plans:
                result = plan.analysis
                self.assertEqual(result.status, PlanStatus.DONE, result.metadata.tags)
                self.assertFalse(
                    {a.kind for a in plan.actions} & {ActionKind.IMAGE_CONVERT, ActionKind.VIDEO_TRANSCODE}
                )

    def test_players_read_the_metadata_of_a_phone_clip_as_before(self) -> None:
        """With two tables of keys in one file, FFmpeg took the date for the position and the model for the frame rate."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clip = root / "20240712_141517.mp4"
            source = ["-f", "lavfi", "-i", "testsrc2=size=96x64:rate=25", "-t", "0.4", "-c:v", "libx264"]
            created = ["-metadata", "creation_time=2024-07-12T12:15:17Z"]
            run_process(["ffmpeg", "-hide_banner", "-loglevel", "error", *source, *created, str(clip)])
            phone_tags = [
                "-Keys:AndroidCaptureFPS=25",
                "-Keys:AndroidVersion=14",
                "-UserData:GPSCoordinates=43.77, 11.26",
            ]
            run_process(["exiftool", "-overwrite_original", *phone_tags, str(clip)])
            settings = AppSettings()

            def tags_for_players(path: Path) -> dict[str, str]:
                tags = probe_video(path, settings)["format"]["tags"]
                return {name: tags[name] for name in ("location", "com.android.capture.fps", "com.android.version")}

            expected = tags_for_players(clip)
            report = apply_plans(root, scan_files(discover_media(root), settings), settings)
            self.assertEqual((report.changed, report.errors), (1, []))
            self.assertEqual(tags_for_players(clip), expected)

    def test_added_position_is_the_only_one_before_and_after_encoding(self) -> None:
        """Samsung phones store 0/0 without a fix, and everything but this program read that first."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clip = root / "20240712_141517.mp4"
            source = ["-f", "lavfi", "-i", "testsrc2=size=96x64:rate=25", "-t", "0.4", "-c:v", "libx264"]
            created = ["-metadata", "creation_time=2024-07-12T12:15:17Z"]
            run_process(["ffmpeg", "-hide_banner", "-loglevel", "error", *source, *created, str(clip)])
            run_process(["exiftool", "-overwrite_original", "-UserData:GPSCoordinates=0, 0", str(clip)])
            settings = AppSettings()

            def positions() -> dict[str, Position | None]:
                """Return what the usual tags say, and what players read."""
                places = ("Keys:GPSCoordinates", "UserData:GPSCoordinates")
                tags = run_process(["exiftool", "-j", "-n", "-G1", *(f"-{tag}" for tag in places), str(clip)]).stdout
                stored = json.loads(tags)[0]
                probe_tags = probe_video(clip, settings)["format"]["tags"]
                player = {"Keys:GPSCoordinates": probe_tags.get("location", "")}
                return {tag: gps_coordinates({tag: stored.get(tag)}) for tag in places} | {
                    "player": gps_coordinates(player)
                }

            self.assertEqual(set(positions().values()), {None})
            [plan] = scan_files(discover_media(root), settings)
            place = Position(-33.448912, -70.669265)
            assignment = GpsAssignment(record_from_result(plan.analysis), place, GpsSuggestionMethod.MANUAL)
            self.assertEqual(apply_gps_assignments([assignment], settings, create_backups=False).changed, 1)
            self.assertEqual(set(positions().values()), {place})
            report = apply_plans(root, scan_files(discover_media(root), settings), settings)
            self.assertEqual((report.changed, report.errors), (1, []))
            self.assertEqual(set(positions().values()), {place})
            [plan] = scan_files(discover_media(root), settings)
            self.assertEqual(plan.analysis.status, PlanStatus.DONE)
            self.assertEqual(placeholder_tags(plan.analysis.metadata.tags), [])

    def test_lossless_rotation_keeps_what_follows_the_picture(self) -> None:
        """Samsung stores its time stamp and depth map after the end of the JPEG."""
        with tempfile.TemporaryDirectory() as tmp:
            source, target = Path(tmp) / "photo.jpg", Path(tmp) / "work" / "photo.jpg"
            exif = Image.Exif()
            exif[ExifTags.Base.Orientation] = 6
            Image.effect_mandelbrot((160, 96), (-2, -1, 1, 1), 20).save(source, "JPEG", exif=exif)
            trailer = b"made-up trailer"
            source.write_bytes(source.read_bytes() + trailer)

            self.assertTrue(maintain_jpeg(source, target, AppSettings()))

            with Image.open(target) as rotated:
                self.assertEqual(rotated.size, (96, 160))
                self.assertEqual(rotated.getexif().get(ExifTags.Base.Orientation, 1), 1)
            self.assertTrue(target.read_bytes().endswith(trailer))

    def test_picture_with_an_index_of_further_pictures_is_not_rotated(self) -> None:
        """The index names file positions, which a rotated main picture would shift."""
        with tempfile.TemporaryDirectory() as tmp:
            source, target = Path(tmp) / "photo.jpg", Path(tmp) / "work" / "photo.jpg"
            exif = Image.Exif()
            exif[ExifTags.Base.Orientation] = 6
            picture = Image.effect_mandelbrot((160, 96), (-2, -1, 1, 1), 20)
            second = Image.new("L", (80, 48), 200)
            picture.save(source, "MPO", save_all=True, append_images=[second], exif=exif)

            self.assertFalse(maintain_jpeg(source, target, AppSettings()))

            with Image.open(target) as kept:
                self.assertEqual(kept.getexif().get(ExifTags.Base.Orientation), 6)
                kept.seek(1)
                self.assertEqual(kept.size, second.size)

    def test_converted_picture_does_not_announce_a_missing_gain_map(self) -> None:
        """Phones describe the HDR gain map behind the picture, which a new encode does not have."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "photo.jpg"
            Image.new("RGB", (96, 64), "teal").save(source)
            tags = [
                "-EXIF:DateTimeOriginal=2025:09:07 19:42:55",
                "-XMP-hdrgm:Version=1.0",
                "-XMP-GCamera:MotionPhoto=1",
            ]
            run_process(["exiftool", "-overwrite_original", *tags, str(source)])
            settings = AppSettings(skip_backup=True)

            report = apply_plans(root, scan_files(discover_media(root), settings), settings)

            self.assertEqual((report.changed, report.errors), (1, []))
            stored = run_process(["exiftool", "-s", "-XMP:all", str(root / "20250907_194255.jpg")]).stdout
            self.assertNotIn("MotionPhoto", stored)
            self.assertNotIn("hdrgm", stored)
            self.assertNotRegex(stored, r"(?m)^Version ")
