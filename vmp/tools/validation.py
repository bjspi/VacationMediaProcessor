"""Check produced media before the pipeline replaces an original."""

from __future__ import annotations

import math
from collections import Counter
from fractions import Fraction
from pathlib import Path

from PIL import Image

from ..core.models import AppSettings, MediaKind
from ..core.processes import run_process
from .video import probe_video


def _display_size(image: Image.Image) -> tuple[int, int]:
    width, height = image.size
    return (height, width) if image.getexif().get(274) in {5, 6, 7, 8} else (width, height)


def _validate_image(source: Path, target: Path) -> None:
    if {source.suffix.lower(), target.suffix.lower()} & {".heic", ".heif"}:
        import pillow_heif

        pillow_heif.register_heif_opener()
    with Image.open(source) as image:
        expected_size = _display_size(image)
    with Image.open(target) as image:
        image.verify()
    # verify() checks structure; load() also forces decoding of the full raster.
    with Image.open(target) as image:
        image.load()
        actual_size = _display_size(image)
    if actual_size != expected_size:
        raise ValueError(f"Image dimensions changed: expected {expected_size}, got {actual_size}: {target}")


def _positive_number(value: object) -> float | None:
    try:
        number = float(str(value))
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _frame_interval(stream: dict) -> float:
    for field in ("avg_frame_rate", "r_frame_rate"):
        try:
            rate = float(Fraction(str(stream.get(field))))
        except (ValueError, ZeroDivisionError):
            continue
        if rate > 0:
            return 1.0 / rate
    return 0.0


def _validate_video(source: Path, target: Path, settings: AppSettings) -> None:
    before = probe_video(source, settings)
    after = probe_video(target, settings)
    kinds = {"video", "audio", "subtitle"}
    before_streams = [s for s in before.get("streams", []) if isinstance(s, dict) and s.get("codec_type") in kinds]
    after_streams = [s for s in after.get("streams", []) if isinstance(s, dict) and s.get("codec_type") in kinds]
    before_counts = Counter(s["codec_type"] for s in before_streams)
    after_counts = Counter(s["codec_type"] for s in after_streams)
    if not before_counts["video"] or before_counts != after_counts:
        raise ValueError(f"Media streams changed: expected {dict(before_counts)}, got {dict(after_counts)}: {target}")
    # Allow frame rounding and audio encoder padding, not a percentage of a
    # long recording (which could hide seconds or minutes of missing footage).
    tolerance = max(
        0.1, *(2 * _frame_interval(s) for s in before_streams + after_streams if s["codec_type"] == "video")
    )

    def check_duration(expected: object, actual: object, label: str) -> None:
        expected_seconds, actual_seconds = _positive_number(expected), _positive_number(actual)
        if expected_seconds is None or actual_seconds is None:
            raise ValueError(f"Cannot verify {label} duration: {target}")
        if abs(expected_seconds - actual_seconds) > tolerance:
            raise ValueError(
                f"{label} duration changed from {expected_seconds:.3f}s to {actual_seconds:.3f}s: {target}"
            )

    check_duration(before.get("format", {}).get("duration"), after.get("format", {}).get("duration"), "Video")
    for kind in ("video", "audio"):
        pairs = zip(
            (s for s in before_streams if s["codec_type"] == kind),
            (s for s in after_streams if s["codec_type"] == kind),
            strict=True,
        )
        for original, produced in pairs:
            if _positive_number(original.get("duration")) is not None:
                check_duration(original["duration"], produced.get("duration"), kind)
    run_process(
        [
            settings.tools.ffmpeg,
            "-hide_banner",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-err_detect",
            "explode",
            "-i",
            str(target),
            "-map",
            "0:v?",
            "-map",
            "0:a?",
            "-f",
            "null",
            "-",
        ]
    )


def validate_media_output(source: Path, target: Path, settings: AppSettings, kind: MediaKind) -> None:
    """Reject unreadable, incomplete or structurally different outputs."""
    if not target.is_file() or target.stat().st_size == 0:
        raise ValueError(f"Media output is missing or empty: {target}")
    if kind == MediaKind.IMAGE:
        _validate_image(source, target)
    else:
        _validate_video(source, target, settings)
