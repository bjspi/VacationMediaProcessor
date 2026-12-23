"""Qt model of the media table.

Qt only asks for the cells it paints, so thousands of files cost nothing until they are
scrolled into view.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QObject, Qt
from PyQt6.QtGui import QColor

from ....core.i18n import tr
from ....core.models import AppSettings, MediaPlan
from .cells import CENTERED_COLUMNS, cell_color, cell_text, cell_tooltip
from .columns import COLUMNS, Column

_ROOT = QModelIndex()


class MediaTableModel(QAbstractTableModel):
    """Shows one plan per row."""

    def __init__(self, settings: AppSettings, parent: QObject) -> None:
        super().__init__(parent)
        self._settings = settings
        self._plans: list[MediaPlan] = []
        self._original_sizes: Mapping[Path, int] = {}
        # Filters ask for the texts of all rows again and again.
        self._texts: dict[tuple[int, Column], str] = {}

    def show_plans(self, plans: list[MediaPlan], original_sizes: Mapping[Path, int]) -> None:
        """Show other plans; the selection survives when the number of rows stays the same."""
        if len(plans) != len(self._plans):
            self.beginResetModel()
            self._replace(plans, original_sizes)
            self.endResetModel()
            return
        self._replace(plans, original_sizes)
        self._report_change(0, len(plans) - 1)

    def update_row(self, row: int, plan: MediaPlan) -> None:
        """Show another plan, or the current state of a changed one, in a row."""
        self._plans[row] = plan
        for column in Column:
            self._texts.pop((row, column), None)
        self._report_change(row, row)

    def text(self, row: int, column: Column) -> str:
        """Return the text of a cell."""
        text = self._texts.get((row, column))
        if text is None:
            plan = self._plans[row]
            original_size = self._original_sizes.get(plan.analysis.item.path)
            text = cell_text(plan, column, self._settings, original_size)
            self._texts[row, column] = text
        return text

    def _replace(self, plans: list[MediaPlan], original_sizes: Mapping[Path, int]) -> None:
        """Take over the new plans and forget the texts of the old ones."""
        # A list of its own: the rows Qt knows about must not change unnoticed.
        self._plans = list(plans)
        self._original_sizes = original_sizes
        self._texts.clear()

    def _report_change(self, first: int, last: int) -> None:
        """Let the view paint these rows again."""
        if last >= first:
            self.dataChanged.emit(self.index(first, 0), self.index(last, len(COLUMNS) - 1))

    # -- called by Qt -------------------------------------------------------- #

    def rowCount(self, parent: QModelIndex = _ROOT) -> int:
        """Return the number of files."""
        return 0 if parent.isValid() else len(self._plans)

    def columnCount(self, parent: QModelIndex = _ROOT) -> int:
        """Return the number of columns."""
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        """Return the title of a column."""
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return tr(COLUMNS[Column(section)].title)
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        """Return text, alignment, color or tooltip of a cell."""
        row, column = index.row(), Column(index.column())
        if role == Qt.ItemDataRole.DisplayRole:
            return self.text(row, column)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignCenter if column in CENTERED_COLUMNS else None
        if role == Qt.ItemDataRole.ForegroundRole:
            color = cell_color(self._plans[row], column)
            return None if color is None else QColor(color)
        if role == Qt.ItemDataRole.ToolTipRole:
            return cell_tooltip(self._plans[row], column)
        return None
