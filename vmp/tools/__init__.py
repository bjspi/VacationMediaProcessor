"""ExifTool metadata writing plus facade for the image/video tool wrappers.

The FFmpeg/FFprobe wrappers live in :mod:`vmp.tools.video`
and the NConvert/pillow-heif wrappers in
:mod:`vmp.tools.image`; both are re-exported here as
the package's public API.
"""

from __future__ import annotations

from pathlib import Path

from ..core.logging_config import get_logger
from ..core.models import AnalysisResult, AppSettings, MediaKind
from ..core.processes import run_exiftool
from ..metadata import metadata_write_tags
from ..metadata.camera import camera_make, camera_model
from ..metadata.writing import LOST_BY_CONVERSION_TAGS
from .image import convert_image, embed_gdepth, maintain_jpeg
from .video import transcode_video

__all__ = ["convert_image", "embed_gdepth", "maintain_jpeg", "transcode_video", "write_metadata"]

LOGGER = get_logger(__name__)

# Some phones store an orientation of 0, which says nothing and is no reason to turn anything.
_TURNED_ORIENTATIONS = ("Rotate", "Mirror")


def write_metadata(
    result: AnalysisResult,
    path: Path,
    settings: AppSettings,
    *,
    copy_from: Path | None = None,
) -> None:
    """Apply metadata normalization and cleanup to a media file.

    ``copy_from`` first carries over the metadata of the original to a freshly encoded
    file. Both happen in one ExifTool run: starting ExifTool costs more than the edit.
    """
    set_tags, delete_tags = metadata_write_tags(result, settings.metadata)
    edits = [*(f"-{tag}={value}" for tag, value in set_tags.items()), *(f"-{tag}=" for tag in delete_tags)]
    commands = [edits] if edits else []
    if copy_from is not None:
        # A copied date of a single video track would win over the one for all tracks.
        replaced = [f"--{tag}" for tag in set_tags]
        commands = [[*_tag_copy_args(result, copy_from), *replaced, *edits]]
        if result.item.kind == MediaKind.IMAGE:
            commands.insert(0, _exif_block_copy_args(copy_from))
    if commands:
        LOGGER.info(
            "Writing metadata path=%s copy_from=%s set_tags=%s delete_tags=%s",
            path,
            copy_from,
            sorted(set_tags),
            sorted(delete_tags),
        )
        first, *others = (["-m", "-overwrite_original", *command, str(path)] for command in commands)
        run_exiftool([settings.tools.exiftool, *first], *others)


def _exif_block_copy_args(source: Path) -> list[str]:
    """Return ExifTool arguments that copy the EXIF data of a picture unchanged.

    Copied tag by tag, some phones lose data: Huawei stores a second, nearly empty EXIF
    block whose values would win, and maker notes that are stored twice survive only by
    chance. As a block, the first one counts, as in every viewer.
    """
    return ["-TagsFromFile", str(source), "-EXIF"]


def _tag_copy_args(result: AnalysisResult, source: Path) -> list[str]:
    """Return ExifTool arguments that copy the metadata of ``source``, for pictures all but EXIF.

    ``-all:all`` leaves out the ICC profile, without which Display-P3 photos look
    washed out. The Orientation tag is deleted because ``convert_image`` already baked
    it into the pixels; an embedded thumbnail that still lies on its side goes with it.
    The new picture has no gain map, motion video or depth map, so nothing may announce them.
    ``-n`` copies raw values; the readable ones round an aperture of 1.78 to 1.8.
    """
    args = ["-n", "-TagsFromFile", str(source), "-all:all", "-unsafe"]
    if result.item.kind != MediaKind.IMAGE:
        return [*args, *_video_camera_args(result)]
    args.extend(["--EXIF:all", "--MakerNotes:all"])
    args.extend(["-ICC_Profile", "-IFD0:Orientation=", "-XMP-tiff:Orientation="])
    args.extend(f"-{tag}=" for tag in LOST_BY_CONVERSION_TAGS)
    if str(result.metadata.tags.get("IFD0:Orientation")).startswith(_TURNED_ORIENTATIONS):
        args.append("-IFD1:All=")
    return args


def _video_camera_args(result: AnalysisResult) -> list[str]:
    """Return ExifTool arguments that keep the camera of an encoded video.

    Samsung and GoPro name it in blocks that ExifTool can only read, so they are gone
    after encoding. Where iPhones keep the camera, there is room for every other one.
    """
    tags = result.metadata.tags
    camera = {"Keys:Make": camera_make(tags), "Keys:Model": camera_model(tags)}
    return [f"-{tag}={value}" for tag, value in camera.items() if value and tag not in tags]
