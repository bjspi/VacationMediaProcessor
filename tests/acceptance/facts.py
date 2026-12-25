"""What a user would notice about a file: its name, dates, place, look, and what got lost.

The facts contain no coordinates and no serial numbers, so a report about private pictures
can be shown to a reviewer.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

import numpy as np

from vmp.gps.positions import distance_km
from vmp.metadata.camera import camera_make, camera_model

from .observe import MediaFile

Facts = dict[str, Any]

_PEAK_SQUARED = 255**2
_SAME_LOOK_DB = 32.0
_SIMILAR_LOOK_DB = 25.0
_METERS_PER_KM = 1000
_SAME_PLACE_METERS = 2
_SAME_NUMBER = 1e-3
_LONGEST_VALUE = 80
_BYTES_PER_MB = 1_000_000

_DATE_NAMES = re.compile(r"(Date|DateTime\w*|DateCreated|SubSecTime\w*|OffsetTime\w*|UtcOffset|DateStamp|TimeStamp)$")
_CREATION_NAMES = re.compile(r":(CreationTime|DateTimeOriginal|DateTimeDigitized|TimeCreated)$")
# Computed from other tags, or about something else than the capture.
_NO_DATES = re.compile(r"^(File|System|Composite|ICC[-_].*):|ProfileDateTime$")
# Describes how a file is built, which every converter changes. The picture itself is compared instead.
_STRUCTURE = re.compile(
    r"^(ExifTool|System|File|Composite|JFIF|QuickTime|Track\d+|PNG-pHYs|ICC[-_].*|MPImage\d*):|^SourceFile$"
    r"|(Offset|Offsets|Length|ByteCounts?|Orientation|ImageWidth|ImageHeight|Resolution|ResolutionUnit)$"
    r"|:(YCbCrPositioning|Compression|ComponentsConfiguration|ExifByteOrder|XMPToolkit|BitDepth|ColorType|Interlace"
    r"|Filter|InteropIndex|InteropVersion|FlashpixVersion|ExifVersion|ThumbnailImage|PreviewImage|HandlerType"
    r"|HandlerVendorID|PixelsPerUnit[XY]|PixelUnits)$"
)
_TRACK = re.compile(r"^Track\d+:")
_COMMENT = re.compile(r":(UserComment|Comment)$")
_ATTACHMENTS = {
    "depth map": re.compile(r"^(XMP-depthData|XMP-GDepth|XMP-depthBlurEffect):|:DepthMapData$"),
    "HDR gain map": re.compile(r"^(XMP-HDRGainMap|XMP-hdrgm|MPF):"),
    "motion video": re.compile(r":(EmbeddedVideoFile|MotionPhoto|MicroVideo)$"),
}


def describe(file: MediaFile, app_reads: str) -> Facts:
    """Return what there is to know about one file; ``app_reads`` is what a scan of the app makes of it."""
    tags = file.tags
    facts: Facts = {
        "format": tags.get("File:FileType"),
        "megabytes": round(file.path.stat().st_size / _BYTES_PER_MB, 1),
        "dates": _dates(tags),
        "file_date": f"{datetime.fromtimestamp(file.path.stat().st_mtime).astimezone():%Y-%m-%d %H:%M:%S}",
        "app_reads": app_reads,
        "has_position": file.position is not None,
        "camera": " ".join(filter(None, (camera_make(tags), camera_model(tags)))),
        "comment": _comment(tags),
        "attached": [name for name, pattern in _ATTACHMENTS.items() if any(map(pattern.search, tags))],
    }
    if file.is_video:
        return facts | {"streams": [_stream(stream) for stream in file.streams]}
    return facts | {
        "upright_size": list(file.upright_size),
        "color_profile": next((tags[tag] for tag in tags if tag.endswith(":ProfileDescription")), None),
    }


def compare(original: MediaFile, result: MediaFile) -> Facts:
    """Return what processing did to a file."""
    if original.digest == result.digest:
        return {"content": "every byte as before"}
    before, after = _content_tags(original.tags), _content_tags(result.tags)
    percent = 100 * result.path.stat().st_size / original.path.stat().st_size
    return {
        "content": _look(original, result),
        "percent_of_size": round(percent),
        "position": _place(original, result),
        "tags_lost": sorted(before.keys() - after.keys()),
        "tags_added": sorted(after.keys() - before.keys()),
        "tags_changed": {
            tag: f"{_short(before[tag])} -> {_short(after[tag])}"
            for tag in sorted(before.keys() & after.keys())
            if not _is_same(before[tag], after[tag])
        },
    }


def _dates(tags: Mapping[str, Any]) -> dict[str, str]:
    """Return everything the file says about the capture time, and how many tracks of a video say it."""
    dates = {tag: str(value) for tag, value in tags.items() if _is_date(tag) and not _TRACK.match(tag)}
    tracks = Counter((_TRACK.sub("Tracks:", tag), str(value)) for tag, value in tags.items() if _TRACK.match(tag))
    for (tag, value), count in sorted(tracks.items()):
        if _is_date(tag):
            text = f"{value} ({count}x)"
            dates[tag] = f"{dates[tag]} / {text}" if tag in dates else text
    return dates


def _is_date(tag: str) -> bool:
    """Return whether a tag says something about the capture time."""
    return bool(_DATE_NAMES.search(tag) or _CREATION_NAMES.search(tag)) and not _NO_DATES.search(tag)


def _comment(tags: Mapping[str, Any]) -> str:
    """Return the comments, which also hold the note of the app."""
    return " | ".join(str(value) for tag, value in sorted(tags.items()) if _COMMENT.search(tag) and str(value).strip())


def _content_tags(tags: Mapping[str, Any]) -> dict[str, Any]:
    """Return the tags whose loss would be a loss; dates and comments are listed on their own."""
    return {
        tag: value
        for tag, value in tags.items()
        if not _is_date(tag) and not _STRUCTURE.search(tag) and not _COMMENT.search(tag)
    }


def _is_same(left: object, right: object) -> bool:
    """Compare two values; copying may round a number in the last digits."""
    if isinstance(left, int | float) and isinstance(right, int | float):
        return math.isclose(left, right, rel_tol=_SAME_NUMBER)
    return str(left) == str(right)


def _short(value: object) -> str:
    """Return a value short enough for a report."""
    text = str(value)
    return text if len(text) <= _LONGEST_VALUE else f"{text[:_LONGEST_VALUE]}…"


def _place(original: MediaFile, result: MediaFile) -> str:
    """Tell whether the file is still at its place on the map, without naming the place."""
    before, after = original.position, result.position
    if before is None or after is None:
        return {(True, True): "none", (True, False): "added"}.get((before is None, after is None), "LOST")
    meters = distance_km(before, after) * _METERS_PER_KM
    return "kept" if meters <= _SAME_PLACE_METERS else f"moved by {meters:.0f} m"


def _look(original: MediaFile, result: MediaFile) -> str:
    """Tell whether the picture still looks the same, upright and with the same crop."""
    before, after = original.pixels, result.pixels
    if any(abs(left - right) > 2 for left, right in zip(before.shape, after.shape, strict=True)):
        return f"OTHER SHAPE {before.shape} -> {after.shape}"
    rows, columns = np.minimum(before.shape, after.shape)
    error = np.mean((before[:rows, :columns] - after[:rows, :columns]) ** 2)
    if not error:
        return "same pixels"
    likeness = 10 * math.log10(_PEAK_SQUARED / error)
    if likeness >= _SAME_LOOK_DB:
        return "looks the same"
    return "looks similar" if likeness >= _SIMILAR_LOOK_DB else f"LOOKS DIFFERENT ({likeness:.0f} dB)"


def _stream(stream: Mapping[str, Any]) -> str:
    """Describe one stream of a video in a line."""
    parts: Iterable[object]
    if stream["codec_type"] == "video":
        side_data = stream.get("side_data_list", [])
        rotation = next((entry["rotation"] for entry in side_data if "rotation" in entry), 0)
        parts = (
            f"{stream['width']}x{stream['height']}",
            f"rotated {rotation}" if rotation else "",
            f"{stream['nb_frames']} frames",
            stream.get("pix_fmt"),
            stream.get("color_range"),
            stream.get("color_primaries"),
            stream.get("color_transfer"),
            "Dolby Vision" if any("DOVI" in entry.get("side_data_type", "") for entry in side_data) else "",
        )
    elif stream["codec_type"] == "audio":
        parts = (f"{stream['channels']} channels", f"{stream['sample_rate']} Hz")
    else:
        parts = (stream.get("codec_tag_string"),)
    duration = f"{float(stream['duration']):.1f} s" if "duration" in stream else ""
    described = (stream["codec_type"], stream.get("codec_name"), *parts, duration)
    return " ".join(str(part) for part in described if part)
