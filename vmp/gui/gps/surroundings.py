"""Chooses which other files help to judge the position of the active one."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta

from ...gps.records import GpsRepairRecord, GpsSuggestion
from ...gps.suggestions import surrounding_anchors

_ANCHORS_PER_SIDE = 2
_NEIGHBOURS_PER_SIDE = 2
# What was taken the evening before says nothing about the place, unless the reason refers to it.
_NEARBY = timedelta(hours=4)


def located_surroundings(records: Sequence[GpsRepairRecord], suggestion: GpsSuggestion) -> list[GpsRepairRecord]:
    """Return the files with a position to compare the target with, in chronological order.

    These are the closest ones and all that the reason refers to; those may be much older
    or come from another device.
    """
    target = suggestion.target
    closest = surrounding_anchors(records, target, _ANCHORS_PER_SIDE)
    shown = {record.path for record in closest if _is_nearby(record, target)}.union(suggestion.named_paths)
    dated = [record for record in records if record.path in shown and record.local_dt is not None]
    return sorted(dated, key=lambda record: record.local_dt)


def neighbours(
    records: Sequence[GpsRepairRecord], suggestion: GpsSuggestion
) -> tuple[list[GpsRepairRecord], list[GpsRepairRecord]]:
    """Return the files to show before and after the target, each in chronological order.

    On either side, one of them has a position if there is any. The other one is simply the
    closest, so that a series stays recognisable even if none of its pictures has a position.
    """
    target = suggestion.target
    if target.local_dt is None or target.date_only:
        return [], []
    without_position = [
        record
        for record in records
        if record.position is None and record.path != target.path and _has_time(record) and _is_nearby(record, target)
    ]
    candidates = [*filter(_has_time, located_surroundings(records, suggestion)), *without_position]
    before = [record for record in candidates if record.local_dt <= target.local_dt]
    after = [record for record in candidates if record.local_dt > target.local_dt]
    return _most_helpful(before, suggestion), _most_helpful(after, suggestion)


def _most_helpful(candidates: Sequence[GpsRepairRecord], suggestion: GpsSuggestion) -> list[GpsRepairRecord]:
    """Return the files of one side that are worth a card."""
    by_distance = sorted(candidates, key=lambda record: abs(record.local_dt - suggestion.target.local_dt))
    located = [record for record in by_distance if record.position is not None]
    named = [record for record in located if record.path in suggestion.named_paths]
    first = (named or located)[:1]
    others = [record for record in by_distance if record not in first]
    return sorted([*first, *others][:_NEIGHBOURS_PER_SIDE], key=lambda record: record.local_dt)


def _has_time(record: GpsRepairRecord) -> bool:
    """Return whether the time of day is known."""
    return record.local_dt is not None and not record.date_only


def _is_nearby(record: GpsRepairRecord, target: GpsRepairRecord) -> bool:
    """Return whether two files were taken shortly after each other, or whether that is unknown."""
    if record.local_dt is None or not _has_time(target):
        return True
    return abs(record.local_dt - target.local_dt) <= _NEARBY
