"""The map tile providers the user can choose from."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from .core.models import MapSettings


@dataclass(frozen=True, slots=True)
class MapProvider:
    """One selectable raster tile provider."""

    id: str
    name: str
    url: str
    max_zoom: int
    attribution: str
    requires_api_key: bool = False


MAP_PROVIDERS: tuple[MapProvider, ...] = (
    MapProvider(
        id="osm",
        name="OpenStreetMap",
        url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
        max_zoom=19,
        attribution=('&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>'),
    ),
    MapProvider(
        id="opentopo",
        name="OpenTopoMap",
        url="https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png",
        max_zoom=17,
        attribution=(
            'Map data: &copy; <a href="https://www.openstreetmap.org/copyright">'
            "OpenStreetMap contributors</a>, SRTM | Map style: &copy; "
            '<a href="https://opentopomap.org">OpenTopoMap</a> (CC-BY-SA)'
        ),
    ),
    MapProvider(
        id="mapy",
        name="Mapy.com",
        url="https://api.mapy.com/v1/maptiles/basic/256/{z}/{x}/{y}?apikey={apikey}",
        max_zoom=20,
        attribution=(
            '&copy; <a href="https://mapy.com/">Mapy.com</a> | '
            '&copy; <a href="https://www.openstreetmap.org/copyright">'
            "OpenStreetMap contributors</a>"
        ),
        requires_api_key=True,
    ),
    MapProvider(
        id="mapy_aerial",
        name="Mapy.com Satellit",
        url="https://api.mapy.com/v1/maptiles/aerial/256/{z}/{x}/{y}?apikey={apikey}",
        max_zoom=20,
        attribution=(
            '&copy; <a href="https://mapy.com/">Mapy.com</a> | '
            '&copy; <a href="https://www.openstreetmap.org/copyright">'
            "OpenStreetMap contributors</a>"
        ),
        requires_api_key=True,
    ),
)

_PROVIDERS_BY_ID = {provider.id: provider for provider in MAP_PROVIDERS}
DEFAULT_PROVIDER = MAP_PROVIDERS[0]


def provider_by_id(provider_id: str) -> MapProvider:
    """Return a provider, or the default one for an unknown id."""
    return _PROVIDERS_BY_ID.get(provider_id, DEFAULT_PROVIDER)


def usable_provider(settings: MapSettings) -> MapProvider:
    """Return the selected provider, or the default one while its API key is missing."""
    provider = provider_by_id(settings.provider)
    return DEFAULT_PROVIDER if provider.requires_api_key and not settings.mapy_api_key else provider


def tile_layer_config(settings: MapSettings) -> dict[str, Any]:
    """Return the arguments of Leaflet's ``tileLayer`` for the selected provider.

    Leaflet replaces ``{apikey}`` in the address with the option of the same name.
    """
    provider = usable_provider(settings)
    return {
        "url": provider.url,
        "options": {
            "maxZoom": provider.max_zoom,
            "attribution": provider.attribution,
            "apikey": quote(settings.mapy_api_key, safe=""),
        },
    }
