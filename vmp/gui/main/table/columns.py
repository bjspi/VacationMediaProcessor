"""The columns of the media table and how they share its width."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import IntEnum


class Column(IntEnum):
    """Columns from left to right."""

    STATUS = 0
    TYPE = 1
    FILE = 2
    DATE = 3
    GPS = 4
    PLACE = 5
    SOURCE = 6
    CONFIDENCE = 7
    ACTION = 8
    TARGET = 9
    BUCKET = 10
    CODEC = 11
    SIZE = 12


@dataclass(frozen=True, slots=True)
class ColumnSpec:
    """Title (key of the translation) and limits for the automatic width in pixels.

    Columns with a high shrink priority give up width first when the table gets narrow, and
    get what is left over when it is wide. The maximum keeps one long cell from taking the
    space of all others.
    """

    title: str
    minimum: int
    shrink_priority: int = 0
    maximum: int | None = None


COLUMNS: Mapping[Column, ColumnSpec] = {
    Column.STATUS: ColumnSpec("Status", minimum=110),
    Column.TYPE: ColumnSpec("Typ", minimum=60),
    Column.FILE: ColumnSpec("Datei", minimum=130, shrink_priority=3, maximum=380),
    Column.DATE: ColumnSpec("Datum", minimum=92, shrink_priority=1, maximum=200),
    Column.GPS: ColumnSpec("GPS", minimum=56),
    Column.PLACE: ColumnSpec("Ort", minimum=110, shrink_priority=5, maximum=160),
    Column.SOURCE: ColumnSpec("Quelle", minimum=70, shrink_priority=5, maximum=200),
    Column.CONFIDENCE: ColumnSpec("Conf", minimum=60),
    Column.ACTION: ColumnSpec("Aktion", minimum=114, shrink_priority=6, maximum=800),
    Column.TARGET: ColumnSpec("Ziel", minimum=80, shrink_priority=4, maximum=300),
    Column.BUCKET: ColumnSpec("Bucket", minimum=66, shrink_priority=2, maximum=160),
    Column.CODEC: ColumnSpec("Codec", minimum=78),
    Column.SIZE: ColumnSpec("Größe", minimum=76),
}


def fit_widths(wanted: Mapping[Column, int], available: int) -> dict[Column, int]:
    """Distribute the available width over the given columns.

    Every column gets what its content wants, within its limits. If that is too much, the
    columns shrink one after the other down to their minimum. When even the minimums do not
    fit, the result is wider than available and the table scrolls.
    """
    widths = {column: _within_limits(width, COLUMNS[column]) for column, width in wanted.items()}
    most_flexible_first = sorted(widths, key=lambda column: COLUMNS[column].shrink_priority, reverse=True)
    excess = sum(widths.values()) - available
    if excess <= 0:
        for column in most_flexible_first[:1]:
            widths[column] -= excess
        return widths
    for column in most_flexible_first:
        reduction = min(excess, widths[column] - COLUMNS[column].minimum)
        widths[column] -= reduction
        excess -= reduction
    return widths


def _within_limits(width: int, spec: ColumnSpec) -> int:
    """Keep a width between the minimum and maximum of its column."""
    return max(spec.minimum, width if spec.maximum is None else min(width, spec.maximum))
