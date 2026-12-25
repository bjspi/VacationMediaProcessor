"""Pure spatial + temporal selection logic for the Trip Lasso feature.

No Qt imports. The GUI builds lightweight :class:`TripRecord` values from the scan
results and turns them into a :class:`TripSelection` in one of three ways:

* :func:`select_by_polygon` — files with GPS inside the drawn polygon form the
  *anchors*; their capture times define a window of whole days, and files without GPS
  from that window are included as well (time bridging).
* :func:`select_by_date_range` — everything from a period, regardless of GPS.
* :func:`select_by_days` — everything from single days, regardless of GPS.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path
from statistics import fmean

from ...core.i18n import tr
from ...gps.positions import Position

# Corners in drawing order; the last one connects to the first.
Polygon = Sequence[Position]
_MIN_CORNERS = 3

# First and last moment, both included.
TimeWindow = tuple[datetime, datetime]


@dataclass(frozen=True, slots=True)
class TripRecord:
    """One selectable media file, reduced to what selection needs."""

    path: Path
    position: Position | None
    local_dt: datetime | None
    has_corrected_time: bool = False  # not written to the file yet


@dataclass(frozen=True, slots=True)
class TripSelection:
    """Result of a spatial or temporal selection pass."""

    included: list[TripRecord] = field(default_factory=list)
    # Files from the first or last day, which may belong to the time before or after.
    edge_day: set[Path] = field(default_factory=set)
    window: TimeWindow | None = None
    # Files that cannot be judged at all. Shown for review rather than silently dropped.
    unplaceable: list[TripRecord] = field(default_factory=list)


@dataclass(slots=True)
class DayBucket:
    """Aggregated media count for one capture day in histogram mode."""

    day: date
    total: int = 0
    gps_count: int = 0


def point_in_polygon(position: Position, polygon: Polygon) -> bool:
    """Return True if a position lies inside a polygon.

    Counts how many edges a ray to the east crosses: an odd number means inside.
    Polygons across the dateline or the poles are not supported.
    """
    if len(polygon) < _MIN_CORNERS:
        return False
    corners = zip(polygon, [*polygon[1:], polygon[0]], strict=True)
    return sum(_ray_crosses_edge(position, start, end) for start, end in corners) % 2 == 1


def _ray_crosses_edge(position: Position, start: Position, end: Position) -> bool:
    """Return True if the ray from a position to the east crosses an edge."""
    if (start.latitude > position.latitude) == (end.latitude > position.latitude):
        return False
    share = (position.latitude - start.latitude) / (end.latitude - start.latitude)
    return position.longitude < start.longitude + share * (end.longitude - start.longitude)


def select_by_polygon(records: Iterable[TripRecord], polygon: Polygon) -> TripSelection:
    """Select a trip from a map polygon plus automatic time bridging.

    Files with GPS outside the polygon stay excluded even when their time matches: they
    were taken somewhere else.
    """
    records = list(records)
    unplaceable = [record for record in records if record.position is None and record.local_dt is None]
    anchors = [record for record in records if record.position and point_in_polygon(record.position, polygon)]
    days = [record.local_dt.date() for record in anchors if record.local_dt is not None]
    if not days:
        # Without any capture time there is no window to bridge other files into.
        return TripSelection(included=sorted(anchors, key=_chronological), unplaceable=unplaceable)
    window = whole_days(min(days), max(days))
    bridged = [record for record in records if record.position is None and _is_within(record.local_dt, window)]
    return _selection([*anchors, *bridged], window, unplaceable)


def select_by_date_range(records: Iterable[TripRecord], first: date, last: date) -> TripSelection:
    """Select everything from the first to the last day."""
    window = whole_days(first, last)
    return _select_dated(records, window, lambda moment: _is_within(moment, window))


def select_by_days(records: Iterable[TripRecord], days: set[date]) -> TripSelection:
    """Select everything captured on the given days."""
    window = whole_days(min(days), max(days)) if days else None
    return _select_dated(records, window, lambda moment: moment.date() in days)


def _select_dated(
    records: Iterable[TripRecord], window: TimeWindow | None, is_wanted: Callable[[datetime], bool]
) -> TripSelection:
    """Select files by capture time alone."""
    records = list(records)
    return _selection(
        [record for record in records if record.local_dt is not None and is_wanted(record.local_dt)],
        window,
        [record for record in records if record.local_dt is None],
    )


def _selection(included: list[TripRecord], window: TimeWindow | None, unplaceable: list[TripRecord]) -> TripSelection:
    """Sort the chosen files and mark those from the first and last day."""
    edge_days = {moment.date() for moment in window or ()}
    return TripSelection(
        included=sorted(included, key=_chronological),
        edge_day={record.path for record in included if record.local_dt and record.local_dt.date() in edge_days},
        window=window,
        unplaceable=unplaceable,
    )


def whole_days(first: date, last: date) -> TimeWindow:
    """Return the period from the start of one day to the end of another."""
    return datetime.combine(first, time.min), datetime.combine(last, time.max)


def _is_within(moment: datetime | None, window: TimeWindow) -> bool:
    """Return True if a capture time is known and falls inside a period."""
    return moment is not None and window[0] <= moment <= window[1]


def _chronological(record: TripRecord) -> tuple[bool, datetime | Path]:
    """Sort key: by capture time, files without one last by name."""
    return record.local_dt is None, record.local_dt or record.path


def build_day_buckets(records: Iterable[TripRecord]) -> list[DayBucket]:
    """Return one sorted histogram bucket per day with at least one dated record."""
    buckets: dict[date, DayBucket] = {}
    for record in records:
        if record.local_dt is None:
            continue
        day = record.local_dt.date()
        bucket = buckets.setdefault(day, DayBucket(day))
        bucket.total += 1
        bucket.gps_count += record.position is not None
    return [buckets[day] for day in sorted(buckets)]


def centroid_of(records: Iterable[TripRecord]) -> Position | None:
    """Return the mean position of the files that have one, or None."""
    positions = [record.position for record in records if record.position is not None]
    if not positions:
        return None
    return Position(
        fmean(position.latitude for position in positions),
        fmean(position.longitude for position in positions),
    )


def default_folder_name(window: TimeWindow | None) -> str:
    """Return a date-based folder name for a selection."""
    if window is None:
        return tr("Auswahl")
    first, last = (moment.date().isoformat() for moment in window)
    return first if first == last else f"{first}_{last}"
