"""Reads the position of a file from its ExifTool tags and tells which tags to write for one.

Phones without a GPS fix store an empty position or 0/0, which maps show off Africa. Such a
placeholder counts as no position. As other programs may read it first, the real position takes
its place as soon as there is one; until then, it is one of the junk tags that a cleanup removes.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from ..core.models import MediaKind
from ..gps.positions import Position
from ..timestamps.parsing import get_first_str

# Pictures store latitude and longitude separately; EXIF needs further tags for the hemisphere.
_PICTURE_TAGS = {
    "GPS": ("GPS:GPSLatitude", "GPS:GPSLatitudeRef", "GPS:GPSLongitude", "GPS:GPSLongitudeRef"),
    "XMP": ("XMP:GPSLatitude", "XMP:GPSLongitude"),
    "XMP-exif": ("XMP-exif:GPSLatitude", "XMP-exif:GPSLongitude"),
}
_LATITUDE_REF_TAGS = ("GPS:GPSLatitudeRef", "Composite:GPSLatitudeRef")
_LONGITUDE_REF_TAGS = ("GPS:GPSLongitudeRef", "Composite:GPSLongitudeRef")
_APPLE_VIDEO_TAG = "Keys:GPSCoordinates"
_PHONE_VIDEO_TAG = "UserData:GPSCoordinates"  # also read by Android and FFmpeg
_FFMPEG_COPY_TAG = "UserData:LocationInformation"  # FFmpeg repeats the position here when it encodes
# Videos store both values in one tag, and may have several of them.
_VIDEO_TAGS = (
    _APPLE_VIDEO_TAG,
    _PHONE_VIDEO_TAG,
    "ItemList:GPSCoordinates",
    "QuickTime:GPSCoordinates",
    _FFMPEG_COPY_TAG,
)
# What devices write while they have no GPS fix.
_NO_FIX = Position(0.0, 0.0)

_MINUTES_PER_DEGREE = 60
_SECONDS_PER_DEGREE = 3600
_SOUTH_AND_WEST = ("S", "W")

# "52 deg 31' 12.00\" N", "52.52 N" or plain "52.52"
_COORDINATE_RE = re.compile(
    r"(?P<deg>[-+]?\d+(?:\.\d+)?)\s*(?:deg|°)?"
    r"(?:\s*(?P<min>\d+(?:\.\d+)?)\s*')?"
    r"(?:\s*(?P<sec>\d+(?:\.\d+)?)\s*\")?"
    r"\s*(?P<ref>[NSEW])?",
    re.IGNORECASE,
)
# "+52.5200+013.4050+035.000/"
_ISO6709_RE = re.compile(r"^\s*(?P<lat>[+-]\d{2}(?:\.\d+)?)(?P<lon>[+-]\d{3}(?:\.\d+)?)(?:[+-]\d+(?:\.\d+)?)?/?\s*$")
# "(none) Role=shooting Lat=52.52000 Lon=13.40500 Alt=0.00 Body=earth Notes="
_LOCATION_INFORMATION_RE = re.compile(r"Lat=(?P<lat>-?\d+(?:\.\d+)?) Lon=(?P<lon>-?\d+(?:\.\d+)?)")
_DIGIT_RE = re.compile(r"\d")


def gps_coordinates(tags: dict[str, Any]) -> Position | None:
    """Return the position of a file from its ExifTool tags, or None.

    Handles both the formatted DMS strings ExifTool emits by default and plain
    decimal values, drawing from the GPS, Composite, XMP and QuickTime groups.
    """
    return next((position for position in _stored_positions(tags) if position != _NO_FIX and position.is_valid), None)


def has_gps(tags: dict[str, Any]) -> bool:
    """Return True when the tags contain usable GPS coordinates."""
    return gps_coordinates(tags) is not None


def position_edits(
    kind: MediaKind, tags: dict[str, Any], position: Position | None
) -> tuple[dict[str, str], list[str]]:
    """Return the tags to set and to delete so that every program finds this position, or none, in a file.

    A position goes to all usual places that do not hold a real one yet; what is real stays as it is.
    """
    real_tags = {tag for place, stored in _places(tags) if stored != _NO_FIX and stored.is_valid for tag in place}
    new_tags = _position_tags(kind, position) if position is not None else {}
    set_tags = {tag: value for tag, value in new_tags.items() if tag not in real_tags}
    obsolete_tags = placeholder_tags(tags)
    if obsolete_tags and kind == MediaKind.VIDEO:
        # Encoding repeats the placeholder here, so the scan has not seen it yet.
        obsolete_tags.append(_FFMPEG_COPY_TAG)
    return set_tags, [tag for tag in dict.fromkeys(obsolete_tags) if tag not in real_tags | set_tags.keys()]


def placeholder_tags(tags: dict[str, Any]) -> list[str]:
    """Return all tags that hold nothing or 0/0 instead of a position."""
    return [tag for place, stored in _places(tags) if stored == _NO_FIX for tag in place]


def contradicts_itself(tags: dict[str, Any]) -> bool:
    """Return whether a file has a position, but other programs may read a placeholder instead."""
    return has_gps(tags) and bool(placeholder_tags(tags))


def _places(tags: dict[str, Any]) -> Iterator[tuple[tuple[str, ...], Position]]:
    """Yield the tags of each place where a file stores a position, and that position.

    An empty place counts as 0/0. One with half a position or an unknown format is left out,
    as nobody can tell whether it is worth something.
    """
    pictures = ((place, _separate_position(tags, group)) for group, place in _PICTURE_TAGS.items())
    videos = (((tag,), _combined_position(tags, tag)) for tag in _VIDEO_TAGS)
    for place, stored in (*pictures, *videos):
        values = [str(tags[tag]) for tag in place if tag in tags and not tag.endswith("Ref")]
        if stored is not None:
            yield place, stored
        elif values and not any(map(_DIGIT_RE.search, values)):
            yield place, _NO_FIX


def _position_tags(kind: MediaKind, position: Position) -> dict[str, str]:
    """Return a position as tags, in every place where programs look for it.

    HEIC pictures are built like videos, but ExifTool refuses to write the tags of videos to
    them, and viewers read the EXIF data anyway.
    """
    if kind == MediaKind.VIDEO:
        return dict.fromkeys((_APPLE_VIDEO_TAG, _PHONE_VIDEO_TAG), position.iso6709)
    latitude, longitude = position
    return {
        "GPS:GPSLatitude": f"{abs(latitude):.8f}",
        "GPS:GPSLatitudeRef": "N" if latitude >= 0 else "S",
        "GPS:GPSLongitude": f"{abs(longitude):.8f}",
        "GPS:GPSLongitudeRef": "E" if longitude >= 0 else "W",
    }


def _stored_positions(tags: dict[str, Any]) -> Iterator[Position]:
    """Yield all positions of a file; a placeholder may stand before the real one."""
    candidates = (
        *(_separate_position(tags, group) for group in ("GPS", "Composite", "XMP", "XMP-exif")),
        *(_combined_position(tags, tag) for tag in ("Composite:GPSPosition", *_VIDEO_TAGS)),
    )
    yield from (position for position in candidates if position is not None)


def _separate_position(tags: dict[str, Any], group: str) -> Position | None:
    """Read latitude and longitude from their own tags."""
    return _position(
        _parse_coordinate(get_first_str(tags, f"{group}:GPSLatitude"), get_first_str(tags, *_LATITUDE_REF_TAGS)),
        _parse_coordinate(get_first_str(tags, f"{group}:GPSLongitude"), get_first_str(tags, *_LONGITUDE_REF_TAGS)),
    )


def _combined_position(tags: dict[str, Any], tag: str) -> Position | None:
    """Read both values from a tag that holds them together."""
    value = get_first_str(tags, tag)
    if value is None:
        return None
    signed = _ISO6709_RE.match(value) or _LOCATION_INFORMATION_RE.search(value)
    if signed is not None:
        return Position(float(signed["lat"]), float(signed["lon"]))
    latitude, _, longitude = value.partition("," if "," in value else " ")
    return _position(_parse_coordinate(latitude), _parse_coordinate(longitude))


def _position(latitude: float | None, longitude: float | None) -> Position | None:
    """Combine two coordinates if both are known."""
    return Position(latitude, longitude) if latitude is not None and longitude is not None else None


def _parse_coordinate(value: str | None, hemisphere: str | None = None) -> float | None:
    """Parse one coordinate into signed decimal degrees.

    ExifTool may report an unsigned value plus a separate "West" or "South".
    """
    match = _COORDINATE_RE.search(value or "")
    if match is None:
        return None
    degrees = float(match["deg"])
    decimal = (
        abs(degrees) + float(match["min"] or 0) / _MINUTES_PER_DEGREE + float(match["sec"] or 0) / _SECONDS_PER_DEGREE
    )
    reference = (match["ref"] or hemisphere or "").upper()
    is_negative = degrees < 0 or reference.startswith(_SOUTH_AND_WEST)
    return -decimal if is_negative else decimal
