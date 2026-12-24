"""What the cells of the media table show for a plan: texts, pills and tooltips."""

from __future__ import annotations

from typing import NamedTuple

from ....core.i18n import tr
from ....core.models import FILENAME_SOURCE, ActionKind, AppSettings, Confidence, MediaPlan, PlanStatus
from ....gps.records import MODEL_TAGS
from ....metadata import gps_coordinates, has_exif_datetime_values, has_gps
from ....reports import plan_action_summary
from ....timestamps.parsing import get_first_str
from ...common.colors import Color
from ...common.form_rows import rich_tooltip
from ...common.icons import Icon
from ...common.plan_display import (
    action_label,
    codec_text,
    human_size,
    is_waiting,
    status_label,
    video_bucket_label_text,
)
from .columns import Column

_GPS_MARK = "✓"

# How many of the three dots are filled, and in which color.
CONFIDENCE_DOTS = {
    Confidence.ZERO: (0, Color.ERROR_DARK),
    Confidence.LOW: (1, Color.ERROR),
    Confidence.MEDIUM: (2, Color.WARNING),
    Confidence.HIGH: (3, Color.SUCCESS),
}


class Pill(NamedTuple):
    """A short text on a colored background."""

    text: str
    color: Color
    icon: Icon | None = None


class CellText(NamedTuple):
    """The text of a cell, with something less important that belongs below it."""

    main: str
    detail: str = ""


_STATUS_LOOK = {
    PlanStatus.OK: (Color.SUCCESS, Icon.READY),
    PlanStatus.WARN: (Color.WARNING, Icon.REVIEW),
    PlanStatus.SKIP: (Color.ERROR, Icon.DATE_MISSING),
    PlanStatus.DONE: (Color.ACCENT, Icon.DONE),
}
# Steps that create new picture data; all others only touch metadata and names.
_ENCODING_STEPS = frozenset({ActionKind.IMAGE_CONVERT, ActionKind.VIDEO_TRANSCODE, ActionKind.VIDEO_DOWNSCALE})


def status_pill(plan: MediaPlan) -> Pill:
    """Return the state of a file."""
    if is_waiting(plan):
        return Pill(status_label(plan), Color.TEXT_MUTED, Icon.WAITING)
    return Pill(status_label(plan), *_STATUS_LOOK[plan.analysis.status])


def action_pills(plan: MediaPlan, settings: AppSettings) -> list[Pill]:
    """Return a pill for every planned step; those of finished files are gray."""
    is_done = plan.analysis.status == PlanStatus.DONE
    return [
        Pill(
            action_label(action, plan.analysis, settings),
            Color.TEXT_MUTED if is_done else _action_color(action.kind),
        )
        for action in plan.actions
    ]


def _action_color(kind: ActionKind) -> Color:
    """Highlight the steps that take long or need attention."""
    if kind == ActionKind.REVIEW:
        return Color.WARNING
    return Color.ACCENT if kind in _ENCODING_STEPS else Color.TEXT_MUTED


def cell_text(plan: MediaPlan, column: Column, settings: AppSettings, original_size: int | None) -> CellText:
    """Return the text of a cell, which filters use as well.

    ``original_size`` is the size before processing, if the file was processed in this session.
    """
    result = plan.analysis
    match column:
        case Column.STATUS:
            return CellText(status_pill(plan).text)
        case Column.TYPE:
            return CellText(result.item.kind.value)
        case Column.FILE:
            return CellText(str(result.item.relative_path), _origin(plan))
        case Column.DATE:
            moment = result.resolved.local_dt
            return CellText(f"{moment:%Y-%m-%d}", f"{moment:%H:%M:%S}") if moment else CellText("")
        case Column.GPS:
            return CellText(_GPS_MARK if has_gps(result.metadata.tags) else "")
        case Column.SOURCE:
            return CellText(result.resolved.source)
        case Column.CONFIDENCE:
            return CellText(result.resolved.confidence.value.capitalize())
        case Column.ACTION:
            pills = action_pills(plan, settings)
            return CellText(" + ".join(pill.text for pill in pills) or plan_action_summary(plan))
        case Column.TARGET:
            return CellText(plan.final_path.name if plan.final_path else "")
        case Column.BUCKET:
            return CellText(video_bucket_label_text(result, settings))
        case Column.CODEC:
            return CellText(codec_text(result))
        case Column.SIZE:
            return CellText(human_size(result.item.size), _size_change(result.item.size, original_size))


def cell_tooltip(plan: MediaPlan, column: Column) -> str | None:
    """Return what a cell explains while the mouse is over it."""
    match column:
        case Column.FILE:
            return str(plan.analysis.item.path)
        case Column.GPS:
            return _gps_tooltip(plan)
        case Column.CONFIDENCE:
            return _confidence_tooltip(plan)
        case Column.ACTION:
            return _action_tooltip(plan)
        case _:
            return None


def _origin(plan: MediaPlan) -> str:
    """Return the camera of a file, or the format of a video that does not name one."""
    result = plan.analysis
    return codec_text(result) or get_first_str(result.metadata.tags, *MODEL_TAGS) or ""


def _size_change(size: int, original_size: int | None) -> str:
    """Return the change in percent once the file was processed."""
    return f"{(size - original_size) / original_size:+.0%}" if original_size else ""


def _gps_tooltip(plan: MediaPlan) -> str | None:
    """Show the coordinates."""
    coordinates = gps_coordinates(plan.analysis.metadata.tags)
    if coordinates is None:
        return None
    latitude, longitude = coordinates
    return tr("GPS: {latitude:.6f}, {longitude:.6f}\nDoppelklick öffnet Google Maps.").format(
        latitude=latitude, longitude=longitude
    )


def _confidence_tooltip(plan: MediaPlan) -> str:
    """Explain how reliable the date is."""
    resolved = plan.analysis.resolved
    lines = [
        f"Confidence: {resolved.confidence.value.capitalize()}",
        tr("Quelle: {source}").format(source=resolved.source),
        *resolved.warnings,
    ]
    return rich_tooltip("Confidence", lines)


def _action_tooltip(plan: MediaPlan) -> str:
    """List every planned step."""
    lines = [f"{number}. {action.description}" for number, action in enumerate(plan.actions, start=1)]
    if not lines:
        lines = [plan_action_summary(plan)]
    result = plan.analysis
    if FILENAME_SOURCE in result.resolved.source and not has_exif_datetime_values(result.metadata):
        lines.append(tr("Datumsangabe aus Dateiname geparst, weil kein nutzbares EXIF-Datum vorhanden war."))
    return rich_tooltip(tr("Aktion"), lines)
