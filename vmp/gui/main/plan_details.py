"""The details of the selected file, shown below its preview."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from html import escape
from string import Template

from ...core.i18n import tr
from ...core.models import AppSettings, MediaPlan
from ...timestamps.parsing import format_offset
from ..common.colors import Color, color_values
from ..common.plan_display import action_label, listed_actions, unlisted_note, video_bucket_label_text
from .table.cells import shown_place, status_pill

_UNKNOWN = "—"
_STYLE = Template("""
    h3 { color: $text_strong; font-size: 15px; margin: 0 0 6px 0; }
    h4 { color: $text_strong; font-size: 13px; margin: 12px 0 4px 0; }
    td { padding: 0 14px 4px 0; }
    ol, ul { margin: 0 0 0 18px; -qt-list-indent: 0; }
    li { margin: 0 0 4px 0; }
    p { margin: 14px 0 0 0; }
    code { font-family: Consolas, monospace; }
    .muted { color: $text_muted; }
""")


def details_html(plan: MediaPlan, settings: AppSettings) -> str:
    """Describe a file: what is known about it, what will happen to it and where it is."""
    result = plan.analysis
    return "".join(
        (
            f"<style>{_STYLE.substitute(color_values())}</style>",
            f"<h3>{escape(result.item.path.name)}</h3>",
            _facts(plan, settings),
            f"<h4>{tr('Aktionen')}</h4>",
            _actions(plan, settings),
            _remarks(tr("Hinweise"), Color.TEXT_STRONG, result.notices),
            _remarks(tr("Warnungen"), Color.WARNING, result.warnings),
            f"<p class='muted'>{tr('Ordner')}<br><code>{escape(str(result.item.path.parent))}</code></p>",
        )
    )


def _facts(plan: MediaPlan, settings: AppSettings) -> str:
    """Return a table with the state, the dates and the new name."""
    resolved = plan.analysis.resolved
    status = status_pill(plan)
    rows = [("Status", f"<b style='color: {status.color.css}'>{status.text}</b>")]
    if bucket := video_bucket_label_text(plan.analysis, settings):
        rows.append((tr("Video-Bucket"), escape(bucket)))
    rows += [
        (tr("Aufnahme"), _moment(resolved.local_dt)),
        ("UTC", _moment(resolved.utc_dt)),
        (tr("Zeitzone"), format_offset(resolved.offset) if resolved.offset is not None else _UNKNOWN),
        ("Confidence", resolved.confidence.value.capitalize()),
        (tr("Quelle"), f"<code>{escape(resolved.source or _UNKNOWN)}</code>"),
        (tr("Ort"), escape(str(shown_place(plan) or _UNKNOWN))),
        (tr("Ziel"), f"<code>{escape(plan.final_path.name if plan.final_path else _UNKNOWN)}</code>"),
    ]
    cells = "".join(f"<tr><td class='muted'>{name}</td><td>{value}</td></tr>" for name, value in rows)
    return f"<table cellspacing='0'>{cells}</table>"


def _moment(value: datetime | None) -> str:
    """Return date and time."""
    return f"{value:%Y-%m-%d %H:%M:%S}" if value else _UNKNOWN


def _actions(plan: MediaPlan, settings: AppSettings) -> str:
    """List the planned steps in their order."""
    if not plan.actions:
        return f"<span class='muted'>{tr('Keine Aktionen geplant.')}</span>"
    listed = listed_actions(plan)
    steps = "".join(
        f"<li><b>{escape(action_label(action, plan.analysis, settings))}</b>"
        f"{'' if action in listed else _muted(f' · {unlisted_note()}')}"
        f"<br>{_muted(action.description)}</li>"
        for action in plan.actions
    )
    return f"<ol>{steps}</ol>"


def _muted(text: str) -> str:
    """Return a less important text."""
    return f"<span class='muted'>{escape(text)}</span>"


def _remarks(title: str, color: Color, texts: Iterable[str]) -> str:
    """List notices or warnings below a title, or return nothing if there are none."""
    entries = "".join(f"<li>{escape(text)}</li>" for text in texts)
    return f"<h4 style='color: {color.css}'>{title}</h4><ul>{entries}</ul>" if entries else ""
