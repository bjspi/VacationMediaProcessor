"""Builds what the GPS map shows for the active file."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ...core.i18n import tr
from ...gps.positions import Position
from ...gps.records import GpsRepairRecord, GpsSuggestion
from ...gps.suggestions import surrounding_anchors

_CONTEXT_ANCHORS_PER_SIDE = 2


def context_records(records: Sequence[GpsRepairRecord], suggestion: GpsSuggestion) -> list[GpsRepairRecord]:
    """Return the files with a position around the target, in chronological order.

    Anchors used for the suggestion may come from another device and need not be among
    the nearest files. They must nevertheless always be visible.
    """
    nearest = surrounding_anchors(records, suggestion.target, _CONTEXT_ANCHORS_PER_SIDE)
    shown = {record.path for record in nearest}.union(suggestion.anchor_paths)
    dated = [record for record in records if record.path in shown and record.local_dt is not None]
    return sorted(dated, key=lambda record: record.local_dt)


def build_scene(
    context: Sequence[GpsRepairRecord],
    suggestion: GpsSuggestion,
    position: Position | None,
    is_manual: bool,
    thumbnails: Mapping[Path, str],
) -> dict[str, Any]:
    """Return the JSON-compatible payload of the map page's ``render`` function."""
    target = suggestion.target
    target_role = tr("Manuell gesetzte Zielposition") if is_manual else tr("Vorgeschlagene Zielposition")
    return {
        "context": [
            {
                "id": str(record.path),
                "lat": record.position.latitude,
                "lon": record.position.longitude,
                "label": _anchor_label(record),
                "immediate": record.path in suggestion.anchor_paths,
                "role": _anchor_role(record.path, suggestion.anchor_paths),
            }
            for record in context
            if record.position is not None
        ],
        "target": {
            "id": str(target.path),
            "label": target.path.name,
            "role": target_role,
        },
        "pin": position,
        "thumbnails": {str(path): data_url for path, data_url in thumbnails.items()},
    }


def _anchor_label(record: GpsRepairRecord) -> str:
    """Return filename and capture time."""
    time_text = record.local_dt.strftime("%H:%M:%S") if record.local_dt else ""
    return f"{record.path.name} · {time_text}"


def _anchor_role(path: Path, used_anchors: Sequence[Path]) -> str:
    """Describe what a file contributes to the suggestion."""
    if path not in used_anchors:
        return tr("Zusätzliches zeitliches Umfeld")
    if len(used_anchors) > 1 and path == used_anchors[-1]:
        return tr("Verwendeter GPS-Anker · nachher")
    if path == used_anchors[0]:
        return tr("Verwendeter GPS-Anker · vorher")
    return tr("Verwendeter GPS-Anker")
