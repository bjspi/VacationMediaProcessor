"""Reads files with other tools than the app does, or at least past all of its own conclusions."""

from __future__ import annotations

import hashlib
import json
import tempfile
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from vmp.core.models import VIDEO_EXTENSIONS
from vmp.core.processes import run_exiftool, run_process
from vmp.gps.positions import Position

register_heif_opener()

_READ_COMMAND = ("exiftool", "-j", "-n", "-G1", "-s", "-all", "-api", "largefilesupport=1")
_FILES_PER_READ = 10
_PARALLEL_READS = 8
# Compared at this size, noise and the last bit of sharpness do not count.
_COMPARED_LONG_EDGE = 640
_FIRST_FRAME = ("-frames:v", "1", "-vf", f"scale={_COMPARED_LONG_EDGE}:-2")


@dataclass(frozen=True)
class MediaFile:
    """A media file with everything the tools say about it, read when it is needed."""

    path: Path
    tags: Mapping[str, Any]

    @property
    def is_video(self) -> bool:
        """Return whether this is a video."""
        return self.path.suffix.lower() in VIDEO_EXTENSIONS

    @cached_property
    def digest(self) -> str:
        """Return a hash of the content."""
        with self.path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest()

    @cached_property
    def streams(self) -> list[dict[str, Any]]:
        """Return what FFprobe says about the streams of a video."""
        command = ["ffprobe", "-v", "error", "-of", "json", "-show_streams", str(self.path)]
        return json.loads(run_process(command).stdout)["streams"]

    @cached_property
    def upright_size(self) -> tuple[int, int]:
        """Return width and height of a picture as a viewer shows them."""
        with Image.open(self.path) as image:
            return ImageOps.exif_transpose(image).size

    @cached_property
    def pixels(self) -> np.ndarray:
        """Return the upright picture, or the first one of a video, small and in gray."""
        if self.is_video:
            with tempfile.TemporaryDirectory() as folder:
                frame = Path(folder) / "frame.png"
                run_process(["ffmpeg", "-v", "error", "-i", str(self.path), *_FIRST_FRAME, str(frame)])
                return _small_and_gray(frame)
        return _small_and_gray(self.path)

    @property
    def position(self) -> Position | None:
        """Return where the file was taken; phones without a GPS fix store 0/0, which is no place."""
        latitude, longitude = (self.tags.get(f"Composite:GPS{axis}") for axis in ("Latitude", "Longitude"))
        if not isinstance(latitude, int | float) or not isinstance(longitude, int | float):
            return None
        if latitude == longitude == 0:
            return None
        return Position(latitude, longitude)


def read_files(paths: Sequence[Path]) -> list[MediaFile]:
    """Read the metadata of files in parallel."""
    batches = [paths[start : start + _FILES_PER_READ] for start in range(0, len(paths), _FILES_PER_READ)]
    with ThreadPoolExecutor(_PARALLEL_READS) as pool:
        return [file for files in pool.map(_read_batch, batches) for file in files]


def _read_batch(paths: Sequence[Path]) -> list[MediaFile]:
    """Read the metadata of a few files with one call."""
    entries = json.loads(run_exiftool([*_READ_COMMAND, *map(str, paths)]).stdout)
    tags = {Path(entry["SourceFile"]): entry for entry in entries}
    return [MediaFile(path, tags[path]) for path in paths]


def _small_and_gray(path: Path) -> np.ndarray:
    """Return a picture as brightness values."""
    with Image.open(path) as image:
        # JPEG can be decoded at a lower size, which saves most of the time.
        image.draft("RGB", (2 * _COMPARED_LONG_EDGE, 2 * _COMPARED_LONG_EDGE))
        upright = ImageOps.exif_transpose(image).convert("L")
    upright.thumbnail((_COMPARED_LONG_EDGE, _COMPARED_LONG_EDGE), Image.Resampling.BOX)
    return np.asarray(upright, dtype=float)
