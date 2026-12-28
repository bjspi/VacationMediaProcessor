"""The files whose times are corrected, each with its old and its new time."""

from __future__ import annotations

from datetime import datetime, timedelta

from PyQt6.QtCore import QAbstractListModel, QModelIndex, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListView,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from ...core.i18n import tr
from ...core.models import AnalysisResult, AppSettings, MediaKind
from ...timestamps.correction import has_capture_time
from ..common.colors import Color
from ..common.form_rows import option_row
from ..common.painting import paint_play_mark, write_line
from ..common.row_previews import RowPreviews
from .picture import TIME_FORMAT, CapturedPicture, time_text
from .scope import Scope

COMBO_WIDTH = 210
TITLE_HEIGHT = 26
_PREVIEW_SIZE = QSize(56, 40)
_ROW_MARGIN = 6
_TEXT_GAP = 10
_LINE_GAP = 2
_SMALL_FONT_SCALE = 0.92
_MIN_LIST_HEIGHT = 110
_ROOT = QModelIndex()


class MovedFiles(QWidget):
    """Lets the user choose which files are corrected and shows what happens to them."""

    scopeChanged = pyqtSignal()

    def __init__(self, lead: AnalysisResult, scopes: list[Scope], settings: AppSettings) -> None:
        super().__init__()
        self._scopes = scopes
        self._shift_label = QLabel()
        self._shift_label.setObjectName("shiftLabel")
        self._lead_picture = CapturedPicture(settings)
        self._lead_picture.show_file(lead)
        self._scope_combo = QComboBox()
        self._scope_combo.addItems([scope.label for scope in scopes])
        self._scope_combo.setFixedWidth(COMBO_WIDTH)
        self._previews = RowPreviews(settings, self)
        self._previews.set_look(_PREVIEW_SIZE, is_whole=settings.table_previews_whole)
        self._model = _MovedFilesModel(self)
        self._model.show_files(self.results)
        self._view = QListView()
        self._view.setModel(self._model)
        self._view.setItemDelegate(_MovedFileDelegate(self._model, self._previews))
        self._view.setUniformItemSizes(True)
        self._view.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._view.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self._view.setMinimumHeight(_MIN_LIST_HEIGHT)
        self._view.verticalScrollBar().valueChanged.connect(self._previews.skip_waiting)
        self._previews.changed.connect(self._view.viewport().update)
        self._scope_combo.currentIndexChanged.connect(self._change_scope)
        title = QHBoxLayout()
        title.addWidget(section_title(tr("Dateien mit falscher Zeit")), 1)
        title.addWidget(self._shift_label)
        scope_row = QHBoxLayout()
        scope_row.addWidget(option_row(tr("Gilt für"), self._scope_combo))
        scope_row.addStretch(1)
        files = QVBoxLayout()
        files.addLayout(scope_row)
        files.addWidget(self._view, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(title)
        layout.addWidget(self._lead_picture, 1)
        layout.addLayout(files, 1)

    @property
    def results(self) -> list[AnalysisResult]:
        """Return the files the user wants to correct."""
        return self._scopes[self._scope_combo.currentIndex()].results

    def show_lead(self, is_shown: bool) -> None:
        """Show the first file large, to compare it with a reference."""
        self._lead_picture.setVisible(is_shown)

    def show_new_times(self, new_times: list[datetime | None]) -> None:
        """Show what the files of the scope get, in the same order; None leaves a file as it is."""
        self._model.show_new_times(new_times)
        shift = _common_shift(self.results, new_times)
        self._shift_label.setText(shift_text(shift) if shift else "")
        self._shift_label.setVisible(bool(self._shift_label.text()))

    def stop_previews(self) -> None:
        """Close all files, as the dialog is about to go."""
        self._previews.stop()
        self._lead_picture.stop()

    def _change_scope(self) -> None:
        """List other files."""
        self._model.show_files(self.results)
        self.scopeChanged.emit()


class _MovedFilesModel(QAbstractListModel):
    """Holds one file per row."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.results: list[AnalysisResult] = []
        self.new_times: list[datetime | None] = []

    def show_files(self, results: list[AnalysisResult]) -> None:
        """Show other files, whose new times are not known yet."""
        self.beginResetModel()
        self.results, self.new_times = results, [None] * len(results)
        self.endResetModel()

    def show_new_times(self, new_times: list[datetime | None]) -> None:
        """Show other times and stay at the same place of the list."""
        self.new_times = new_times
        self.dataChanged.emit(self.index(0), self.index(len(new_times) - 1))

    def rowCount(self, parent: QModelIndex = _ROOT) -> int:
        """Return the number of files."""
        return 0 if parent.isValid() else len(self.results)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        """Return the name, or the full path as tooltip."""
        item = self.results[index.row()].item
        if role == Qt.ItemDataRole.DisplayRole:
            return item.path.name
        if role == Qt.ItemDataRole.ToolTipRole:
            return str(item.relative_path)
        return None


class _MovedFileDelegate(QStyledItemDelegate):
    """Paints the preview, the name and below it the old and the new time."""

    def __init__(self, model: _MovedFilesModel, previews: RowPreviews) -> None:
        super().__init__(model)
        self._model = model
        self._previews = previews

    def sizeHint(self, _option: QStyleOptionViewItem, _index: QModelIndex) -> QSize:
        """Return the height of the preview with some air around it."""
        return QSize(0, _PREVIEW_SIZE.height() + 2 * _ROW_MARGIN)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        """Paint one file."""
        result, new_time = self._model.results[index.row()], self._model.new_times[index.row()]
        painter.save()
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        painter.setPen(QColor(Color.BORDER_SOFT.css))
        painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())
        area = option.rect.adjusted(_TEXT_GAP, _ROW_MARGIN, -_TEXT_GAP, -_ROW_MARGIN)
        picture = QRect(area.topLeft(), _PREVIEW_SIZE)
        painter.drawPixmap(picture, self._previews.picture(result.item))
        if result.item.kind == MediaKind.VIDEO:
            paint_play_mark(painter, QRectF(picture).center())
        self._paint_texts(painter, area.adjusted(picture.width() + _TEXT_GAP, 0, 0, 0), option.font, result, new_time)
        painter.restore()

    @staticmethod
    def _paint_texts(
        painter: QPainter, area: QRect, font: QFont, result: AnalysisResult, new_time: datetime | None
    ) -> None:
        """Write the name and the times, both lines together in the vertical middle."""
        name_font, time_font = QFont(font), QFont(font)
        name_font.setWeight(QFont.Weight.DemiBold)
        time_font.setPointSizeF(font.pointSizeF() * _SMALL_FONT_SCALE)
        name_height, time_height = QFontMetrics(name_font).height(), QFontMetrics(time_font).height()
        top = area.top() + (area.height() - name_height - _LINE_GAP - time_height) // 2
        name_line = QRect(area.left(), top, area.width(), name_height)
        write_line(painter, name_line, result.item.path.name, name_font, Color.TEXT_STRONG)
        time_line = QRect(area.left(), name_line.bottom() + 1 + _LINE_GAP, area.width(), time_height)
        old_text, new_text = time_text(result), f"{new_time:{TIME_FORMAT}}" if new_time is not None else ""
        write_line(painter, time_line, old_text, time_font, Color.TEXT_MUTED)
        if new_text and new_text != old_text:
            time_line.setLeft(time_line.left() + QFontMetrics(time_font).horizontalAdvance(old_text) + 1)
            write_line(painter, time_line, f"  →  {new_text}", time_font, Color.ACCENT)


def section_title(text: str) -> QLabel:
    """Return the title of a column. All have the same height, so that what is below them lines up."""
    title = QLabel(text)
    title.setObjectName("sectionTitle")
    title.setIndent(0)
    title.setFixedHeight(TITLE_HEIGHT)
    return title


def shift_text(shift: timedelta) -> str:
    """Say by how much a time moves, such as ``1 h 58 min 2 s später``."""
    minutes, seconds = divmod(round(abs(shift).total_seconds()), 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    day_text = tr("1 Tag") if days == 1 else tr("{days} Tage").format(days=days)
    units = ((days, day_text), (hours, f"{hours} h"), (minutes, f"{minutes} min"), (seconds, f"{seconds} s"))
    span = " ".join(text for number, text in units if number)
    if not span:
        return ""
    return (tr("{span} später") if shift > timedelta() else tr("{span} früher")).format(span=span)


def _common_shift(results: list[AnalysisResult], new_times: list[datetime | None]) -> timedelta | None:
    """Return by how much the files move, if it is the same for all of them."""
    shifts = {
        new_time - result.resolved.local_dt
        for result, new_time in zip(results, new_times, strict=True)
        if new_time is not None and has_capture_time(result)
    }
    return shifts.pop() if len(shifts) == 1 else None
