"""Human-readable display strings for plans: sizes, codec cells, details panel."""

from __future__ import annotations

from ...core.i18n import tr
from ...core.models import ActionKind, AnalysisResult, AppSettings, MediaKind, MediaPlan, PlannedAction, PlanStatus
from ...reports import display_video_codec, resolution_class
from ...timestamps.parsing import format_offset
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
            return tr("Konvertieren")
        case ActionKind.VIDEO_TRANSCODE:
            return f"x265 · CRF {crf_for_video(result, settings)}"
        case ActionKind.VIDEO_DOWNSCALE:
            return "Full HD"
        case ActionKind.WRITE_EXIF_FROM_FILENAME:
            return tr("Datum aus Name")
        case ActionKind.WRITE_CORRECTED_TIME:
            return tr("Neue Zeit")
        case ActionKind.METADATA_NORMALIZE:
            return tr("Metadaten")
        case ActionKind.RENAME:
            return tr("Umbenennen")
        case ActionKind.REVIEW:
            return tr("Prüfen")


def human_size(size: float) -> str:
    """Return a human-readable file size from bytes."""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < _BYTES_PER_KB:
            return f"{size:.0f} {unit}"
        size /= _BYTES_PER_KB
    return f"{size:.1f} PB"


def details_markdown(plan: MediaPlan, settings: AppSettings) -> str:
    """Build a Markdown-formatted details/action panel for one plan."""
    result = plan.analysis
    resolved = result.resolved

    def fmt_dt(value) -> str:
        return value.strftime("%Y-%m-%d %H:%M:%S") if value else "—"

    lines = [
        f"## {result.item.path.name}",
        "",
        f"**Status:** {status_label(plan)}  ",
    ]
    if bucket := video_bucket_label_text(result, settings):
        lines.append(tr("**Video-Bucket:** {bucket}  ").format(bucket=bucket))
    lines += [
        tr("**Aufnahme (Local):** {value}  ").format(value=fmt_dt(resolved.local_dt)),
        f"**UTC:** {fmt_dt(resolved.utc_dt)}  ",
        f"**Offset:** {format_offset(resolved.offset) if resolved.offset is not None else '—'}  ",
        f"**Confidence:** {resolved.confidence.value}  ",
        tr("**Quelle:** {value}  ").format(value=resolved.source or "—"),
        tr("**Ziel:** {value}").format(value=plan.final_path.name if plan.final_path else "—"),
        "",
        tr("### Aktionen"),
    ]
    if plan.actions:
        lines += [
            f"{number}. **{action_label(action, result, settings)}** — {action.description}"
            for number, action in enumerate(plan.actions, start=1)
        ]
    else:
        lines.append(tr("_Keine Aktionen geplant._"))
    if result.notices:
        lines += ["", tr("### Hinweise")]
        lines += [f"- ℹ️ {notice}" for notice in result.notices]
    if result.warnings:
        lines += ["", tr("### Warnungen")]
        lines += [f"- ⚠️ {warning}" for warning in result.warnings]
    lines += ["", f"`{result.item.path}`"]
    return "\n".join(lines)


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
