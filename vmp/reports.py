"""Review and export helpers for analyzed media plans."""

from __future__ import annotations

from datetime import datetime, timedelta

from .core.i18n import tr
from .core.models import (
    FILENAME_SOURCE,
    JPEG_EXTENSIONS,
    ActionKind,
    AnalysisResult,
    AppSettings,
    MediaKind,
    MediaPlan,
    PlanStatus,
)
from .metadata import has_exif_datetime_values, missing_exif_suggestion
from .timestamps.parsing import format_offset
from .video_rules import crf_for_video, video_bucket_label

# Smallest long edge of each display class, in descending order.
_RESOLUTION_CLASSES = ((3200, "4K"), (2200, "QHD"), (1600, "FHD"), (1120, "HD"))

# What a summary names even if nothing but metadata is written.
_NOTABLE_ACTIONS = (ActionKind.REVIEW, ActionKind.WRITE_CORRECTED_TIME, ActionKind.WRITE_PLACE, ActionKind.RENAME)


def plan_action_summary(plan: MediaPlan) -> str:
    """Return a concise human-readable summary of planned work."""
    result = plan.analysis
    if not plan.actions:
        return tr("Scan ausstehend") if result.status == PlanStatus.SKIP else tr("Nichts zu tun")
    parts = [action.description for action in plan.actions]
    if result.item.suffix in JPEG_EXTENSIONS and not _reencodes(plan):
        notable = [action.description for action in plan.actions if action.kind in _NOTABLE_ACTIONS]
        done = [tr("Bereits verarbeitet")] if result.status == PlanStatus.DONE else []
        parts = [*done, tr("Nur JPEG-Metadaten"), *notable]
    if FILENAME_SOURCE in result.resolved.source and not has_exif_datetime_values(result.metadata):
        parts.append(tr("Datum aus Dateiname geparst"))
    return "; ".join(parts)


def _reencodes(plan: MediaPlan) -> bool:
    """Return True when the plan creates new picture data."""
    return any(action.kind in (ActionKind.IMAGE_CONVERT, ActionKind.VIDEO_TRANSCODE) for action in plan.actions)


def _datetime_text(value: datetime | None) -> str:
    """Return a report cell for an optional moment."""
    return value.isoformat(sep=" ") if value is not None else ""


def _offset_text(value: timedelta | None) -> str:
    """Return a report cell for an optional UTC offset."""
    return format_offset(value) if value is not None else ""


def preview_row(plan: MediaPlan, settings: AppSettings) -> list[str]:
    """Build one dry-run preview row."""
    result = plan.analysis
    resolved = result.resolved
    bucket = ""
    if result.item.kind == MediaKind.VIDEO:
        bucket = f"{video_bucket_label(result, settings)} / CRF {crf_for_video(result, settings)}"
    return [
        result.status.value.upper(),
        result.item.kind.value,
        resolved.confidence.value,
        str(result.item.relative_path),
        _datetime_text(resolved.local_dt),
        _offset_text(resolved.offset),
        _datetime_text(resolved.utc_dt),
        bucket,
        plan.final_path.name if plan.final_path else "",
        plan_action_summary(plan),
        "\n".join(result.warnings),
    ]


def debug_row(plan: MediaPlan) -> list[str]:
    """Build one core datetime debug row."""
    result = plan.analysis
    resolved = result.resolved
    return [
        str(result.item.relative_path),
        result.status.value.upper(),
        _datetime_text(resolved.local_dt),
        ", ".join(resolved.local_sources),
        _offset_text(resolved.offset),
        ", ".join(resolved.offset_sources),
        _datetime_text(resolved.utc_dt),
        ", ".join(resolved.utc_sources),
        "\n".join(resolved.notes),
    ]


def lacks_capture_date(result: AnalysisResult) -> bool:
    """Return whether a file was delivered without a capture date.

    Videos never have EXIF dates, so for them any date found counts.
    """
    if has_exif_datetime_values(result.metadata) or result.has_corrected_time:
        return False
    resolved = result.resolved
    return result.item.kind == MediaKind.IMAGE or (resolved.local_dt is None and resolved.utc_dt is None)


def missing_exif_rows(results: list[AnalysisResult]) -> list[list[str]]:
    """Return a report row for every file without a capture date."""
    return [
        [
            str(result.item.relative_path),
            result.item.kind.value,
            _datetime_text(result.resolved.local_dt),
            result.resolved.confidence.value,
            missing_exif_suggestion(result),
        ]
        for result in results
        if lacks_capture_date(result)
    ]


def vacation_span_warning(results: list[AnalysisResult], max_weeks: int) -> str | None:
    """Return a warning message when resolved dates span more than max_weeks."""
    if max_weeks <= 0:
        return None
    dates = [
        result.resolved.local_dt
        for result in results
        if result.resolved.local_dt is not None and not result.resolved.local_date_only
    ]
    if not dates:
        return None
    first, last = min(dates), max(dates)
    span = last - first
    if span <= timedelta(weeks=max_weeks):
        return None
    return tr("Die erkannten Aufnahmedaten spannen {days} Tage ({first} bis {last}).").format(
        days=span.days, first=f"{first:%Y-%m-%d}", last=f"{last:%Y-%m-%d}"
    )


def resolution_class(width: int | None, height: int | None) -> str:
    """Return a coarse, settings-independent resolution label for display.

    Classifies by the long edge into 4K/QHD/FHD/HD/SD. Unlike ``video_bucket``
    (which drives encoding and uses the configured thresholds), this is a fixed
    scale meant purely for the table's Codec column. Returns "" when unknown.
    """
    long_edge = max(width or 0, height or 0)
    if long_edge <= 0:
        return ""
    return next((label for minimum, label in _RESOLUTION_CLASSES if long_edge >= minimum), "SD")


def display_video_codec(codec: str | None) -> str:
    """Normalize a raw codec / compressor id to a friendly display name.

    Maps the various HEVC/AVC spellings (``hevc``, ``hvc1``, ``h265``, …) to
    ``x265``/``x264`` so the table always shows the codec rather than a
    container id like ``MOV``. Unknown values are returned trimmed as-is.
    """
    if not codec:
        return ""
    key = codec.strip().lower()
    if any(token in key for token in ("hevc", "h265", "h.265", "x265", "hvc1", "hev1")):
        return "x265"
    if any(token in key for token in ("avc", "h264", "h.264", "x264")):
        return "x264"
    if key in ("av1", "av01") or "av01" in key:
        return "AV1"
    if "vp9" in key:
        return "VP9"
    if "vp8" in key:
        return "VP8"
    if "mpeg4" in key or key in ("mp4v", "xvid", "divx"):
        return "MPEG-4"
    if "mpeg2" in key:
        return "MPEG-2"
    return codec.strip()
