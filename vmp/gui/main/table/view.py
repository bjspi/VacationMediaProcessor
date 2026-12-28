"""The media table as the main window uses it.

Every column is either automatic or belongs to the user. Automatic columns share the space
that is available and follow the size of the window. A column whose edge was dragged keeps
exactly this width, also after a restart, until the edge is double-clicked.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial
from pathlib import Path

from PyQt6.QtCore import QItemSelection, QItemSelectionModel, QMimeData, QPoint, QRect, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QDrag,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QResizeEvent,
)
from PyQt6.QtWidgets import QTableView

from ....core.i18n import tr
from ....core.models import AppSettings, MediaPlan
from ....timestamps.correction import has_capture_time
from ...common.colors import Color
from ...common.icons import Icon, icon_pixmap
from ...common.row_previews import RowPreviews
from ...common.widgets import OptionsMenu
from ..file_groups import FileGroup, groups_of
from .columns import COLUMNS, Column, fit_widths
from .delegate import MediaDelegate
from .filter import ColumnFilter, FilterHeader, FilterPopup
from .model import MediaTableModel

# Enough rows to know how wide the contents are, few enough for huge folders.
_MEASURED_ROWS = 400
# During a scan every file changes its row; adapting to each of them would be too slow.
_ADAPT_DELAY_MS = 250

# Only marks a drag as one of the table; what is dragged are the selected rows.
_FILES_MIME_TYPE = "application/x-vmp-files"
_DRAG_ICON_SIZE = 28
_DROP_FRAME_WIDTH = 2


class MediaTable(QTableView):
    """Shows the plans, hides what the column filters exclude and fits the columns to its width."""

    removalRequested = pyqtSignal()
    rowsSelected = pyqtSignal()
    droppedOnFile = pyqtSignal(int, int)  # row that was dragged, row it was dropped on

    def __init__(self, settings: AppSettings) -> None:
        super().__init__()
        self._settings = settings
        self._is_fitting = False
        self._filters: dict[Column, ColumnFilter] = {}
        self._group = FileGroup.ALL
        self._wanted_widths: dict[Column, int] = {}
        self._drop_row: int | None = None
        self._adapt_timer = QTimer(self)
        self._adapt_timer.setSingleShot(True)
        self._adapt_timer.setInterval(_ADAPT_DELAY_MS)
        self._adapt_timer.timeout.connect(self._adapt_to_contents)
        self._model = MediaTableModel(settings, self)
        self.setModel(self._model)
        self.previews = RowPreviews(settings, self)
        self.previews.changed.connect(self.viewport().update)
        self.verticalScrollBar().valueChanged.connect(self.previews.skip_waiting)
        self._delegate = MediaDelegate(self._model, self.previews, settings)
        self.setItemDelegate(self._delegate)
        self.selectionModel().selectionChanged.connect(self.rowsSelected)
        self._header = FilterHeader(self)
        self._header.sectionClicked.connect(self._open_filter)
        self._header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._header.customContextMenuRequested.connect(
            lambda position: self.open_view_menu(self._header.mapToGlobal(position))
        )
        self.setHorizontalHeader(self._header)
        self._header.sectionResized.connect(self._column_resized)
        self._header.sectionHandleDoubleClicked.connect(self._fit_automatically)
        self.verticalHeader().hide()
        self.setShowGrid(False)
        self.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.setVerticalScrollMode(QTableView.ScrollMode.ScrollPerPixel)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.apply_font_size(settings.table_font_size)

    # -- contents ------------------------------------------------------------ #

    def show_plans(self, plans: list[MediaPlan], original_sizes: Mapping[Path, int]) -> None:
        """Show these plans; sizes from before processing are added to finished files."""
        self._model.show_plans(plans, original_sizes)
        self._adapt_to_contents()

    def update_row(self, row: int, plan: MediaPlan) -> None:
        """Show another plan, or the current state of a changed one, in a row."""
        self._model.update_row(row, plan)
        if not self._adapt_timer.isActive():
            self._adapt_timer.start()

    def _adapt_to_contents(self) -> None:
        """Fit columns and filters to texts that have changed."""
        self._measure_contents()
        if self._filters or self._group != FileGroup.ALL:
            self._apply_filters()

    def text(self, row: int, column: Column) -> str:
        """Return the text of a cell without its less important part."""
        return self._model.text(row, column).main

    def selected_rows(self) -> list[int]:
        """Return the selected rows; those hidden by a filter do not count."""
        return sorted(
            index.row() for index in self.selectionModel().selectedRows() if not self.isRowHidden(index.row())
        )

    def take_over_view(self, previous: MediaTable, has_same_texts: bool) -> None:
        """Filter and select like another table with the same files.

        Filters contain texts of cells, so in another language they would hide the wrong files.
        """
        if has_same_texts:
            self._filters = dict(previous._filters)
            self._apply_filters()
        selection = QItemSelection()
        for row in previous.selected_rows():
            selection.select(self._model.index(row, 0), self._model.index(row, 0))
        flags = QItemSelectionModel.SelectionFlag
        current = self._model.index(previous.currentIndex().row(), 0)
        self.selectionModel().setCurrentIndex(current, flags.NoUpdate)
        self.selectionModel().select(selection, flags.ClearAndSelect | flags.Rows)

    # -- size of text and columns -------------------------------------------- #

    def apply_font_size(self, size: int) -> None:
        """Change the size of all texts and fit the height of the rows, which also depends on the previews."""
        # The style sheet of the window sets a font size too, which setFont cannot override.
        self.setStyleSheet(f"QTableView, QHeaderView::section {{ font-size: {size}pt; }}")
        self.ensurePolished()
        self._delegate.set_font(self.font())
        self.verticalHeader().setDefaultSectionSize(self._delegate.row_height())
        self._measure_contents()

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Fit the columns to the new width."""
        super().resizeEvent(event)
        self._fit_columns()

    def _measure_contents(self) -> None:
        """Find out how much space each column wants."""
        self._wanted_widths = {column: self._wanted_width(column) for column in Column}
        self._fit_columns()

    def _wanted_width(self, column: Column) -> int:
        """Return the width of the title or of the widest cell among the first rows."""
        rows = range(min(self._model.rowCount(), _MEASURED_ROWS))
        cells = [self._delegate.content_width(row, column) for row in rows]
        return max([self._header.sectionSizeFromContents(column).width(), *cells])

    def _fit_columns(self) -> None:
        """Hide what the user hid and distribute the remaining width over the automatic columns."""
        shown = [column for column in Column if self._is_shown(column)]
        chosen = {
            column: self._settings.table_column_widths[column.name]
            for column in shown
            if column.name in self._settings.table_column_widths
        }
        wanted = {column: self._wanted_widths[column] for column in shown if column not in chosen}
        automatic = fit_widths(wanted, self.viewport().width() - sum(chosen.values()))
        self._is_fitting = True
        for column in Column:
            self.setColumnHidden(column, column not in shown)
        for column, width in (chosen | automatic).items():
            self.setColumnWidth(column, width)
        self._is_fitting = False

    # -- choices of the user about columns ----------------------------------- #

    def _is_shown(self, column: Column) -> bool:
        """Return whether the user wants to see a column."""
        return column.name not in self._settings.table_hidden_columns

    def _column_resized(self, section: int, _old_width: int, width: int) -> None:
        """Keep the width of a column whose edge was dragged; the automatic ones give way."""
        if not self._is_fitting:
            self._settings.table_column_widths[Column(section).name] = width
            self._fit_columns()

    def _fit_automatically(self, section: int) -> None:
        """Forget the width the user chose for a column."""
        self._settings.table_column_widths.pop(Column(section).name, None)
        self._fit_columns()

    def _fit_all_automatically(self) -> None:
        """Forget all widths the user chose."""
        self._settings.table_column_widths.clear()
        self._fit_columns()

    def show_column(self, column: Column, is_shown: bool) -> None:
        """Show or hide a column. A hidden one cannot filter, because nobody would notice."""
        if is_shown == self._is_shown(column):
            return
        if is_shown:
            self._settings.table_hidden_columns.remove(column.name)
        else:
            self._settings.table_hidden_columns.append(column.name)
            self._set_filter(column, ColumnFilter())
        self._fit_columns()

    def open_view_menu(self, position: QPoint) -> None:
        """Offer at a place on the screen to change columns and previews."""
        settings = self._settings
        menu = OptionsMenu(self)
        columns = {
            column: menu.add_option(tr(spec.title), self._is_shown(column), partial(self.show_column, column))
            for column, spec in COLUMNS.items()
        }
        menu.addSeparator()
        menu.add_option(tr("Vorschaubilder"), settings.table_previews, self._show_previews)
        whole_action = menu.add_option(
            tr("Hoch- und Querformat zeigen"), settings.table_previews_whole, self._show_whole_previews
        )
        menu.addSeparator()
        reset_action = menu.addAction(tr("Alle Breiten automatisch anpassen"))
        reset_action.triggered.connect(self._fit_all_automatically)

        def update_availability() -> None:
            """Disable what has no effect at the moment, and hiding the last column."""
            shown = [column for column in Column if self._is_shown(column)]
            for column, action in columns.items():
                action.setEnabled(shown != [column])
            whole_action.setEnabled(settings.table_previews)
            reset_action.setEnabled(bool(settings.table_column_widths))

        update_availability()
        menu.triggered.connect(lambda _action: update_availability())
        menu.exec(position)
        menu.deleteLater()

    def _show_previews(self, are_shown: bool) -> None:
        """Switch between high rows with previews and rows with one line."""
        self._settings.table_previews = are_shown
        self.apply_font_size(self._settings.table_font_size)

    def _show_whole_previews(self, are_whole: bool) -> None:
        """Switch between whole pictures and their middle, cut to one shape."""
        self._settings.table_previews_whole = are_whole
        self.apply_font_size(self._settings.table_font_size)

    # -- filters ------------------------------------------------------------- #

    def show_group(self, group: FileGroup) -> None:
        """Show only the files of a group, as far as the column filters let them through."""
        self._group = group
        self._apply_filters()

    def _apply_filters(self) -> None:
        """Hide the rows that do not match the group and all column filters."""
        for row in range(self._model.rowCount()):
            self.setRowHidden(row, not self._is_accepted(row))
        self._header.mark_filtered(frozenset(self._filters))

    def _is_accepted(self, row: int) -> bool:
        """Return whether a row matches the group and all column filters."""
        return self._group in groups_of(self._model.plan(row)) and all(
            chosen.accepts(self.text(row, column)) for column, chosen in self._filters.items()
        )

    def _open_filter(self, section: int) -> None:
        """Let the user filter the clicked column."""
        column = Column(section)
        values = {self.text(row, column) for row in range(self._model.rowCount())}
        current = self._filters.get(column, ColumnFilter())
        popup = FilterPopup(self, tr(COLUMNS[column].title), sorted(values, key=str.casefold), current)
        popup.applied.connect(lambda chosen: self._set_filter(column, chosen))
        position = QPoint(self._header.sectionViewportPosition(column), self._header.height())
        popup.exec(self._header.mapToGlobal(position))
        popup.deleteLater()

    def _set_filter(self, column: Column, chosen: ColumnFilter) -> None:
        """Replace the filter of a column; an empty one removes it."""
        if chosen:
            self._filters[column] = chosen
        else:
            self._filters.pop(column, None)
        self._apply_filters()

    # -- dragging files onto a file with the right time ----------------------- #

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Let selected files be dragged; over all others, dragging the mouse still selects."""
        index = self.indexAt(event.position().toPoint())
        self.setDragEnabled(index.isValid() and self.selectionModel().isSelected(index))
        super().mousePressEvent(event)

    def startDrag(self, _actions: Qt.DropAction) -> None:
        """Drag the selected files, with a clock at the mouse pointer."""
        data = QMimeData()
        data.setData(_FILES_MIME_TYPE, b"")
        drag = QDrag(self)
        drag.setMimeData(data)
        drag.setPixmap(icon_pixmap(Icon.WAITING, Color.ACCENT, _DRAG_ICON_SIZE, self.devicePixelRatioF()))
        drag.exec(Qt.DropAction.LinkAction)
        self._mark_drop_row(None)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        """Accept files of this table; the window takes care of folders."""
        if event.mimeData().hasFormat(_FILES_MIME_TYPE):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        """Mark the file below the mouse if it can be the reference."""
        # Scrolls at the edges.
        super().dragMoveEvent(event)
        row = self._reference_row(event.position().toPoint())
        self._mark_drop_row(row)
        event.setAccepted(row is not None)

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        """Remove the mark."""
        super().dragLeaveEvent(event)
        self._mark_drop_row(None)

    def dropEvent(self, event: QDropEvent) -> None:
        """Report which file is the reference for the dragged ones."""
        row = self._reference_row(event.position().toPoint())
        # Ends the scrolling; the model itself accepts no data.
        super().dropEvent(event)
        self._mark_drop_row(None)
        if row is not None:
            event.acceptProposedAction()
            self.droppedOnFile.emit(self.currentIndex().row(), row)

    def _reference_row(self, position: QPoint) -> int | None:
        """Return the row at a position if its file has a time and is not dragged itself."""
        index = self.indexAt(position)
        if not index.isValid() or self.selectionModel().isSelected(index):
            return None
        return index.row() if has_capture_time(self._model.plan(index.row()).analysis) else None

    def _mark_drop_row(self, row: int | None) -> None:
        """Show which file would become the reference."""
        if row != self._drop_row:
            self._drop_row = row
            self.viewport().update()

    def paintEvent(self, event: QPaintEvent) -> None:
        """Paint the table and a frame around the file below a drag."""
        super().paintEvent(event)
        if self._drop_row is None:
            return
        top = self.rowViewportPosition(self._drop_row)
        area = QRect(0, top, self.viewport().width(), self.rowHeight(self._drop_row))
        painter = QPainter(self.viewport())
        painter.setPen(QPen(QColor(Color.ACCENT.css), _DROP_FRAME_WIDTH))
        painter.drawRect(area.adjusted(1, 1, -2, -2))

    # -- keyboard ------------------------------------------------------------ #

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Let Delete take the selected files out of the list."""
        if event.key() == Qt.Key.Key_Delete:
            self.removalRequested.emit()
        else:
            super().keyPressEvent(event)
