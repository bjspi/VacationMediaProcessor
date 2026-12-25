"""Names of places from OpenStreetMap (Nominatim), for folder and file names."""

from __future__ import annotations

import http.client
import json
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path

from ..core.logging_config import get_logger
from ..core.settings import settings_dir, write_atomic
from .positions import Position

LOGGER = get_logger(__name__)

_SERVICE_URL = "https://nominatim.openstreetmap.org/reverse"
_CITY_ZOOM = "10"
_PLACE_KINDS = ("island", "city", "town", "village", "municipality", "county", "state", "country")

# Cache by rounded coordinates so repeated suggestions for the same trip area
# reuse one HTTP response (also keeps Nominatim usage polite during drags).
_GEOCODE_CACHE: dict[tuple[float, float], str] = {}

# Files within about two kilometres share one request. A city is larger than that.
_CELL_DEGREES = 0.02
# The usage policy of Nominatim allows one request per second.
_SECONDS_PER_REQUEST = 1.0
# About a hundred metres: enough to find a city, and no exact address leaves the computer.
_REQUEST_DECIMALS = 3


def reverse_geocode_place(lat: float, lon: float, timeout: float = 4.0) -> str | None:
    """Return the name of a place, an empty string if it has none, or None if the service is unavailable."""
    cache_key = (round(lat, 3), round(lon, 3))
    if cache_key not in _GEOCODE_CACHE:
        place = _request_place(lat, lon, timeout)
        if place is None:
            return None
        _GEOCODE_CACHE[cache_key] = place
    return _GEOCODE_CACHE[cache_key]


def _request_place(lat: float, lon: float, timeout: float) -> str | None:
    """Ask the service for the city, or whatever comes closest to one."""
    params = urllib.parse.urlencode(
        {"format": "jsonv2", "lat": f"{lat:.5f}", "lon": f"{lon:.5f}", "zoom": _CITY_ZOOM, "addressdetails": "1"}
    )
    request = urllib.request.Request(
        f"{_SERVICE_URL}?{params}", headers={"User-Agent": "VacationMediaProcessor/0.1 (media organizer)"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, http.client.HTTPException):
        LOGGER.debug("Reverse geocode failed for %s,%s", lat, lon, exc_info=True)
        return None
    address = data.get("address", {})
    names = (address.get(kind) for kind in _PLACE_KINDS)
    return str(next(filter(None, names), None) or data.get("name") or "")


def name_places(
    positions: Iterable[Position], on_progress: Callable[[int, int], None], is_cancelled: Callable[[], bool]
) -> dict[Position, str]:
    """Return the name of the place for each position; those that could not be looked up are missing.

    Names are remembered on disk, so a folder that is opened again needs no requests.
    """
    known = _load_names()
    cell_by_position = {position: _cell(position) for position in positions}
    unknown = {cell: position for position, cell in cell_by_position.items() if cell not in known}
    for number, (cell, position) in enumerate(unknown.items(), start=1):
        if is_cancelled():
            break
        on_progress(number, len(unknown))
        started = time.monotonic()
        name = reverse_geocode_place(*(round(degrees, _REQUEST_DECIMALS) for degrees in position))
        if name is None:
            LOGGER.warning("Place names are unavailable; %s of %s are missing", len(unknown) - number + 1, len(unknown))
            break
        known[cell] = name
        if number < len(unknown):
            time.sleep(max(0.0, _SECONDS_PER_REQUEST - (time.monotonic() - started)))
    if unknown:
        _save_names(known)
    return {position: known[cell] for position, cell in cell_by_position.items() if cell in known}


def _cell(position: Position) -> str:
    """Return the key of the area around a position."""
    row, column = (round(degrees / _CELL_DEGREES) for degrees in position)
    return f"{row},{column}"


def _names_path() -> Path:
    """Return the file with all names found so far."""
    return settings_dir() / "places.json"


def _load_names() -> dict[str, str]:
    """Return the names found so far."""
    try:
        names = json.loads(_names_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return names if isinstance(names, dict) else {}


def _save_names(names: dict[str, str]) -> None:
    """Remember the names; without them, only the next lookup takes longer."""
    try:
        _names_path().parent.mkdir(parents=True, exist_ok=True)
        write_atomic(_names_path(), json.dumps(names, ensure_ascii=False, indent=0))
    except OSError:
        LOGGER.warning("Could not save the names of places", exc_info=True)
