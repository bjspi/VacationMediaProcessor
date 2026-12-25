"""Timestamp candidate extraction: tag classification and candidate building."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Any

from ..core.models import FILENAME_SOURCE, MediaKind, RawMetadata
from .note import says_zone_is_unknown
from .parsing import (
    get_first_str,
    parse_filename_date_only,
    parse_filename_datetime,
    parse_gps_datetime,
    parse_offset,
    parse_tag_datetime,
)


class TimeRole(str, Enum):
    """Semantic role of a timestamp candidate."""

    LOCAL = "local"
    UTC = "utc"
    OFFSET = "offset"
    DATE_ONLY = "date_only"


@dataclass(slots=True)
class TimeCandidate:
    """Candidate datetime or offset extracted from metadata."""

    label: str
    role: TimeRole
    dt: datetime | None
    offset: timedelta | None
    source_tags: tuple[str, ...]
    score: int


FILENAME_DATETIME_LABEL = "filename_datetime"
FILENAME_DATE_ONLY_LABEL = "filename_date_only"

DATETIME_KEY_HINT_RE = re.compile(r"(date|time|timestamp|creation)", re.IGNORECASE)

OFFSET_KEY_HINT_RE = re.compile(
    r"(utc[_:\-. ]?offset|offsettime|timezone|time[_:\-. ]?zone|tzoffset)",
    re.IGNORECASE,
)

LOCAL_EXIF_KEYS = (
    "Composite:SubSecDateTimeOriginal",
    "Composite:SubSecCreateDate",
    "EXIF:DateTimeOriginal",
    "ExifIFD:DateTimeOriginal",
    "EXIF:CreateDate",
    "ExifIFD:CreateDate",
    "IFD0:ModifyDate",
    "Keys:CreationDate",
    "ItemList:ContentCreateDate",
    "UserData:DateTimeOriginal",
    "QuickTime:CreationDate",
)

OFFSET_KEYS = (
    "EXIF:OffsetTimeOriginal",
    "ExifIFD:OffsetTimeOriginal",
    "EXIF:OffsetTime",
    "ExifIFD:OffsetTime",
    "EXIF:OffsetTimeDigitized",
    "ExifIFD:OffsetTimeDigitized",
    "Canon:TimeZone",
    "Keys:SamsungAndroidUtcOffset",
    "QuickTime:SamsungAndroidUtcOffset",
    "Samsung:SamsungAndroidUtcOffset",
)

# The MP4/MOV specification stores all header dates in UTC. ExifTool reports them per
# container ("QuickTime:CreateDate") and per track ("Track2:MediaCreateDate").
_UTC_HEADER_KEY_RE = re.compile(r"^(QuickTime|Track\d+):(Track|Media)?(Create|Modify)Date$")
_UTC_KEY_HINTS = ("utc", "encodeddate", "taggeddate", "creation_time", "keys:creationtime")

# Trust per kind of candidate; the highest score wins. Every further tag that agrees
# with a candidate adds one point.
_SCORE_LOCAL_FILENAME_VIDEO = 98
_SCORE_LOCAL_SUBSECOND = 98
_SCORE_LOCAL_CAPTURE_WITH_ZONE = 95
_SCORE_UTC_KEY_WITH_ZONE = 92
_SCORE_LOCAL_CAPTURE = 90
_SCORE_OFFSET_KNOWN_KEY = 86
_SCORE_OFFSET_OTHER_KEY = 84
_SCORE_LOCAL_OTHER_WITH_ZONE = 84
_SCORE_UTC_KEY = 82
_SCORE_UTC_CALCULATED = 82
_SCORE_LOCAL_OTHER = 72
_SCORE_LOCAL_FILENAME_IMAGE = 70
# The GPS clock is exact, but it belongs to the last satellite fix, not to the shutter.
_SCORE_UTC_GPS = 65
_SCORE_DATE_ONLY_FILENAME = 40

# GPS time starts in January 1980. Phones without a fix store a placeholder such as 1970-01-01.
_GPS_FIRST_YEAR = 1980

# From these scores on, two differing values are worth a conflict warning.
STRONG_LOCAL_SCORE = 85
STRONG_UTC_SCORE = 80


def is_datetime_like_key(key: str) -> bool:
    """Return True if a metadata key likely contains date/time information."""
    return DATETIME_KEY_HINT_RE.search(key) is not None


def is_ignored_datetime_source(key: str) -> bool:
    """Return True for derived datetime tags VMP must not trust.

    ``GPSDateTime`` only repeats the GPS date and time stamps, which are read on their
    own with the low trust they deserve.
    """
    group, _, name = key.casefold().partition(":")
    name = name or group
    if name in {"oldestdatetime", "gpsdatetime"}:
        return True
    return name == "profiledatetime" and group.startswith("icc")


def is_core_metadata_datetime_key(key: str) -> bool:
    """Return True for datetime keys that are not filesystem-only fields."""
    return is_datetime_like_key(key) and not key.lower().startswith(("file:", "system:"))


def is_utc_biased_key(key: str) -> bool:
    """Return True if a key usually stores UTC container timestamps."""
    if _UTC_HEADER_KEY_RE.match(key):
        return True
    lowered = key.lower()
    return any(hint in lowered for hint in _UTC_KEY_HINTS)


def is_offset_like_key(key: str) -> bool:
    """Return True if a key likely stores an offset."""
    return OFFSET_KEY_HINT_RE.search(key) is not None


def iter_tag_datetimes(tags: dict[str, Any]) -> Iterator[tuple[str, datetime, timedelta | None]]:
    """Yield every trusted datetime tag as (key, value, embedded offset) in stable order."""
    for key in sorted(tags):
        if is_ignored_datetime_source(key) or not is_core_metadata_datetime_key(key):
            continue
        parsed = parse_tag_datetime(str(tags[key]))
        if parsed is not None:
            yield key, *parsed


def gps_utc(tags: dict[str, Any]) -> datetime | None:
    """Return the UTC time of the satellite fix, when both GPS stamps are present."""
    gps_date = get_first_str(tags, "GPS:GPSDateStamp", "GPS:GPSDate")
    gps_time = get_first_str(tags, "GPS:GPSTimeStamp")
    fix = parse_gps_datetime(gps_date, gps_time) if gps_date and gps_time else None
    return fix if fix is not None and fix.year > _GPS_FIRST_YEAR else None


def merge_duplicate_candidates(candidates: list[TimeCandidate]) -> list[TimeCandidate]:
    """Merge duplicate candidates while retaining evidence tags."""
    merged: dict[tuple[TimeRole, datetime | None, timedelta | None], TimeCandidate] = {}
    for candidate in candidates:
        existing = merged.setdefault((candidate.role, candidate.dt, candidate.offset), candidate)
        if existing is candidate:
            continue
        existing.score += 1
        existing.source_tags = tuple(dict.fromkeys((*existing.source_tags, *candidate.source_tags)))
    return list(merged.values())


def _zoned_candidates(key: str, dt: datetime, offset: timedelta) -> list[TimeCandidate]:
    """Split a datetime with an explicit zone into its UTC, local and offset evidence."""
    is_utc_key = is_utc_biased_key(key)
    utc_score = _SCORE_UTC_KEY_WITH_ZONE if is_utc_key else _SCORE_UTC_CALCULATED
    utc = TimeCandidate(key, TimeRole.UTC, dt - offset, offset, (key,), utc_score)
    if is_utc_key and not offset:
        # A "Z" on a container date says nothing about where the clip was recorded.
        return [utc]
    local_score = _SCORE_LOCAL_CAPTURE_WITH_ZONE if key in LOCAL_EXIF_KEYS else _SCORE_LOCAL_OTHER_WITH_ZONE
    return [
        utc,
        TimeCandidate(key, TimeRole.LOCAL, dt, offset, (key,), local_score),
        TimeCandidate(key, TimeRole.OFFSET, None, offset, (key,), _SCORE_OFFSET_KNOWN_KEY),
    ]


def _naive_candidate(key: str, dt: datetime, is_zone_unknown: bool) -> TimeCandidate:
    """Classify a datetime without zone by the meaning of its tag."""
    if is_utc_biased_key(key) and not is_zone_unknown:
        return TimeCandidate(key, TimeRole.UTC, dt, timedelta(0), (key,), _SCORE_UTC_KEY)
    if "SubSec" in key:
        score = _SCORE_LOCAL_SUBSECOND
    elif key in LOCAL_EXIF_KEYS:
        score = _SCORE_LOCAL_CAPTURE
    else:
        score = _SCORE_LOCAL_OTHER
    return TimeCandidate(key, TimeRole.LOCAL, dt, None, (key,), score)


def _offset_tag_candidates(tags: dict[str, Any]) -> Iterator[TimeCandidate]:
    """Yield offsets from dedicated offset tags, well-known keys first."""
    other_keys = [key for key in sorted(tags) if key not in OFFSET_KEYS and is_offset_like_key(key)]
    for key in (*OFFSET_KEYS, *other_keys):
        value = get_first_str(tags, key)
        offset = parse_offset(value) if value else None
        if offset is not None:
            score = _SCORE_OFFSET_KNOWN_KEY if key in OFFSET_KEYS else _SCORE_OFFSET_OTHER_KEY
            yield TimeCandidate(key, TimeRole.OFFSET, None, offset, (key,), score)


def _filename_candidate(filename: str, kind: MediaKind) -> TimeCandidate | None:
    """Return the capture time (or at least the date) encoded in the filename."""
    sources = (FILENAME_SOURCE,)
    if (dt := parse_filename_datetime(filename)) is not None:
        score = _SCORE_LOCAL_FILENAME_VIDEO if kind == MediaKind.VIDEO else _SCORE_LOCAL_FILENAME_IMAGE
        return TimeCandidate(FILENAME_DATETIME_LABEL, TimeRole.LOCAL, dt, None, sources, score)
    if (date := parse_filename_date_only(filename)) is not None:
        return TimeCandidate(
            FILENAME_DATE_ONLY_LABEL, TimeRole.DATE_ONLY, date, None, sources, _SCORE_DATE_ONLY_FILENAME
        )
    return None


def build_time_candidates(metadata: RawMetadata, kind: MediaKind) -> list[TimeCandidate]:
    """Build normalized time candidates from raw metadata."""
    tags = metadata.tags
    candidates: list[TimeCandidate] = []
    # Without a time zone, this app leaves local time in the headers of a video.
    is_zone_unknown = kind == MediaKind.VIDEO and says_zone_is_unknown(tags, kind)
    for key, dt, offset in iter_tag_datetimes(tags):
        if offset is None:
            candidates.append(_naive_candidate(key, dt, is_zone_unknown))
        else:
            candidates.extend(_zoned_candidates(key, dt, offset))
    candidates.extend(_offset_tag_candidates(tags))
    if (gps_dt := gps_utc(tags)) is not None:
        gps_sources = ("GPS:GPSDateStamp", "GPS:GPSTimeStamp")
        candidates.append(
            TimeCandidate("+".join(gps_sources), TimeRole.UTC, gps_dt, timedelta(0), gps_sources, _SCORE_UTC_GPS)
        )
    if (from_filename := _filename_candidate(Path(metadata.source_file).name, kind)) is not None:
        candidates.append(from_filename)
    return sorted(merge_duplicate_candidates(candidates), key=lambda item: (-item.score, item.label))


def _capture_rank(candidate: TimeCandidate) -> int:
    """Rank how directly a local candidate describes the moment of capture."""
    # Inspect all merged sources, not just the first candidate's label.
    names = {tag.rsplit(":", 1)[-1] for tag in candidate.source_tags}
    if "SubSecDateTimeOriginal" in names:
        return 3
    if "DateTimeOriginal" in names:
        return 2
    if any(tag in LOCAL_EXIF_KEYS and tag != "IFD0:ModifyDate" for tag in candidate.source_tags):
        return 1
    return 0


def choose_best_local(candidates: Sequence[TimeCandidate], kind: MediaKind) -> TimeCandidate | None:
    """Prefer capture semantics before scores, offsets or alphabetical ties."""

    def priority(candidate: TimeCandidate) -> tuple[int, bool, int]:
        has_video_offset = kind == MediaKind.VIDEO and candidate.offset is not None
        return _capture_rank(candidate), has_video_offset, candidate.score

    return max((c for c in candidates if c.role == TimeRole.LOCAL), key=priority, default=None)


def choose_best_utc(candidates: Sequence[TimeCandidate]) -> TimeCandidate | None:
    """Prefer creation dates; a pure modification date is the end of the clip or a later edit."""

    def priority(candidate: TimeCandidate) -> tuple[bool, int]:
        is_creation = not all(tag.endswith("ModifyDate") for tag in candidate.source_tags)
        return is_creation, candidate.score

    return max((c for c in candidates if c.role == TimeRole.UTC), key=priority, default=None)


def choose_best(candidates: Sequence[TimeCandidate], role: TimeRole) -> TimeCandidate | None:
    """Select the most trusted candidate of one role."""
    return max((c for c in candidates if c.role == role), key=lambda item: item.score, default=None)
