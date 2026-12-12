"""Required depth preservation must succeed before an original is replaced."""

import base64
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from vmp.core.models import AppSettings, MediaItem, MediaKind, RawMetadata
from vmp.core.processes import run_process
from vmp.metadata import analyze_item
from vmp.pipeline.apply import _apply_one_plan
from vmp.planner import build_plans
from vmp.tools.image import embed_gdepth


def synthetic_depth():
    depth = Image.new("L", (16, 12))
    depth.putdata(list(range(192)))
    return depth, SimpleNamespace(info={"depth_images": [SimpleNamespace(to_pillow=lambda: depth)]})


class DepthSafetyTests(unittest.TestCase):
    def test_missing_depth_and_decoder_failures_are_reported(self) -> None:
        with (
            patch("pillow_heif.open_heif", return_value=SimpleNamespace(info={})),
            patch("vmp.tools.image.run_process") as run,
        ):
            self.assertFalse(embed_gdepth(Path("portrait.heic"), Path("portrait.jpg"), AppSettings()))
        run.assert_not_called()
        with patch("pillow_heif.open_heif", side_effect=ValueError("Cannot decode depth")):
            self.assertFalse(embed_gdepth(Path("portrait.heic"), Path("portrait.jpg"), AppSettings()))

    def test_write_failures_and_missing_or_wrong_readback_are_reported(self) -> None:
        _, heif = synthetic_depth()
        results = (
            RuntimeError("Write failed"),
            SimpleNamespace(stdout="[{}]"),
            SimpleNamespace(
                stdout=json.dumps([{"XMP-GDepth:DepthImage": "base64:" + base64.b64encode(b"wrong depth").decode()}])
            ),
            SimpleNamespace(stdout="invalid JSON"),
        )
        for result in results:
            with (
                self.subTest(result=result),
                patch("pillow_heif.open_heif", return_value=heif),
                patch(
                    "vmp.tools.image.run_process",
                    side_effect=[result] if isinstance(result, Exception) else [None, result],
                ),
            ):
                self.assertFalse(embed_gdepth(Path("portrait.heic"), Path("portrait.jpg"), AppSettings()))

    def test_failed_required_embed_keeps_original_with_or_without_backup(self) -> None:
        for skip_backup in (False, True):
            with self.subTest(skip_backup=skip_backup), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source = root / "portrait.heic"
                original = b"Original HEIC with primary image and depth"
                source.write_bytes(original)
                settings = AppSettings(skip_backup=skip_backup)
                settings.images.preserve_depth_as_gdepth = True
                item = MediaItem(source, root, MediaKind.IMAGE)
                analysis = analyze_item(
                    item,
                    RawMetadata(str(source), {"ExifIFD:DateTimeOriginal": "2024:07:12 14:15:16"}),
                    settings.metadata,
                )
                analysis.has_depth = True
                plan = build_plans([analysis], settings)[0]

                def convert(src, target, run_settings):
                    target.parent.mkdir(parents=True, exist_ok=True)
                    Image.new("RGB", (32, 24), "red").save(target)

                with (
                    patch("vmp.pipeline.apply.convert_image", side_effect=convert),
                    patch("vmp.pipeline.apply.copy_all_metadata"),
                    patch("vmp.pipeline.apply.write_metadata"),
                    patch("vmp.pipeline.apply.embed_gdepth", return_value=False) as embed,
                    patch("vmp.pipeline.apply.validate_media_output") as validate,
                ):
                    outcome = _apply_one_plan(plan, settings, "test", None, 1, 1)
                embed.assert_called_once()
                validate.assert_not_called()
                self.assertFalse(outcome.changed)
                self.assertIn("Could not preserve the depth map", outcome.errors[0])
                self.assertEqual(source.read_bytes(), original)
                self.assertFalse(plan.final_path.exists())
                if not skip_backup:
                    self.assertEqual(outcome.backup_path.read_bytes(), original)


@unittest.skipUnless(shutil.which("exiftool"), "ExifTool is required")
class DepthReadbackTests(unittest.TestCase):
    def test_real_exiftool_preserves_the_exact_depth_pixels(self) -> None:
        depth, heif = synthetic_depth()
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "portrait.heic"
            target = Path(tmp) / "portrait.jpg"
            Image.new("RGB", (32, 24), "red").save(target)
            # Only the HEIC depth decoder is synthetic; embedding and readback use
            # the real tool so tag aliases and base64 serialization are exercised.
            with patch("pillow_heif.open_heif", return_value=heif):
                self.assertTrue(embed_gdepth(source, target, AppSettings()))
            tags = json.loads(run_process(["exiftool", "-j", "-b", "-G1", "-XMP-GDepth:All", str(target)]).stdout)[0]
            png = base64.b64decode(tags["XMP-GDepth:DepthImage"].removeprefix("base64:"))
            with Image.open(io.BytesIO(png)) as embedded:
                self.assertEqual(embedded.size, depth.size)
                self.assertEqual(embedded.tobytes(), depth.tobytes())
            self.assertEqual(tags["XMP-GDepth:Mime"], "image/png")
