"""Turns media files into ``QImage`` previews.

Everything here may run outside the GUI thread, which is why no ``QPixmap`` appears.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from PIL import Image
from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QImage, QImageReader

from ...core.file_access import reading
from ...core.heif import enable_heif_support
from ...core.logging_config import get_logger
from ...core.models import HEIF_EXTENSIONS, VIDEO_EXTENSIONS
from ...core.processes import NO_WINDOW_CREATIONFLAGS, resolve_executable

LOGGER = get_logger(__name__)

# The very first frame of a clip is often black or shaky, but some clips are shorter than a second.
_FRAME_POSITIONS_SECONDS = ("1", "0")
_FFMPEG_TIMEOUT_SECONDS = 15


def decode_image(path: Path, ffmpeg: str | None, size: int) -> QImage | None:
    """Return an upright preview with a long edge of at most ``size``, or None if that fails."""
    suffix = path.suffix.lower()
    with reading(path):
        if suffix in VIDEO_EXTENSIONS:
            return _decode_video_frame(path, ffmpeg, size)
        if suffix in HEIF_EXTENSIONS:
            return _decode_heif(path, size)
        return _decode_with_qt(path, size)


def _decode_with_qt(path: Path, size: int) -> QImage | None:
    """Decode a JPEG or PNG; the decoder shrinks it at once, which is much faster."""
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    full_size = reader.size()
    if max(full_size.width(), full_size.height()) > size:
        reader.setScaledSize(full_size.scaled(QSize(size, size), Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    return None if image.isNull() else image


def _decode_heif(path: Path, size: int) -> QImage | None:
    """Decode a HEIC/HEIF photo, which Qt cannot read."""
    enable_heif_support()
    try:
        with Image.open(path) as photo:
            photo.thumbnail((size, size))
            preview = photo.convert("RGBA")
    except Exception:
        # libheif raises many types for damaged files.
        LOGGER.debug("HEIC preview failed for %s", path, exc_info=True)
        return None
    # The copy owns its pixels; the image itself only borrows those of the bytes object.
    return QImage(preview.tobytes(), preview.width, preview.height, QImage.Format.Format_RGBA8888).copy()


def _decode_video_frame(path: Path, ffmpeg: str | None, size: int) -> QImage | None:
    """Let FFmpeg grab one frame."""
    executable = resolve_executable(ffmpeg) if ffmpeg else None
    if executable is None:
        return None
    for position in _FRAME_POSITIONS_SECONDS:
        try:
            image = QImage.fromData(_read_frame(executable, path, position, size))
        except (OSError, subprocess.SubprocessError):
            LOGGER.debug("Video preview failed for %s", path, exc_info=True)
            return None
        if not image.isNull():
            return image
    return None


def _read_frame(ffmpeg: str, path: Path, position: str, size: int) -> bytes:
    """Return one frame as BMP; empty if the clip ends before the position."""
    scale = f"scale='min({size},iw)':'min({size},ih)':force_original_aspect_ratio=decrease"
    command = [
        *(ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin"),
        *("-ss", position, "-i", str(path)),
        *("-frames:v", "1", "-vf", scale, "-f", "image2pipe", "-c:v", "bmp", "-"),
    ]
    return subprocess.run(
        command,
        capture_output=True,
        timeout=_FFMPEG_TIMEOUT_SECONDS,
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=True,
    ).stdout
