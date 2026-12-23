"""GPS coordinate extraction from ExifTool tag dictionaries."""

from __future__ import annotations

import re
from typing import Any

from ..gps.positions import Position
from ..timestamps.parsing import get_first_str

_LATITUDE_TAGS = ("GPS:GPSLatitude", "Composite:GPSLatitude", "XMP:GPSLatitude", "XMP-exif:GPSLatitude")
_LONGITUDE_TAGS = ("GPS:GPSLongitude", "Composite:GPSLongitude", "XMP:GPSLongitude", "XMP-exif:GPSLongitude")
_LATITUDE_REF_TAGS = ("GPS:GPSLatitudeRef", "Composite:GPSLatitudeRef")
_LONGITUDE_REF_TAGS = ("GPS:GPSLongitudeRef", "Composite:GPSLongitudeRef")
# Videos store both values in one tag.
_COMBINED_TAGS = (
    "Composite:GPSPosition",
    "Keys:GPSCoordinates",
    "UserData:GPSCoordinates",
    "ItemList:GPSCoordinates",
    "QuickTime:GPSCoordinates",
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


def gps_coordinates(tags: dict[str, Any]) -> Position | None:
    """Return the position of a file from its ExifTool tags, or None.

    Handles both the formatted DMS strings ExifTool emits by default and plain
    decimal values, drawing from the GPS, Composite, XMP and QuickTime groups.
    """
    position = _separate_position(tags) or _combined_position(tags)
    if position is None or position == _NO_FIX or not position.is_valid:
        return None
    return position


def has_gps(tags: dict[str, Any]) -> bool:
    """Return True when the tags contain usable GPS coordinates."""
    return gps_coordinates(tags) is not None


def _separate_position(tags: dict[str, Any]) -> Position | None:
    """Read latitude and longitude from their own tags."""
    return _position(
        _parse_coordinate(get_first_str(tags, *_LATITUDE_TAGS), get_first_str(tags, *_LATITUDE_REF_TAGS)),
        _parse_coordinate(get_first_str(tags, *_LONGITUDE_TAGS), get_first_str(tags, *_LONGITUDE_REF_TAGS)),
    )


def _combined_position(tags: dict[str, Any]) -> Position | None:
    """Read both values from the first tag that holds them together."""
    value = get_first_str(tags, *_COMBINED_TAGS)
    if value is None:
        return None
    iso6709 = _ISO6709_RE.match(value)
    if iso6709 is not None:
        return Position(float(iso6709["lat"]), float(iso6709["lon"]))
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
