"""Measures how far suggested positions are from the truth.

Files whose position is known have to do without it, one after the other and several in a
row, as if the phone had no reception for a while. Whatever counts as safe is chosen without
a look at it, so it must lead to the right place for every collection, not just on average.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import median

from vmp.core.discovery import discover_media
from vmp.core.models import AppSettings, GpsRepairSettings
from vmp.gps.positions import distance_km
from vmp.gps.records import GpsRepairRecord, GpsSuggestionStatus, record_from_result
from vmp.gps.suggestions import build_gps_suggestions
from vmp.pipeline import scan_files

_HIDDEN_IN_A_ROW = (1, 3, 6)
# What the app itself regards as one place.
_SAME_PLACE_M = GpsRepairSettings().cluster_radius_m
_METRES_PER_KM = 1000


@dataclass(frozen=True, slots=True)
class Deviation:
    """How far the suggestion for a file is from its real position."""

    name: str
    status: GpsSuggestionStatus
    metres: float
    summary: str

    @property
    def is_mistake(self) -> bool:
        """Return whether a wrong position would be written without anybody looking at it."""
        return self.status == GpsSuggestionStatus.SAFE and self.metres > _SAME_PLACE_M


def read_records(folder: Path) -> list[GpsRepairRecord]:
    """Scan a folder as the app does."""
    return [record_from_result(plan.analysis) for plan in scan_files(discover_media(folder), AppSettings())]


def deviations(records: Sequence[GpsRepairRecord]) -> list[Deviation]:
    """Hide known positions and compare what is suggested instead."""
    known = sorted((record for record in records if record.position and record.reliable_time), key=_capture_time)
    found = []
    for count in _HIDDEN_IN_A_ROW:
        for start in range(len(known) - count + 1):
            found += _deviations_without(records, {record.path: record for record in known[start : start + count]})
    return found


def _capture_time(record: GpsRepairRecord) -> float:
    """Return a value to sort files by."""
    assert record.local_dt is not None
    return record.local_dt.timestamp()


def _deviations_without(records: Sequence[GpsRepairRecord], hidden: dict[Path, GpsRepairRecord]) -> Iterator[Deviation]:
    """Compare the suggestions for some files with the positions they really have."""
    remaining = [replace(record, position=None) if record.path in hidden else record for record in records]
    for suggestion in build_gps_suggestions(remaining, GpsRepairSettings()):
        path = suggestion.target.path
        if path in hidden and suggestion.position is not None:
            metres = distance_km(hidden[path].position, suggestion.position) * _METRES_PER_KM
            yield Deviation(path.name, suggestion.status, metres, suggestion.summary)


def summary(found: Sequence[Deviation]) -> str:
    """Return how many suggestions there are of each rating, and how good they are."""
    parts = []
    for status in (GpsSuggestionStatus.SAFE, GpsSuggestionStatus.REVIEW):
        metres = [deviation.metres for deviation in found if deviation.status == status]
        if metres:
            parts.append(f"{len(metres)} {status}, median {median(metres):.0f} m, worst {max(metres):.0f} m")
    return "; ".join(parts) or "nothing to compare"


def mistakes(found: Sequence[Deviation]) -> list[str]:
    """Return every file that would get a wrong position without being asked about."""
    return sorted({f"{each.name}: {each.metres:.0f} m off, but '{each.summary}'" for each in found if each.is_mistake})
