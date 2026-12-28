"""Human-readable display strings for plans: states, steps, sizes and codecs."""

from __future__ import annotations

from ...core.i18n import tr
from ...core.models import (
    JPEG_EXTENSIONS,
    ActionKind,
    AnalysisResult,
    AppSettings,
    MediaKind,
    MediaPlan,
    PlannedAction,
    PlanStatus,
)
from ...reports import display_video_codec, resolution_class
from ...video_rules import crf_for_video, video_bucket_label

_BYTES_PER_KB = 1024


def is_waiting(plan: MediaPlan) -> bool:
    """Return whether the scan has not read the file yet; afterwards every file without a date has a note."""
    return plan.analysis.status == PlanStatus.SKIP and not plan.actions


def status_label(plan: MediaPlan) -> str:
    """Return in one or two words what state a file is in."""
    if is_waiting(plan):
        return tr("Wartet")
    match plan.analysis.status:
        case PlanStatus.OK:
            return tr("Bereit")
        case PlanStatus.WARN:
            return tr("Prüfen")
        case PlanStatus.SKIP:
            return tr("Kein Datum")
        case PlanStatus.DONE:
            return tr("Fertig")


def action_label(action: PlannedAction, result: AnalysisResult, settings: AppSettings) -> str:
    """Return a planned step in one or two words."""
    match action.kind:
        case ActionKind.IMAGE_CONVERT:
            # The format of a JPEG stays the same; it only gets smaller.
            return tr("Komprimieren") if result.item.suffix in JPEG_EXTENSIONS else tr("Konvertieren")
        case ActionKind.VIDEO_TRANSCODE:
            return f"x265 · CRF {crf_for_video(result, settings)}"
        case ActionKind.VIDEO_DOWNSCALE:
            return "Full HD"
        case ActionKind.WRITE_EXIF_FROM_FILENAME:
            return tr("Startzeit") if result.resolved.recording_end is not None else tr("Datum aus Name")
        case ActionKind.WRITE_CORRECTED_TIME:
            return tr("Neue Zeit")
        case ActionKind.WRITE_PLACE:
            return tr("Ort")
        case ActionKind.METADATA_NORMALIZE:
            return tr("Metadaten")
        case ActionKind.RENAME:
            return tr("Umbenennen")
        case ActionKind.REVIEW:
            return tr("Prüfen")


def listed_actions(plan: MediaPlan) -> list[PlannedAction]:
    """Return the steps that the table names; a minor one only counts if there is nothing else."""
    return [action for action in plan.actions if not action.is_minor] or plan.actions


def unlisted_note() -> str:
    """Return why a step is missing in the table."""
    return tr("vernachlässigbar, daher nicht in der Tabelle")


def human_size(size: float) -> str:
    """Return a human-readable file size from bytes."""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < _BYTES_PER_KB:
            return f"{size:.0f} {unit}"
        size /= _BYTES_PER_KB
    return f"{size:.1f} PB"


def codec_text(result: AnalysisResult) -> str:
    """Return codec, resolution and rounded frame rate of a video, e.g. ``x265 · FHD · 30 fps``.

    Whatever is unknown is left out. Pictures have none of this.
    """
    if result.item.kind != MediaKind.VIDEO:
        return ""
    frame_rate = f"{round(result.fps)} fps" if result.fps else ""
    known = (display_video_codec(result.codec), resolution_class(result.width, result.height), frame_rate)
    return " · ".join(filter(None, known))


def video_bucket_label_text(result: AnalysisResult, settings: AppSettings) -> str:
    """Return the visible bucket/CRF label for video plans."""
    if result.item.kind != MediaKind.VIDEO:
        return ""
    bucket = video_bucket_label(result, settings)
    crf = crf_for_video(result, settings)
    return f"{bucket} / CRF {crf}"
