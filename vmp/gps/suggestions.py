"""Suggests positions for files without GPS from files taken shortly before and after.

An *anchor* is a file whose position and capture time are both reliable. In order of
trust, a suggestion comes from a *cluster* (several anchors showing that nobody moved),
from two anchors of the same device, from any two anchors, or from a single close one.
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


@dataclass(frozen=True, slots=True)
class _Anchor:
    """A file whose position and capture time are both reliable."""

    path: Path
    moment: datetime
    position: Position
    device_key: str

    def describe(self, template: str) -> str:
        """Fill the name and capture time into a translated text."""
        return template.format(name=self.path.name, time=self.moment.strftime("%H:%M:%S"))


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
            return _manual(
                target,
                tr("Manuell · nur Datumsangabe") if target.date_only else tr("Manuell · keine verlässliche Uhrzeit"),
            )
        return (
            self._from_cluster(target, moment)
            or self._from_same_device(target, moment)
            or self._from_neighbours(target, moment)
        )

    def _from_cluster(self, target: GpsRepairRecord, moment: datetime) -> GpsSuggestion | None:
        """Use a stay during which the file was taken, whatever device it came from."""
        for cluster in self._clusters:
            if cluster[0].moment < moment <= cluster[-1].moment:
                before, after = _neighbours(cluster, moment)
                return self._between(target, moment, before, after, is_cluster=True)
        return None

    def _from_same_device(self, target: GpsRepairRecord, moment: datetime) -> GpsSuggestion | None:
        """Use the neighbours from the same device, whose clock and place match for sure."""
        before, after = self._device_neighbours(target, moment)
        if before is None or after is None:
            return None
        suggestion = self._between(target, moment, before, after)
        return suggestion if suggestion.position is not None else None

    def _from_neighbours(self, target: GpsRepairRecord, moment: datetime) -> GpsSuggestion:
        """Use the closest anchors of any device, or say why none of them helps."""
        before, after = _neighbours(self._anchors, moment)
        if before is None and after is None:
            return _manual(target, tr("Manuell · keine GPS-Anker"))
        if before is None or after is None:
            fallback = _manual(target, tr("Manuell · einzelner Anker zu weit entfernt"))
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

    def _between(
        self,
        target: GpsRepairRecord,
        moment: datetime,
        before: _Anchor,
        after: _Anchor,
        *,
        is_cluster: bool = False,
    ) -> GpsSuggestion:
        """Suggest the place on the way between two anchors that matches the time."""
        settings = self._settings
        gap = after.moment - before.moment
        distance = distance_km(before.position, after.position)
        speed = distance / (gap / _ONE_HOUR)
        minutes = gap / _ONE_MINUTE
        if gap > timedelta(hours=settings.review_pair_max_hours) or distance > settings.review_pair_max_distance_km:
            return _manual(target, tr("Manuell · Anker zu weit auseinander"))
        is_same_device = target.device_key != "" and before.device_key == after.device_key == target.device_key
        is_safe = is_cluster or (
            is_same_device
            and minutes <= settings.pair_safe_minutes
            and distance <= settings.pair_safe_distance_km
            and speed <= settings.pair_safe_speed_kmh
        )
        return GpsSuggestion(
            target=target,
            status=GpsSuggestionStatus.SAFE if is_safe else GpsSuggestionStatus.REVIEW,
            method=GpsSuggestionMethod.CLUSTER_SUPPORTED if is_cluster else GpsSuggestionMethod.INTERPOLATED,
            position=interpolate_position(before.position, after.position, (moment - before.moment) / gap),
            anchor_paths=(before.path, after.path),
            summary=tr("{label} · {minutes:.0f} min · {distance:.1f} km{cluster}").format(
                label=_safety_label(is_safe),
                minutes=minutes,
                distance=distance,
                cluster=tr(" · Standortcluster") if is_cluster else "",
            ),
            details=(
                before.describe(tr("Vorher: {name} ({time})")),
                after.describe(tr("Nachher: {name} ({time})")),
                tr("Mittlere Bewegung: {speed:.1f} km/h").format(speed=speed),
                _device_text(is_same_device),
            ),
        )

    def _beside_closest(
        self, target: GpsRepairRecord, moment: datetime, neighbours: _Neighbours
    ) -> GpsSuggestion | None:
        """Suggest the place of the closest neighbour, unless too much time lies between."""
        by_distance = {abs(moment - anchor.moment): anchor for anchor in neighbours if anchor is not None}
        if not by_distance or min(by_distance) > timedelta(minutes=self._settings.review_single_max_minutes):
            return None
        anchor = by_distance[min(by_distance)]
        minutes = min(by_distance) / _ONE_MINUTE
        is_same_device = target.device_key != "" and anchor.device_key == target.device_key
        is_safe = is_same_device and minutes <= self._settings.single_safe_minutes
        return GpsSuggestion(
            target=target,
            status=GpsSuggestionStatus.SAFE if is_safe else GpsSuggestionStatus.REVIEW,
            method=GpsSuggestionMethod.SINGLE_ANCHOR,
            position=anchor.position,
            anchor_paths=(anchor.path,),
            summary=tr("{label} · ein Anker · {minutes:.1f} min").format(label=_safety_label(is_safe), minutes=minutes),
            details=(anchor.describe(tr("Anker: {name} ({time})")), _device_text(is_same_device)),
        )


def _manual(target: GpsRepairRecord, summary: str) -> GpsSuggestion:
    """Return the reason why a file has to be placed by hand."""
    return GpsSuggestion(target=target, status=GpsSuggestionStatus.MANUAL, summary=summary)


def _safety_label(is_safe: bool) -> str:
    """Return the first word of a suggestion's summary."""
    return tr("Sicher") if is_safe else tr("Prüfen")


def _device_text(is_same_device: bool) -> str:
    """Say whether the anchors come from the target's own device."""
    return tr("Gerät: {state}").format(state=tr("gleich") if is_same_device else tr("übergreifend"))
