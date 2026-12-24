"""Filters of the media table, one per column, as known from Excel."""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import QPoint, QRect, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPolygon
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from ....core.i18n import tr
from ...common.colors import Color
from .columns import Column

_LIST_MIN_WIDTH = 220
_LIST_MAX_HEIGHT = 280

# Space for the triangle in a column title.
_MARK_WIDTH = 16
_MARK = QPolygon([QPoint(0, -2), QPoint(8, -2), QPoint(4, 3)])
_MARK_INDENT = 4


@dataclass(frozen=True, slots=True)
class ColumnFilter:
    """What a cell must look like for its row to be shown."""

    hidden_values: frozenset[str] = frozenset()
    contains: str = ""

    def __bool__(self) -> bool:
        """Return False when everything is shown."""
        return bool(self.hidden_values or self.contains)

    def accepts(self, text: str) -> bool:
        """Return whether a cell with this text is shown."""
        return text not in self.hidden_values and self.contains.casefold() in text.casefold()


class FilterHeader(QHeaderView):
    """Column titles that open a filter; a triangle shows which columns are filtered."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._filtered_columns: frozenset[Column] = frozenset()
        self.setSectionsClickable(True)
        self.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.setToolTip(
            tr(
                "Klick: Spalte filtern\n"
                "Rand ziehen: eigene Breite festlegen\n"
                "Doppelklick auf den Rand: Breite wieder automatisch\n"
                "Rechtsklick: Spalten ein- und ausblenden"
            )
        )

    def mark_filtered(self, columns: frozenset[Column]) -> None:
        """Highlight the triangle of these columns."""
        self._filtered_columns = columns
        self.viewport().update()

    def paintSection(self, painter: QPainter, rect: QRect, section: int) -> None:
        """Paint the title and the triangle next to it."""
        painter.save()
        super().paintSection(painter, rect, section)
        painter.restore()  # The style leaves a clipping behind that would hide the triangle.
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor((Color.ACCENT if section in self._filtered_columns else Color.BORDER_STRONG).css))
        painter.drawPolygon(_MARK.translated(rect.right() - _MARK_WIDTH + _MARK_INDENT, rect.center().y()))
        painter.restore()

    def sectionSizeFromContents(self, section: int) -> QSize:
        """Reserve space for the triangle."""
        return super().sectionSizeFromContents(section) + QSize(_MARK_WIDTH, 0)


class FilterPopup(QMenu):
    """Lets the user filter a column by a text and by a list of all its values."""

    applied = pyqtSignal(object)  # ColumnFilter

    def __init__(self, parent: QWidget, title: str, values: list[str], current: ColumnFilter) -> None:
        super().__init__(parent)
        self._search = QLineEdit(current.contains)
        self._search.setPlaceholderText(tr("Enthält…"))
        self._list = QListWidget()
        self._list.setMinimumWidth(_LIST_MIN_WIDTH)
        self._list.setMaximumHeight(_LIST_MAX_HEIGHT)
        for value in values:
            self._list.addItem(_value_entry(value, is_checked=value not in current.hidden_values))
        self._search_values(current.contains)
        self._search.textChanged.connect(self._search_values)

        title_label = QLabel(title)
        title_label.setObjectName("fieldLabel")
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(title_label)
        layout.addWidget(self._search)
        layout.addWidget(self._list)
        layout.addLayout(self._check_buttons())
        layout.addLayout(self._closing_buttons())
        action = QWidgetAction(self)
        action.setDefaultWidget(content)
        self.addAction(action)

    def _check_buttons(self) -> QLayout:
        """Build the buttons that check or uncheck all values."""
        check_all = QPushButton(tr("Alle"))
        check_all.clicked.connect(lambda: self._check_visible(Qt.CheckState.Checked))
        check_none = QPushButton(tr("Keine"))
        check_none.clicked.connect(lambda: self._check_visible(Qt.CheckState.Unchecked))
        row = QHBoxLayout()
        row.addWidget(check_all)
        row.addWidget(check_none)
        row.addStretch(1)
        return row

    def _closing_buttons(self) -> QLayout:
        """Build the buttons that set or remove the filter."""
        reset_button = QPushButton(tr("Zurücksetzen"))
        reset_button.clicked.connect(lambda: self._finish(ColumnFilter()))
        apply_button = QPushButton(tr("Anwenden"))
        apply_button.setObjectName("primaryButton")
        apply_button.clicked.connect(lambda: self._finish(self._chosen_filter()))
        row = QHBoxLayout()
        row.addWidget(reset_button)
        row.addStretch(1)
        row.addWidget(apply_button)
        return row

    def _entries(self) -> list[QListWidgetItem]:
        """Return all entries of the list."""
        return [self._list.item(row) for row in range(self._list.count())]

    def _search_values(self, text: str) -> None:
        """Show only the values that contain the text."""
        for entry in self._entries():
            entry.setHidden(text.casefold() not in entry.text().casefold())

    def _check_visible(self, state: Qt.CheckState) -> None:
        """Check or uncheck the values found by the search."""
        for entry in self._entries():
            if not entry.isHidden():
                entry.setCheckState(state)

    def _chosen_filter(self) -> ColumnFilter:
        """Return what the user entered."""
        unchecked = (entry for entry in self._entries() if entry.checkState() == Qt.CheckState.Unchecked)
        return ColumnFilter(
            hidden_values=frozenset(entry.data(Qt.ItemDataRole.UserRole) for entry in unchecked),
            contains=self._search.text().strip(),
        )

    def _finish(self, chosen: ColumnFilter) -> None:
        """Report the filter and close."""
        self.applied.emit(chosen)
        self.close()


def _value_entry(value: str, is_checked: bool) -> QListWidgetItem:
    """Return a checkable list entry."""
    entry = QListWidgetItem(value or tr("(leer)"))
    entry.setData(Qt.ItemDataRole.UserRole, value)
    entry.setFlags(entry.flags() | Qt.ItemFlag.ItemIsUserCheckable)
    entry.setCheckState(Qt.CheckState.Checked if is_checked else Qt.CheckState.Unchecked)
    return entry
