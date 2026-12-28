"""Finds out in which city and country a position is, by asking OpenStreetMap (Nominatim)."""

from __future__ import annotations

import http.client
import json
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from ..core.i18n import current_language
from ..core.logging_config import get_logger
from ..core.models import Place
from ..core.settings import settings_dir, write_atomic
from .positions import Position

LOGGER = get_logger(__name__)

_SERVICE_URL = "https://nominatim.openstreetmap.org/reverse"
_CITY_ZOOM = "10"
_CITY_KINDS = ("city", "town", "village", "municipality")
# What a file or folder is named after: on an island, that says more than the village.
_NAME_KINDS = ("island", *_CITY_KINDS, "county", "state", "country")

# The usage policy of Nominatim allows one request per second.
_SECONDS_PER_REQUEST = 1.0
# About a hundred metres. Files that close share one request, and no exact address leaves the computer.
_REQUEST_DECIMALS = 3

_TIMEOUT_SECONDS = 4.0


class _RequestLimit:
    """Lets requests of all threads pass one after the other, at the pace the service allows."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_start = 0.0

    def wait(self) -> None:
        """Return as soon as the next request may start."""
        with self._lock:
            time.sleep(max(0.0, self._next_start - time.monotonic()))
            self._next_start = time.monotonic() + _SECONDS_PER_REQUEST


_request_limit = _RequestLimit()
# The main window and the Trip Lasso may both find places at the same time.
_file_lock = threading.Lock()


def look_up_place(position: Position) -> Place | None:
    """Return the place of a position in the language of the app, or None if the service is unavailable."""
    return look_up_places([position], lambda _current, _total: None, lambda: False).get(position)


def look_up_places(
    positions: Iterable[Position], on_progress: Callable[[int, int], None], is_cancelled: Callable[[], bool]
) -> dict[Position, Place]:
    """Return the place of each position; those that could not be looked up are missing.

    Places are remembered on disk, so a folder that is opened again needs no requests.
    """
    known = _load_places()
    key_by_position = {position: _area_key(position) for position in positions}
    found: dict[str, Place] = {}
    unknown = {key: position for position, key in key_by_position.items() if key not in known}
    for number, (key, position) in enumerate(unknown.items(), start=1):
        _request_limit.wait()
        if is_cancelled():
            break
        on_progress(number, len(unknown))
        place = _request_place(_rounded(position))
        if place is None:
            LOGGER.warning("Places are unavailable; %s of %s are missing", len(unknown) - number + 1, len(unknown))
            break
        found[key] = place
    if found:
        _remember(found)
    known |= found
    return {position: known[key] for position, key in key_by_position.items() if key in known}


def _rounded(position: Position) -> Position:
    """Return the position that stands for everything around it."""
    return Position(*(round(degrees, _REQUEST_DECIMALS) for degrees in position))


def _area_key(position: Position) -> str:
    """Return the key of the area around a position; its place has another name in each language."""
    latitude, longitude = _rounded(position)
    return f"{current_language()} {latitude:.{_REQUEST_DECIMALS}f},{longitude:.{_REQUEST_DECIMALS}f}"


def _request_place(position: Position) -> Place | None:
    """Ask the service for the place of a position."""
    params = urllib.parse.urlencode(
        {
            "format": "jsonv2",
            "lat": f"{position.latitude:.{_REQUEST_DECIMALS}f}",
            "lon": f"{position.longitude:.{_REQUEST_DECIMALS}f}",
            "zoom": _CITY_ZOOM,
            "addressdetails": "1",
            "accept-language": current_language(),
        }
    )
    request = urllib.request.Request(
        f"{_SERVICE_URL}?{params}", headers={"User-Agent": "VacationMediaProcessor/0.1 (media organizer)"}
    )
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
            answer = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, http.client.HTTPException):
        LOGGER.debug("Reverse geocode failed for %s", position, exc_info=True)
        return None
    return _place_of(answer)


def _place_of(answer: dict[str, Any]) -> Place:
    """Read an answer of the service; at sea it knows nothing, and the place stays empty."""
    address = answer.get("address", {})

    def first_of(kinds: Iterable[str]) -> str:
        return str(next(filter(None, map(address.get, kinds)), ""))

    return Place(
        name=first_of(_NAME_KINDS) or str(answer.get("name") or ""),
        city=first_of(_CITY_KINDS),
        state=first_of(("state",)),
        country=first_of(("country",)),
        country_code=first_of(("country_code",)).upper(),
    )


def _places_path() -> Path:
    """Return the file with all places found so far."""
    return settings_dir() / "known_places.json"


def _load_places() -> dict[str, Place]:
    """Return the places found so far."""
    try:
        stored = json.loads(_places_path().read_text(encoding="utf-8"))
        return {key: Place(**fields) for key, fields in stored.items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def _remember(found: dict[str, Place]) -> None:
    """Add places to the file; without them, only the next lookup takes longer."""
    with _file_lock:
        payload = {key: asdict(place) for key, place in (_load_places() | found).items()}
        try:
            _places_path().parent.mkdir(parents=True, exist_ok=True)
            write_atomic(_places_path(), json.dumps(payload, ensure_ascii=False, indent=0))
        except OSError:
            LOGGER.warning("Could not save the known places", exc_info=True)
