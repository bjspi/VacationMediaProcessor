"""What the datetime tags of one file say, and what their distances reveal.

Two values that lie exactly a timezone apart are usually local time and UTC. This module
finds such pairs; :mod:`vmp.timestamps.resolution` decides whether to believe them.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import combinations

from ..core.models import MediaKind, RawMetadata
from .candidates import TimeCandidate, TimeRole, build_time_candidates, is_utc_biased_key, iter_tag_datetimes
from .parsing import MAX_TIMEZONE_OFFSET, TIMEZONE_STEP, nearest_timezone_offset, parse_filename_datetime

# Weights for picking the most credible local/UTC pair among all datetime values.
_PAIR_SOURCE_WEIGHT = 10
_FILENAME_MATCH_BONUS = 8


@dataclass(frozen=True, slots=True)
class InferredTime:
    """Local time, UTC and offset that were deduced from how datetime values relate."""

    local_dt: datetime
    utc_dt: datetime
    offset: timedelta
    local_sources: tuple[str, ...]
    utc_sources: tuple[str, ...]
    offset_sources: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TimeEvidence:
    """Everything the datetime tags of one file say, parsed once."""

    candidates: list[TimeCandidate] = field(default_factory=list)
    inferred: InferredTime | None = None


def gather_evidence(metadata: RawMetadata, kind: MediaKind, tolerance_seconds: int) -> TimeEvidence:
    """Parse all datetime tags of a file once for resolving and checking."""
    return TimeEvidence(
        candidates=build_time_candidates(metadata, kind),
        inferred=infer_from_all_datetime_values(metadata, tolerance_seconds),
    )


def infer_from_all_datetime_values(metadata: RawMetadata, tolerance_seconds: int) -> InferredTime | None:
    """Infer local time, UTC and offset from how all datetime values relate.

    A value that carries its own offset is the best proof. Without one, two values that
    lie exactly a timezone apart are taken as local time and UTC, provided the local one
    is not just another UTC header date (such as a clip edited an hour later).
    """
    sources: dict[datetime, list[str]] = defaultdict(list)
    zoned: dict[tuple[datetime, timedelta], list[str]] = defaultdict(list)
    for key, dt, offset in iter_tag_datetimes(metadata.tags):
        sources[dt].append(key)
        if offset is not None:
            sources[dt - offset].append(key)
            zoned[dt, offset].append(key)
    filename_dt = parse_filename_datetime(metadata.source_file)

    def score(local_dt: datetime, utc_dt: datetime) -> int:
        matches_filename = filename_dt is not None and seconds_between(local_dt, filename_dt) <= tolerance_seconds
        bonus = _FILENAME_MATCH_BONUS if matches_filename else 0
        return len(sources[local_dt]) + len(sources[utc_dt]) + bonus

    zoned_pairs = [
        (score(dt, dt - offset) + len(keys) * _PAIR_SOURCE_WEIGHT, dt, dt - offset)
        for (dt, offset), keys in zoned.items()
        if is_plausible_timezone_offset(offset)
    ]
    # Both directions are possible; on a tie the later value is the local time (UTC+x).
    distant_pairs = [
        (score(local_dt, utc_dt), local_dt, utc_dt)
        for earlier, later in combinations(sorted(sources), 2)
        if is_plausible_timezone_offset(later - earlier)
        for local_dt, utc_dt in ((later, earlier), (earlier, later))
        if not all(map(is_utc_biased_key, sources[local_dt]))
    ]
    pairs = zoned_pairs or distant_pairs
    if not pairs:
        return None
    _score, local_dt, utc_dt = max(pairs, key=lambda pair: pair[0])
    offset, _drift = nearest_timezone_offset((local_dt - utc_dt).total_seconds())
    local_sources = tuple(sorted(set(sources[local_dt])))
    utc_sources = tuple(sorted(set(sources[utc_dt])))
    offset_sources = zoned.get((local_dt, offset)) or {*local_sources, *utc_sources}
    return InferredTime(local_dt, utc_dt, offset, local_sources, utc_sources, tuple(sorted(offset_sources)))


def infer_local_utc_offset_from_spread(
    candidates: Sequence[TimeCandidate],
    best_utc: TimeCandidate | None,
    tolerance_seconds: int,
) -> InferredTime | None:
    """Infer local time and UTC when the outermost values lie a timezone apart."""
    if best_utc is None or best_utc.dt is None:
        return None
    sources: dict[datetime, set[str]] = defaultdict(set)
    for candidate in candidates:
        if candidate.dt is not None and candidate.role in {TimeRole.LOCAL, TimeRole.UTC}:
            sources[candidate.dt].update(candidate.source_tags)
    local_values = {candidate.dt for candidate in candidates if candidate.role == TimeRole.LOCAL}
    oldest, newest = min(sources), max(sources)
    if not is_plausible_timezone_offset(newest - oldest):
        return None
    for local_dt, utc_dt in ((newest, oldest), (oldest, newest)):
        if local_dt in local_values and seconds_between(best_utc.dt, utc_dt) <= tolerance_seconds:
            return InferredTime(
                local_dt,
                utc_dt,
                nearest_timezone_offset((local_dt - utc_dt).total_seconds())[0],
                tuple(sorted(sources[local_dt])),
                tuple(sorted(sources[utc_dt])),
                best_utc.source_tags,
            )
    return None


def maybe_derive_offset(local_dt: datetime, utc_dt: datetime, tolerance_seconds: int) -> timedelta | None:
    """Derive a timezone offset from a local and a UTC datetime.

    The two clocks rarely agree to the second (a GPS fix can be a minute old), so the
    difference may miss a real timezone by up to the tolerance. Anything else is a
    mismatched pair, not a timezone, and must not end up in an offset tag.
    """
    offset, drift_seconds = nearest_timezone_offset((local_dt - utc_dt).total_seconds())
    if drift_seconds > tolerance_seconds or abs(offset) > MAX_TIMEZONE_OFFSET:
        return None
    return offset


def is_plausible_timezone_offset(offset: timedelta) -> bool:
    """Return True if a non-zero offset looks like a timezone offset, ignoring seconds."""
    whole_minutes = timedelta(minutes=offset // timedelta(minutes=1))
    return bool(whole_minutes) and abs(whole_minutes) <= MAX_TIMEZONE_OFFSET and not whole_minutes % TIMEZONE_STEP


def seconds_between(left: datetime, right: datetime) -> int:
    """Return absolute difference in seconds."""
    return int(abs((left - right).total_seconds()))
