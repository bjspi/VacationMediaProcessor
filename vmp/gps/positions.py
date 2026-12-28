"""Geographic positions and the little spherical math the program needs."""

from __future__ import annotations

import math
from typing import NamedTuple

_MAX_LATITUDE = 90.0
_MAX_LONGITUDE = 180.0
_FULL_CIRCLE = 360.0
_EARTH_RADIUS_KM = 6371.0088
# Below this angle two points are the same place, and dividing by its sine is meaningless.
_MIN_ANGLE_RADIANS = 1e-9


class Position(NamedTuple):
    """A point on the WGS84 globe in decimal degrees."""

    latitude: float
    longitude: float

    @property
    def is_valid(self) -> bool:
        """Return whether the position can be written to a file."""
        # NaN and infinity fail both comparisons.
        return abs(self.latitude) <= _MAX_LATITUDE and abs(self.longitude) <= _MAX_LONGITUDE

    @property
    def iso6709(self) -> str:
        """Return the position as videos store it, without an invented altitude."""
        return f"{self.latitude:+010.6f}{self.longitude:+011.6f}/"


def normalize_position(latitude: float, longitude: float) -> Position | None:
    """Return a valid position, or None when the input is unusable.

    Leaflet reports *unwrapped* longitudes: the tile layer repeats the world
    horizontally, so a click or pin drag on the copy east of the dateline arrives as
    e.g. ``200.0`` instead of ``-160.0``. Written unchanged, no reader would accept it.
    Latitude cannot be wrapped meaningfully and is rejected instead.
    """
    position = Position(latitude, longitude)
    # A valid longitude stays untouched: the modulo would shift its last decimals and
    # silently move a stored position.
    if position.is_valid:
        return position
    if not math.isfinite(longitude):
        return None
    wrapped = Position(latitude, _wrap_longitude(longitude))
    return wrapped if wrapped.is_valid else None


def _wrap_longitude(longitude: float) -> float:
    """Fold a longitude into -180..180 degrees."""
    return (longitude + _MAX_LONGITUDE) % _FULL_CIRCLE - _MAX_LONGITUDE


def distance_km(left: Position, right: Position) -> float:
    """Return the great-circle distance between two positions (haversine formula)."""
    lat1, lon1 = map(math.radians, left)
    lat2, lon2 = map(math.radians, right)
    half_chord = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return _EARTH_RADIUS_KM * 2 * math.asin(math.sqrt(min(1.0, half_chord)))


def interpolate_position(start: Position, end: Position, fraction: float) -> Position:
    """Return the position a fraction (0..1) along the shortest path between two others.

    Follows the globe, so a path across the dateline takes the short way.
    """
    if fraction <= 0:
        return start
    if fraction >= 1:
        return end
    angle = distance_km(start, end) / _EARTH_RADIUS_KM
    if angle < _MIN_ANGLE_RADIANS:
        return start
    start_share = math.sin((1 - fraction) * angle) / math.sin(angle)
    end_share = math.sin(fraction * angle) / math.sin(angle)
    x, y, z = (
        start_share * from_start + end_share * from_end
        for from_start, from_end in zip(_unit_vector(start), _unit_vector(end), strict=True)
    )
    return Position(math.degrees(math.atan2(z, math.hypot(x, y))), math.degrees(math.atan2(y, x)))


def _unit_vector(position: Position) -> tuple[float, float, float]:
    """Return a position as a point on the unit sphere."""
    latitude, longitude = map(math.radians, position)
    return (
        math.cos(latitude) * math.cos(longitude),
        math.cos(latitude) * math.sin(longitude),
        math.sin(latitude),
    )
