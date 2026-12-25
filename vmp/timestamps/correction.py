"""Capture times the user corrected, because the clock of a camera was wrong or a file has no time.

A correction replaces the resolved time of an analysis. The files change when they are
processed, like with every other plan, and until then the correction can be taken back.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

from ..core.i18n import tr
from ..core.models import AnalysisResult, Confidence, PlanStatus, ResolvedTimestamp, TimeBeforeCorrection
from .candidates import gps_utc
from .evidence import maybe_derive_offset

_USER_SOURCE = "User"
_GPS_GROUP = "GPS:"
_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def has_capture_time(result: AnalysisResult) -> bool:
    """Return whether a file has a time that can be shifted, and not just a date."""
    return result.resolved.local_dt is not None and not result.resolved.local_date_only


def correct_capture_time(
    result: AnalysisResult, local_dt: datetime, offset: timedelta | None, tolerance_seconds: int
) -> AnalysisResult:
    """Return the analysis with another local capture time.

    ``offset`` is the time zone the user chose. With ``None`` the file keeps the one it has.
    """
    is_zone_chosen = offset is not None or result.resolved.offset_sources == (_USER_SOURCE,)
    before = result.before_correction or TimeBeforeCorrection(
        result.resolved, result.status, result.warnings, result.notices
    )
    if offset is None:
        offset = (
            result.resolved.offset
            if is_zone_chosen
            else _remaining_offset(result, before.resolved, local_dt, tolerance_seconds)
        )
    corrected = ResolvedTimestamp(
        local_dt=local_dt,
        utc_dt=local_dt - offset if offset is not None else None,
        offset=offset,
        confidence=Confidence.HIGH,
        source=tr("Von Hand korrigiert"),
        local_sources=(_USER_SOURCE,),
        offset_sources=(_USER_SOURCE,) if is_zone_chosen else (),
    )
    return replace(
        result,
        resolved=corrected,
        status=PlanStatus.OK,
        warnings=[],
        notices=[describe_correction(before.resolved, corrected)],
        before_correction=before,
    )


def take_back_correction(result: AnalysisResult) -> AnalysisResult:
    """Return the analysis as it was before the user corrected the time."""
    before = result.before_correction
    if before is None:
        return result
    return replace(
        result,
        resolved=before.resolved,
        status=before.status,
        warnings=before.warnings,
        notices=before.notices,
        before_correction=None,
    )


def describe_correction(before: ResolvedTimestamp, corrected: ResolvedTimestamp) -> str:
    """Say what the file claimed and what the user made of it."""
    new = f"{corrected.local_dt:{_TIME_FORMAT}}"
    if before.local_dt is None:
        return tr("Aufnahmezeit von Hand gesetzt: {new}").format(new=new)
    old = f"{before.local_dt:{_TIME_FORMAT}}"
    return tr("Aufnahmezeit von Hand korrigiert: {old} → {new}").format(old=old, new=new)


def _remaining_offset(
    result: AnalysisResult, original: ResolvedTimestamp, local_dt: datetime, tolerance_seconds: int
) -> timedelta | None:
    """Return the time zone of a file whose clock turned out to be wrong.

    Satellites know the time even if the clock of the camera does not. A zone that was
    calculated from the two was therefore wrong as well and has to be calculated again.
    """
    is_utc_from_satellites = bool(original.utc_sources) and all(
        source.startswith(_GPS_GROUP) for source in original.utc_sources
    )
    satellite_time = gps_utc(result.metadata.tags)
    if is_utc_from_satellites and satellite_time is not None:
        return maybe_derive_offset(local_dt, satellite_time, tolerance_seconds)
    return result.resolved.offset
