"""What the cells of the media table show for a plan: text, color and tooltip."""

from __future__ import annotations

from ....core.i18n import tr
from ....core.models import FILENAME_SOURCE, AppSettings, Confidence, MediaPlan
from ....metadata import gps_coordinates, has_exif_datetime_values, has_gps
from ....reports import plan_action_summary
from ...common.colors import Color
from ...common.form_rows import rich_tooltip
from ...common.plan_display import codec_cell_text, human_size, video_bucket_label_text
from .columns import Column

CENTERED_COLUMNS = frozenset({Column.STATUS, Column.GPS, Column.CONFIDENCE})

_GPS_MARK = "✓"
_CONFIDENCE_COLORS = {
    Confidence.ZERO: Color.ERROR_DARK,
    Confidence.LOW: Color.ERROR,
    Confidence.MEDIUM: Color.WARNING,
    Confidence.HIGH: Color.SUCCESS,
}


def cell_text(plan: MediaPlan, column: Column, settings: AppSettings, original_size: int | None) -> str:
    """Return the text of a cell.

    ``original_size`` is the size before processing, if the file was processed in this session.
    """
    result = plan.analysis
    match column:
        case Column.STATUS:
            return result.status.value.upper()
        case Column.TYPE:
            return result.item.kind.value
        case Column.FILE:
            return str(result.item.relative_path)
        case Column.DATE:
            return f"{result.resolved.local_dt:%Y-%m-%d %H:%M:%S}" if result.resolved.local_dt else ""
        case Column.GPS:
            return _GPS_MARK if has_gps(result.metadata.tags) else ""
        case Column.SOURCE:
            return result.resolved.source
        case Column.CONFIDENCE:
            return result.resolved.confidence.value.capitalize()
        case Column.ACTION:
            return plan_action_summary(plan)
        case Column.TARGET:
            return plan.final_path.name if plan.final_path else ""
        case Column.BUCKET:
            return video_bucket_label_text(result, settings)
        case Column.CODEC:
            return codec_cell_text(result)
        case Column.SIZE:
            return _size_text(result.item.size, original_size)


def cell_color(plan: MediaPlan, column: Column) -> Color | None:
    """Return the text color of a cell, or None for the normal one."""
    if column == Column.GPS:
        return Color.SUCCESS
    if column == Column.CONFIDENCE:
        return _CONFIDENCE_COLORS[plan.analysis.resolved.confidence]
    return None


def cell_tooltip(plan: MediaPlan, column: Column) -> str | None:
    """Return what a cell explains while the mouse is over it."""
    if column == Column.GPS:
        return _gps_tooltip(plan)
    if column == Column.CONFIDENCE:
        return _confidence_tooltip(plan)
    if column == Column.ACTION:
        return _action_tooltip(plan)
    return None


def _size_text(size: int, original_size: int | None) -> str:
    """Return the file size, with the change in percent once the file was processed."""
    if not original_size:
        return human_size(size)
    return f"{human_size(size)} ({(size - original_size) / original_size:+.0%})"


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
