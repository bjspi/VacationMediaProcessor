"""NConvert, Pillow and pillow-heif wrappers: conversion, orientation, thumbnails, depth."""

from __future__ import annotations

import base64
import json
import os
import shutil
import tempfile
from collections.abc import Sequence
from pathlib import Path

from PIL import ExifTags, Image

from ..core.heif import enable_heif_support
from ..core.logging_config import get_logger
from ..core.models import HEIF_EXTENSIONS, JPEG_EXTENSIONS, AppSettings
from ..core.processes import run_exiftool, run_process

LOGGER = get_logger(__name__)

_ORIENTATION_TAG = ExifTags.Base.Orientation

# EXIF orientations 5-8 swap width and height.
_TRANSPOSING_ORIENTATIONS = frozenset({5, 6, 7, 8})

# NConvert options that bake each EXIF orientation into the pixels. 1 is upright.
_BAKE_ORIENTATION_OPTIONS: dict[int, tuple[str, ...]] = {
    2: ("-xflip",),
    3: ("-rotate", "180"),
    4: ("-yflip",),
    5: ("-xflip", "-rotate", "270"),
    6: ("-rotate", "90"),
    7: ("-xflip", "-rotate", "90"),
    8: ("-rotate", "270"),
}

# The EXIF/DCF convention for embedded previews.
_EXIF_THUMBNAIL_SIZE = (160, 160)
_EXIF_THUMBNAIL_QUALITY = 80

# Where Pillow keeps a JPEG's index of further pictures (Multi-Picture Format).
_PICTURE_INDEX_KEY = "mp"

_BASE64_PREFIX = "base64:"


def display_size(image: Image.Image) -> tuple[int, int]:
    """Return the size a viewer shows after applying the EXIF orientation."""
    width, height = image.size
    transposed = image.getexif().get(_ORIENTATION_TAG) in _TRANSPOSING_ORIENTATIONS
    return (height, width) if transposed else (width, height)


def _exif_orientation(path: Path) -> int | None:
    """Return the raw EXIF orientation (1-8), or None when the tag is missing."""
    with Image.open(path) as image:
        return image.getexif().get(_ORIENTATION_TAG)


def _is_ansi_path(path: Path) -> bool:
    """Return whether NConvert can open the path; on Windows it only accepts the ANSI code page."""
    if os.name != "nt":
        return True
    try:
        str(path).encode("mbcs")
    except UnicodeEncodeError:
        return False
    return True


def _run_nconvert(settings: AppSettings, options: Sequence[str], source: Path, target: Path) -> None:
    """Run NConvert, detouring through a temp folder for paths it cannot open (e.g. "Český Krumlov")."""
    command = [settings.tools.xnconvert, "-quiet", "-overwrite", *options, "-o"]
    if _is_ansi_path(source) and _is_ansi_path(target):
        run_process([*command, str(target), str(source)])
        return
    with tempfile.TemporaryDirectory(prefix="vmp_nconvert_") as folder:
        safe_source = Path(folder) / f"source{source.suffix}"
        safe_target = Path(folder) / f"target{target.suffix}"
        shutil.copy2(source, safe_source)
        run_process([*command, str(safe_target), str(safe_source)])
        shutil.move(safe_target, target)


def _pixel_size(path: Path) -> tuple[int, int] | None:
    """Return the decoded pixel size, or None when the image cannot be read.

    pillow-heif applies the stored HEIF rotation on decode, so for HEIC/HEIF this is
    the size a correct viewer shows.
    """
    try:
        with Image.open(path) as image:
            return image.size
    except (OSError, ValueError):
        LOGGER.warning("Could not measure image size for orientation check: %s", path, exc_info=True)
        return None


def _output_needs_orientation_fix(
    display_dims: tuple[int, int] | None,
    raster_dims: tuple[int, int] | None,
) -> bool:
    """Return True when the output raster is the transpose of the display size.

    That is the unambiguous signature of a 90°/270° source whose rotation the
    converter failed to apply: the pixels are still in sensor orientation. Square
    images and equal sizes never trigger, so a correctly oriented output can never
    be flagged (no false positives). 180°/mirror-only cases do not change the
    dimensions and therefore cannot be detected this way.
    """
    if display_dims is None or raster_dims is None:
        return False
    width, height = display_dims
    return width != height and raster_dims == (height, width)


def _repair_heif_orientation(source: Path, target: Path, quality: int) -> None:
    """Re-render a HEIC/HEIF whose stored rotation this NConvert build ignored."""
    enable_heif_support()
    if not _output_needs_orientation_fix(_pixel_size(source), _pixel_size(target)):
        return
    LOGGER.warning("Converter did not apply the HEIF orientation of %s; re-rendering via pillow-heif.", source)
    with Image.open(source) as image:
        image.convert("RGB").save(target, "JPEG", quality=quality)


def convert_image(source: Path, target: Path, settings: AppSettings) -> None:
    """Encode an image as an upright JPEG with NConvert.

    NConvert ignores the EXIF orientation of JPEG sources, so it is passed as an
    explicit rotation. Rotating the decoded pixels is exact for every size, unlike the
    lossless ``-jpegtrans``, which cuts sizes such as 4000x3000 down to whole JPEG
    blocks. HEIC/HEIF rotation is applied while decoding, but only by some NConvert
    builds, so that output is checked and repaired. The metadata copy afterwards drops
    the Orientation tag, otherwise viewers would rotate the picture a second time.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    suffix = source.suffix.lower()
    is_heif = suffix in HEIF_EXTENSIONS
    quality = settings.images.heic_heif_jpeg_quality if is_heif else settings.images.jpeg_quality
    rotation: tuple[str, ...] = ()
    if suffix in JPEG_EXTENSIONS:
        rotation = _BAKE_ORIENTATION_OPTIONS.get(_exif_orientation(source) or 1, ())
    LOGGER.info("Converting image source=%s target=%s quality=%s rotation=%s", source, target, quality, rotation)
    _run_nconvert(settings, [*rotation, "-out", "jpeg", "-q", str(quality)], source, target)
    if is_heif:
        _repair_heif_orientation(source, target, quality)


def maintain_jpeg(source: Path, target: Path, settings: AppSettings) -> bool:
    """Write a losslessly rotated copy of a JPEG with a fresh EXIF thumbnail.

    Returns False when the rotation was left to the EXIF tag because something would get
    lost. The picture data itself is never re-encoded.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    LOGGER.info(
        "Maintaining JPEG source=%s target=%s rotate_by_exif=%s rebuild_thumb=%s",
        source,
        target,
        settings.images.jpeg_rotate_by_exif,
        settings.images.jpeg_rebuild_exif_thumbnail,
    )
    needs_rotation = (
        settings.images.jpeg_rotate_by_exif and (_exif_orientation(source) or 1) in _BAKE_ORIENTATION_OPTIONS
    )
    rotated = needs_rotation and _rotate_losslessly(source, target, settings)
    if not rotated:
        shutil.copy2(source, target)
    if settings.images.jpeg_rebuild_exif_thumbnail:
        _rebuild_thumbnail(target, settings)
    return rotated or not needs_rotation


def _rotate_losslessly(source: Path, target: Path, settings: AppSettings) -> bool:
    """Write a complete rotated copy; returns False when something would get lost.

    JPEG data can only be rotated in whole blocks of 8 or 16 pixels, so other sizes would
    lose a strip at the edge. Further pictures in the file (camera previews, HDR gain maps)
    are found by their position, which changes with the length of the rotated picture.
    """
    with Image.open(source) as original:
        if _PICTURE_INDEX_KEY in original.info:
            return False
        upright_size = display_size(original)
    _run_nconvert(settings, ["-jpegtrans", "exif"], source, target)
    with Image.open(target) as rotated:
        if rotated.size != upright_size:
            return False
    # NConvert only writes the picture. Restore what phones store behind it, on its own and
    # first: EXIF may point there, and ExifTool cannot move such data while it is missing.
    _write_tags(target, ["-tagsFromFile", str(source), "-Trailer"], settings)
    return True


def _rebuild_thumbnail(picture: Path, settings: AppSettings) -> None:
    """Replace the EXIF thumbnail by one of the current pixels.

    NConvert's ``-buildexifthumb`` is no alternative: next to ``-jpegtrans`` it keeps the
    old preview, and on its own it re-encodes the whole picture.
    """
    with tempfile.TemporaryDirectory(prefix="vmp_thumbnail_") as folder:
        thumbnail = Path(folder) / "thumbnail.jpg"
        with Image.open(picture) as image:
            image.thumbnail(_EXIF_THUMBNAIL_SIZE)
            image.convert("RGB").save(thumbnail, "JPEG", quality=_EXIF_THUMBNAIL_QUALITY)
        _write_tags(picture, [f"-ThumbnailImage<={thumbnail}"], settings)


def _write_tags(picture: Path, changes: list[str], settings: AppSettings) -> None:
    """Let ExifTool change a working copy, tolerating the minor errors many cameras write."""
    run_exiftool([settings.tools.exiftool, "-m", "-P", "-overwrite_original", *changes, str(picture)])


def embed_gdepth(source: Path, target_jpg: Path, settings: AppSettings) -> bool:
    """Preserve a HEIC/HEIF depth map in the converted JPEG as Google GDepth XMP.

    Extracts the primary depth image from ``source`` via pillow-heif and embeds it
    into ``target_jpg`` as base64 in the ``XMP-GDepth:DepthImage`` tag (the Google
    "Lens Blur"/depth format). This keeps the depth pixels recoverable/re-editable in
    Google Photos and depth-aware editors after the HEIC has been flattened to JPEG.

    Returns True only after reading back the exact embedded depth PNG. Returns
    False if the source has no readable depth image, writing fails, or readback
    differs. The caller must then keep the original when preservation is required.
    """
    try:
        import pillow_heif

        heif = pillow_heif.open_heif(str(source), convert_hdr_to_8bit=False)
        depth_images = heif.info.get("depth_images") or []
        if not depth_images:
            LOGGER.info("No embedded depth image found in %s; skipping GDepth", source)
            return False
        with tempfile.TemporaryDirectory(prefix="vmp_depth_") as folder:
            depth_png = Path(folder) / "depth.png"
            depth_images[0].to_pillow().save(depth_png, "PNG")
            _write_gdepth(depth_png, target_jpg, settings)
            if _read_gdepth(target_jpg, settings) != depth_png.read_bytes():
                raise ValueError(f"Embedded depth map differs from the source depth map: {target_jpg}")
    except Exception:
        LOGGER.warning("Failed to embed GDepth depth map for %s", source, exc_info=True)
        return False
    return True


def _write_gdepth(depth_png: Path, target_jpg: Path, settings: AppSettings) -> None:
    """Embed a depth PNG with the metadata Google's depth format requires."""
    LOGGER.info("Embedding GDepth depth map into %s", target_jpg)
    run_exiftool(
        [
            settings.tools.exiftool,
            "-m",
            "-P",  # the file already has the capture time as its date
            "-overwrite_original_in_place",
            f"-XMP-GDepth:DepthImage<={depth_png}",
            "-XMP-GDepth:Format=RangeInverse",
            "-XMP-GDepth:Mime=image/png",
            "-XMP-GDepth:Near=0",
            "-XMP-GDepth:Far=1",
            str(target_jpg),
        ]
    )


def _read_gdepth(target_jpg: Path, settings: AppSettings) -> bytes:
    """Return the embedded depth PNG, or raise ValueError when there is none."""
    readback = run_exiftool([settings.tools.exiftool, "-j", "-b", "-G1", "-XMP-GDepth:DepthImage", str(target_jpg)])
    encoded = json.loads(readback.stdout)[0].get("XMP-GDepth:DepthImage", "")
    if not encoded.startswith(_BASE64_PREFIX):
        raise ValueError(f"No depth map found after writing it: {target_jpg}")
    return base64.b64decode(encoded.removeprefix(_BASE64_PREFIX), validate=True)
