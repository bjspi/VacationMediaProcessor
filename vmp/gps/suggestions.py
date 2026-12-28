"""Suggests positions for files without GPS from files taken shortly before and after.

An *anchor* is a file whose position and capture time are both reliable. In order of
trust, a suggestion comes from a *cluster* (several anchors showing that nobody moved),
from two anchors of the same device or one that is only seconds away, from any two anchors,
or from a single close one.
"""

from __future__ import annotations

from bisect import bisect_left, insort
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise, product
from pathlib import Path
from statistics import median

from ..core.i18n import tr
from ..core.models import GpsRepairSettings
from .positions import Position, distance_km, interpolate_position
from .records import GpsRepairRecord, GpsSuggestion, GpsSuggestionMethod, GpsSuggestionStatus

_METRES_PER_KM = 1000
_ONE_MINUTE = timedelta(minutes=1)
_ONE_HOUR = timedelta(hours=1)
# Up to here, the smaller unit says more: 90 s instead of 2 min.
_TWO_MINUTES = timedelta(minutes=2)
_TWO_HOURS = timedelta(hours=2)
_TWO_DAYS = timedelta(days=2)


@dataclass(frozen=True, slots=True)
class _Anchor:
    """A file whose position and capture time are both reliable."""

    path: Path
    moment: datetime
    position: Position
    device_key: str


# Anchors in chronological order.
_Anchors = Sequence[_Anchor]
# The last anchor before a moment and the first one after it.
_Neighbours = tuple[_Anchor | None, _Anchor | None]


def build_gps_suggestions(records: Sequence[GpsRepairRecord], settings: GpsRepairSettings) -> list[GpsSuggestion]:
    """Return a suggestion for every file without a position, in chronological order."""
    suggester = _Suggester(_reliable_anchors(records), settings)
    # Files without any date go last, by name.
    targets = sorted(
        (record for record in records if record.position is None),
        key=lambda record: (record.local_dt is None, record.local_dt or record.path),
    )
    return [suggester.suggest(target) for target in targets]


def surrounding_anchors(
    records: Sequence[GpsRepairRecord], target: GpsRepairRecord, count_each_side: int
) -> list[GpsRepairRecord]:
    """Return the files with a position to show around a target on the map.

    A target without a time of day gets everything from its day, one without any date
    gets everything there is.
    """
    dated = [(record.local_dt, record) for record in records if record.position is not None and record.local_dt]
    dated.sort(key=lambda pair: pair[0])
    anchors = [record for _moment, record in dated]
    if target.local_dt is None:
        return anchors
    if target.date_only:
        day = target.local_dt.date()
        return [record for moment, record in dated if moment.date() == day] or anchors
    index = bisect_left(dated, target.local_dt, key=lambda pair: pair[0])
    return anchors[max(0, index - count_each_side) : index + count_each_side]


def _reliable_anchors(records: Sequence[GpsRepairRecord]) -> list[_Anchor]:
    """Return the files positions can be derived from, in chronological order."""
    anchors = [
        _Anchor(record.path, record.reliable_time, record.position, record.device_key)
        for record in records
        if record.position is not None and record.reliable_time is not None
    ]
    return sorted(anchors, key=lambda anchor: anchor.moment)


def _neighbours(anchors: _Anchors, moment: datetime) -> _Neighbours:
    """Return the last anchor before a moment and the first one at or after it."""
    index = bisect_left(anchors, moment, key=lambda anchor: anchor.moment)
    before = anchors[index - 1] if index > 0 else None
    after = anchors[index] if index < len(anchors) else None
    return before, after


class _Stay:
    """Anchors taken around one common centre.

    All anchors are measured against the centre. Comparing neighbours only would let a
    slow walk pass as one place. The coordinates are kept sorted, so that centre and
    extent need no new calculation for each of the many thousand anchors of a scan.
    """

    def __init__(self, first: _Anchor, settings: GpsRepairSettings) -> None:
        self.anchors = [first]
        self._max_gap = timedelta(minutes=settings.cluster_max_gap_minutes)
        self._radius_km = settings.cluster_radius_m / _METRES_PER_KM
        self._latitudes = [first.position.latitude]
        self._longitudes = [first.position.longitude]

    def try_to_add(self, anchor: _Anchor) -> bool:
        """Add the next anchor. A stay that rejects one is over and must not be continued."""
        if anchor.moment - self.anchors[-1].moment > self._max_gap:
            return False
        insort(self._latitudes, anchor.position.latitude)
        insort(self._longitudes, anchor.position.longitude)
        if not self._is_within_radius(anchor):
            return False
        self.anchors.append(anchor)
        return True

    def _is_within_radius(self, newest: _Anchor) -> bool:
        """Return whether every anchor is close enough to the centre."""
        center = Position(median(self._latitudes), median(self._longitudes))
        # No anchor lies farther out than the corners of the box around all of them.
        corners = product((self._latitudes[0], self._latitudes[-1]), (self._longitudes[0], self._longitudes[-1]))
        if all(distance_km(center, Position(*corner)) <= self._radius_km for corner in corners):
            return True
        return all(distance_km(center, anchor.position) <= self._radius_km for anchor in (newest, *self.anchors))


def _find_clusters(anchors: _Anchors, settings: GpsRepairSettings) -> list[_Anchors]:
    """Return the stays that are long and well documented enough to rely on."""
    min_duration = timedelta(minutes=settings.cluster_min_span_minutes)
    return [
        stay.anchors
        for stay in _find_stays(anchors, settings)
        if len(stay.anchors) >= settings.cluster_min_anchors
        and stay.anchors[-1].moment - stay.anchors[0].moment >= min_duration
    ]


def _find_stays(anchors: _Anchors, settings: GpsRepairSettings) -> Iterator[_Stay]:
    """Split the anchors wherever somebody moved on or a long gap begins."""
    if not anchors:
        return
    stay = _Stay(anchors[0], settings)
    for previous, anchor in pairwise(anchors):
        if stay.try_to_add(anchor):
            continue
        yield stay
        # The last anchor of one stay may also be the first one of the next.
        stay = _Stay(previous, settings)
        if not stay.try_to_add(anchor):
            stay = _Stay(anchor, settings)
    yield stay


class _Suggester:
    """Suggests positions from the anchors of one scan."""

    def __init__(self, anchors: list[_Anchor], settings: GpsRepairSettings) -> None:
        self._settings = settings
        self._anchors = anchors
        self._clusters = _find_clusters(anchors, settings)
        self._by_device: dict[str, list[_Anchor]] = defaultdict(list)
        for anchor in anchors:
            self._by_device[anchor.device_key].append(anchor)

    def suggest(self, target: GpsRepairRecord) -> GpsSuggestion:
        """Return the most trustworthy suggestion for one file."""
        moment = target.reliable_time
        if moment is None:
            return _without_time(target)
        return (
            self._from_cluster(target, moment)
            or self._from_same_device(target, moment)
            or self._from_neighbours(target, moment)
        )

    def _from_cluster(self, target: GpsRepairRecord, moment: datetime) -> GpsSuggestion | None:
        """Use a stay during which the file was taken, whatever device it came from."""
        for cluster in self._clusters:
            if cluster[0].moment < moment <= cluster[-1].moment:
                return _during_stay(target, moment, cluster)
        return None

    def _from_same_device(self, target: GpsRepairRecord, moment: datetime) -> GpsSuggestion | None:
        """Use the neighbours from the same device, whose clock and place match for sure."""
        before, after = self._device_neighbours(target, moment)
        if before is None or after is None:
            return None
        on_the_way = self._between(target, moment, before, after)
        if on_the_way.status == GpsSuggestionStatus.REVIEW and not self._is_too_fast(before, after):
            # Seconds after a picture, it does not matter how long the next one takes to follow.
            beside = self._beside_closest(target, moment, (before, after))
            if beside is not None and beside.status == GpsSuggestionStatus.SAFE:
                return beside
        return on_the_way if on_the_way.position is not None else None

    def _from_neighbours(self, target: GpsRepairRecord, moment: datetime) -> GpsSuggestion:
        """Use the closest anchors of any device, or say why none of them helps."""
        before, after = _neighbours(self._anchors, moment)
        if before is None and after is None:
            return _manual(
                target,
                tr("Manuell · keine GPS-Anker"),
                tr("Keine andere Datei hat Position und Uhrzeit. Setze den Pin auf der Karte."),
            )
        if before is None or after is None:
            fallback = _manual(
                target,
                tr("Manuell · einzelner Anker zu weit entfernt"),
                tr("Die nächste Aufnahme mit Position ist zeitlich zu weit entfernt. Setze den Pin auf der Karte."),
                (before, after),
            )
        else:
            fallback = self._between(target, moment, before, after)
        if fallback.position is not None:
            return fallback
        # A close anchor is worth something even if the one on the other side is far away.
        return (
            self._beside_closest(target, moment, self._device_neighbours(target, moment))
            or self._beside_closest(target, moment, (before, after))
            or fallback
        )

    def _device_neighbours(self, target: GpsRepairRecord, moment: datetime) -> _Neighbours:
        """Return the neighbours from the target's own device, if that is known."""
        if not target.device_key:
            return None, None
        return _neighbours(self._by_device.get(target.device_key, []), moment)

    def _is_too_fast(self, before: _Anchor, after: _Anchor) -> bool:
        """Return whether somebody was driving, so that even seconds can mean a different place."""
        return _speed_kmh(before, after) > self._settings.pair_safe_speed_kmh

    def _between(self, target: GpsRepairRecord, moment: datetime, before: _Anchor, after: _Anchor) -> GpsSuggestion:
        """Suggest the place on the way between two anchors that matches the time."""
        settings = self._settings
        gap = after.moment - before.moment
        distance = distance_km(before.position, after.position)
        if gap > timedelta(hours=settings.review_pair_max_hours) or distance > settings.review_pair_max_distance_km:
            return _manual(
                target,
                tr("Manuell · Anker zu weit auseinander"),
                tr(
                    "Die nächsten Aufnahmen mit Position liegen zu weit auseinander ({duration}, {distance}). "
                    "Setze den Pin auf der Karte."
                ).format(duration=duration_text(gap), distance=distance_text(distance)),
                (before, after),
            )
        doubts = self._doubts_about_pair(target, before, after)
        reason = tr(
            "Entstanden zwischen zwei Aufnahmen mit Position, die {distance} und {duration} auseinanderliegen. "
            "Vorgeschlagen ist der Punkt dazwischen, der zur Uhrzeit passt."
        )
        return GpsSuggestion(
            target=target,
            status=GpsSuggestionStatus.REVIEW if doubts else GpsSuggestionStatus.SAFE,
            method=GpsSuggestionMethod.INTERPOLATED,
            position=_position_at(moment, before, after),
            anchor_paths=(before.path, after.path),
            summary=_pair_summary(not doubts, gap, distance),
            reason=reason.format(distance=distance_text(distance), duration=duration_text(gap)),
            doubts=doubts,
        )

    def _doubts_about_pair(self, target: GpsRepairRecord, before: _Anchor, after: _Anchor) -> tuple[str, ...]:
        """Name every limit that two anchors exceed."""
        settings = self._settings
        checks = (
            (not _is_same_device(target, before, after), tr("anderes Gerät, dessen Uhr abweichen kann")),
            (
                after.moment - before.moment > timedelta(minutes=settings.pair_safe_minutes),
                tr("mehr als {limit} min dazwischen").format(limit=settings.pair_safe_minutes),
            ),
            (
                distance_km(before.position, after.position) > settings.pair_safe_distance_km,
                tr("mehr als {limit:g} km dazwischen").format(limit=settings.pair_safe_distance_km),
            ),
            (
                self._is_too_fast(before, after),
                tr("schneller als {limit:g} km/h unterwegs").format(limit=settings.pair_safe_speed_kmh),
            ),
        )
        return tuple(text for applies, text in checks if applies)

    def _beside_closest(
        self, target: GpsRepairRecord, moment: datetime, neighbours: _Neighbours
    ) -> GpsSuggestion | None:
        """Suggest the place of the closest neighbour, unless too much time lies between."""
        by_gap = sorted((anchor for anchor in neighbours if anchor), key=lambda anchor: abs(moment - anchor.moment))
        if not by_gap:
            return None
        anchor, *others = by_gap
        gap = abs(moment - anchor.moment)
        if gap > timedelta(minutes=self._settings.review_single_max_minutes):
            return None
        doubts = self._doubts_about_single(target, anchor, gap)
        supporting = [other for other in others if self._is_same_place(anchor, other)]
        return GpsSuggestion(
            target=target,
            status=GpsSuggestionStatus.REVIEW if doubts else GpsSuggestionStatus.SAFE,
            method=GpsSuggestionMethod.SINGLE_ANCHOR,
            position=anchor.position,
            anchor_paths=(anchor.path,),
            supporting_paths=tuple(other.path for other in supporting),
            summary=tr("{label} · ein Anker · {minutes:.1f} min").format(
                label=_safety_label(not doubts), minutes=gap / _ONE_MINUTE
            ),
            reason=" ".join(
                (
                    _single_reason(target, anchor, moment),
                    *(_same_place_reason(anchor, other, moment) for other in supporting),
                )
            ),
            doubts=doubts,
        )

    def _doubts_about_single(self, target: GpsRepairRecord, anchor: _Anchor, gap: timedelta) -> tuple[str, ...]:
        """Name every limit that a single anchor exceeds."""
        limit = self._settings.single_safe_minutes
        checks = (
            (not _is_same_device(target, anchor), tr("anderes Gerät, dessen Uhr abweichen kann")),
            (gap > timedelta(minutes=limit), tr("mehr als {limit} min Abstand").format(limit=limit)),
        )
        return tuple(text for applies, text in checks if applies)

    def _is_same_place(self, anchor: _Anchor, other: _Anchor) -> bool:
        """Return whether two anchors are so close to each other that they could belong to one stay."""
        return distance_km(anchor.position, other.position) * _METRES_PER_KM <= self._settings.cluster_radius_m


def duration_text(duration: timedelta) -> str:
    """Return a length of time in its largest unit, such as ``50 s`` or ``15 h``."""
    seconds = abs(duration).total_seconds()
    if seconds < _TWO_MINUTES.total_seconds():
        return f"{seconds:.0f} s"
    if seconds < _TWO_HOURS.total_seconds():
        return f"{abs(duration) / _ONE_MINUTE:.0f} min"
    if seconds < _TWO_DAYS.total_seconds():
        return f"{abs(duration) / _ONE_HOUR:.0f} h"
    return tr("{days} Tage").format(days=abs(duration).days)


def time_from(moment: datetime, other: datetime) -> str:
    """Say how long before or after ``moment`` something else was taken."""
    template = tr("{duration} davor") if other <= moment else tr("{duration} danach")
    return template.format(duration=duration_text(other - moment))


def distance_text(kilometres: float) -> str:
    """Return a distance in metres or kilometres."""
    metres = kilometres * _METRES_PER_KM
    return f"{metres:.0f} m" if metres < _METRES_PER_KM else f"{kilometres:.1f} km"


def _speed_kmh(before: _Anchor, after: _Anchor) -> float:
    """Return how fast somebody moved between two anchors on average."""
    return distance_km(before.position, after.position) / ((after.moment - before.moment) / _ONE_HOUR)


def _position_at(moment: datetime, before: _Anchor, after: _Anchor) -> Position:
    """Return the point on the way between two anchors that matches the time."""
    fraction = (moment - before.moment) / (after.moment - before.moment)
    return interpolate_position(before.position, after.position, fraction)


def _is_same_device(target: GpsRepairRecord, *anchors: _Anchor) -> bool:
    """Return whether all anchors come from the target's own device."""
    return target.device_key != "" and all(anchor.device_key == target.device_key for anchor in anchors)


def _pair_summary(is_safe: bool, gap: timedelta, distance: float, suffix: str = "") -> str:
    """Return rating, time and distance between two anchors in short."""
    return tr("{label} · {minutes:.0f} min · {distance:.1f} km{cluster}").format(
        label=_safety_label(is_safe), minutes=gap / _ONE_MINUTE, distance=distance, cluster=suffix
    )


def _single_reason(target: GpsRepairRecord, anchor: _Anchor, moment: datetime) -> str:
    """Say which file the place of a single anchor comes from."""
    if _is_same_device(target, anchor):
        template = tr("Dasselbe Gerät hat {when} an diesem Ort eine Aufnahme mit Position gemacht.")
    else:
        template = tr("Ein anderes Gerät hat {when} an diesem Ort eine Aufnahme mit Position gemacht.")
    return template.format(when=time_from(moment, anchor.moment))


def _same_place_reason(anchor: _Anchor, other: _Anchor, moment: datetime) -> str:
    """Point out that the neighbour on the other side was taken at the same place, however long ago."""
    return tr("Auch die Aufnahme {when} entstand dort ({distance} entfernt).").format(
        when=time_from(moment, other.moment), distance=distance_text(distance_km(anchor.position, other.position))
    )


def _during_stay(target: GpsRepairRecord, moment: datetime, stay: _Anchors) -> GpsSuggestion:
    """Suggest the place of a stay during which the file was taken."""
    before, after = _neighbours(stay, moment)
    assert before is not None and after is not None
    distance = distance_km(before.position, after.position)
    reason = tr("Davor und danach entstanden am selben Ort {count} Aufnahmen mit Position, verteilt über {duration}.")
    return GpsSuggestion(
        target=target,
        status=GpsSuggestionStatus.SAFE,
        method=GpsSuggestionMethod.CLUSTER_SUPPORTED,
        position=_position_at(moment, before, after),
        anchor_paths=(before.path, after.path),
        summary=_pair_summary(True, after.moment - before.moment, distance, tr(" · Standortcluster")),
        reason=reason.format(count=len(stay), duration=duration_text(stay[-1].moment - stay[0].moment)),
    )


def _without_time(target: GpsRepairRecord) -> GpsSuggestion:
    """Return why a file without a usable time of day cannot be compared with others."""
    if target.date_only:
        summary = tr("Manuell · nur Datumsangabe")
        reason = tr("Von dieser Datei ist nur der Tag bekannt, nicht die Uhrzeit. Setze den Pin auf der Karte.")
    else:
        summary = tr("Manuell · keine verlässliche Uhrzeit")
        reason = tr("Diese Datei hat keine verlässliche Uhrzeit. Setze den Pin auf der Karte.")
    return _manual(target, summary, reason)


def _manual(
    target: GpsRepairRecord, summary: str, reason: str, neighbours: _Neighbours = (None, None)
) -> GpsSuggestion:
    """Return the reason why a file has to be placed by hand, and the neighbours that do not help."""
    return GpsSuggestion(
        target=target,
        status=GpsSuggestionStatus.MANUAL,
        supporting_paths=tuple(anchor.path for anchor in neighbours if anchor),
        summary=summary,
        reason=reason,
    )


def _safety_label(is_safe: bool) -> str:
    """Return the first word of a suggestion's summary."""
    return tr("Sicher") if is_safe else tr("Prüfen")
