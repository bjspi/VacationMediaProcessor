"""Checks whether a resolved capture time agrees with everything else in the file."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from ..core.models import Confidence, MediaKind, PlanStatus, RawMetadata, ResolvedTimestamp
from .candidates import LOCAL_EXIF_KEYS, STRONG_LOCAL_SCORE, STRONG_UTC_SCORE, TimeRole, gps_utc
from .evidence import TimeEvidence, gather_evidence, is_plausible_timezone_offset, seconds_between
from .parsing import get_first_str, parse_filename_datetime, parse_tag_datetime


def evaluate_sanity(
    resolved: ResolvedTimestamp,
    metadata: RawMetadata,
    kind: MediaKind,
    tolerance_seconds: int,
    evidence: TimeEvidence | None = None,
) -> tuple[PlanStatus, list[str]]:
    """Evaluate resolved times for conflicts and warnings."""
    local_dt = resolved.local_dt
    if local_dt is None:
        return PlanStatus.SKIP, ["No usable local capture time could be resolved."]
    evidence = evidence or gather_evidence(metadata, kind, tolerance_seconds)
    warnings: list[str] = []
    if resolved.local_date_only:
        warnings.append("Only a date was found; no real capture time is available.")

    # Conflicting capture tags (e.g. DateTimeOriginal vs a later ModifyDate) matter even
    # when an offset could be inferred, because the resolver trusts the capture tag.
    local_spread = _spread_seconds(_strong_values(evidence, TimeRole.LOCAL, STRONG_LOCAL_SCORE))
    if local_spread > tolerance_seconds:
        warnings.append(f"Conflicting local metadata values (spread {local_spread} seconds).")
    utc_spread = _spread_seconds(_strong_values(evidence, TimeRole.UTC, STRONG_UTC_SCORE))
    if evidence.inferred is None and utc_spread > tolerance_seconds:
        warnings.append(f"Conflicting UTC metadata values (spread {utc_spread} seconds).")

    primary = parse_tag_datetime(get_first_str(metadata.tags, *LOCAL_EXIF_KEYS) or "")
    if primary is not None and (delta := seconds_between(primary[0], local_dt)) > tolerance_seconds:
        warnings.append(f"Primary local timestamp differs by {delta} seconds.")
    filename_dt = parse_filename_datetime(metadata.source_file)
    if (
        filename_dt is not None
        and (delta := seconds_between(filename_dt, local_dt)) > tolerance_seconds
        and not filename_matches_resolved_utc(resolved, metadata, tolerance_seconds)
    ):
        warnings.append(f"Filename timestamp differs by {delta} seconds.")
    gps_dt = gps_utc(metadata.tags)
    if (
        gps_dt is not None
        and resolved.utc_dt is not None
        and (delta := seconds_between(gps_dt, resolved.utc_dt)) > tolerance_seconds
    ):
        warnings.append(f"GPS UTC differs by {delta} seconds.")
    if kind == MediaKind.VIDEO and resolved.utc_dt is None:
        warnings.append("Video resolved without a usable UTC timestamp.")
    return (PlanStatus.WARN if warnings else PlanStatus.OK), warnings


def filename_matches_resolved_utc(
    resolved: ResolvedTimestamp,
    metadata: RawMetadata,
    tolerance_seconds: int,
) -> bool:
    """Return True when a differing filename is corroborated as UTC.

    This deliberately requires a complete, high-confidence LOCAL/UTC/OFFSET
    resolution.  Matching UTC alone is not enough: applying the resolved
    offset to the filename must also reproduce the resolved local capture
    time, so unrelated timestamp coincidences continue to surface as warnings.
    """
    if (
        resolved.confidence != Confidence.HIGH
        or resolved.local_dt is None
        or resolved.utc_dt is None
        or resolved.offset is None
        or not is_plausible_timezone_offset(resolved.offset)
    ):
        return False
    filename_dt = parse_filename_datetime(metadata.source_file)
    if filename_dt is None or seconds_between(filename_dt, resolved.local_dt) <= tolerance_seconds:
        return False
    return (
        seconds_between(filename_dt, resolved.utc_dt) <= tolerance_seconds
        and seconds_between(filename_dt + resolved.offset, resolved.local_dt) <= tolerance_seconds
    )


def _strong_values(evidence: TimeEvidence, role: TimeRole, min_score: int) -> list[datetime]:
    """Return the datetimes of one role that are trusted enough to report a conflict."""
    return [c.dt for c in evidence.candidates if c.role == role and c.dt is not None and c.score >= min_score]


def _spread_seconds(values: Sequence[datetime]) -> int:
    """Return the distance between the earliest and latest value in seconds."""
    return seconds_between(min(values), max(values)) if values else 0
