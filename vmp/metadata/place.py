"""The city and country a file was taken in, as text for programs that do not read positions.

The tags are those of the IPTC standard for photos, which all brands share. What is already
in a file stays, because somebody may have entered it by hand.
"""

from __future__ import annotations

from typing import Any

from ..core.models import AnalysisResult, ApplyMode, MetadataSettings, Place, PlanStatus

CITY_TAG = "XMP-photoshop:City"
STATE_TAG = "XMP-photoshop:State"
COUNTRY_TAG = "XMP-photoshop:Country"
COUNTRY_CODE_TAG = "XMP-iptcCore:CountryCode"
# Older programs only fill in these.
_OLD_CITY_TAG = "IPTC:City"
_OLD_STATE_TAG = "IPTC:Province-State"
_OLD_COUNTRY_TAG = "IPTC:Country-PrimaryLocationName"
_OLD_COUNTRY_CODE_TAG = "IPTC:Country-PrimaryLocationCode"
OLD_PLACE_TAGS = (_OLD_CITY_TAG, _OLD_STATE_TAG, _OLD_COUNTRY_TAG, _OLD_COUNTRY_CODE_TAG)


def stored_place(tags: dict[str, Any]) -> Place | None:
    """Return the place a file names itself, or None."""

    def first_text(*names: str) -> str:
        return next(filter(None, (str(tags.get(name, "")).strip() for name in names)), "")

    city = first_text(CITY_TAG, _OLD_CITY_TAG)
    place = Place(
        name=city,
        city=city,
        state=first_text(STATE_TAG, _OLD_STATE_TAG),
        country=first_text(COUNTRY_TAG, _OLD_COUNTRY_TAG),
        country_code=first_text(COUNTRY_CODE_TAG, _OLD_COUNTRY_CODE_TAG),
    )
    return place if place != Place() else None


def may_write_place(result: AnalysisResult, settings: MetadataSettings) -> bool:
    """Return whether a run writes the place of this file once it is known."""
    is_wanted = settings.write_place and settings.apply_mode == ApplyMode.FULL_NORMALIZE
    return is_wanted and result.status != PlanStatus.SKIP and stored_place(result.metadata.tags) is None


def place_to_write(result: AnalysisResult, settings: MetadataSettings) -> Place | None:
    """Return the place a run writes into this file, or None."""
    is_known = result.place is not None and bool(place_tags(result.place))
    return result.place if is_known and may_write_place(result, settings) else None


def place_tags(place: Place) -> dict[str, str]:
    """Return a place as tags, without what is unknown."""
    tags = {
        CITY_TAG: place.city,
        STATE_TAG: place.state,
        COUNTRY_TAG: place.country,
        COUNTRY_CODE_TAG: place.country_code,
    }
    return {tag: text for tag, text in tags.items() if text}
