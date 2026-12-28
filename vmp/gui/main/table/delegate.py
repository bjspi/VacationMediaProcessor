"""Paints the rows of the media table: previews, two-line texts, pills and symbols."""

from __future__ import annotations

from PyQt6.QtCore import QModelIndex, QPoint, QPointF, QRect, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPolygonF
from PyQt6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem

from ....core.models import AppSettings, MediaKind, MediaPlan
from ....metadata import has_gps
from ...common.colors import Color
from ...common.icons import Icon, icon_pixmap
from ...common.row_previews import RowPreviews
from .cells import CONFIDENCE_DOTS, CellText, Pill, action_pills, status_pill
from .columns import Column
from .model import MediaTableModel

CELL_MARGIN = 10
_ROW_MARGIN = 8
_LINE_GAP = 1
_SMALL_FONT_SCALE = 0.88

_PREVIEW_MARGIN = 6
_PREVIEW_SHAPE = 1.4  # width divided by height
_PREVIEW_GAP = 10

_PILL_MARGIN = 9
_PILL_GAP = 5
_PILL_LINE_MARGIN = 3
_PILL_ICON_SIZE = 13
_PILL_ICON_GAP = 5
_PILL_OPACITY = 0.16

_PIN_SIZE = 17
_DOT_COUNT = 3
_DOT_RADIUS = 3.4
_DOT_DISTANCE = 10

_PLAY_CIRCLE_RADIUS = 9
_PLAY_CIRCLE_OPACITY = 0.55
_PLAY_TRIANGLE = QPolygonF([QPointF(-2.6, -4.2), QPointF(4.4, 0), QPointF(-2.6, 4.2)])

_LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


class MediaDelegate(QStyledItemDelegate):
    """Paints every cell by its column. With previews a row has two lines, otherwise one."""

    def __init__(self, model: MediaTableModel, previews: RowPreviews, settings: AppSettings) -> None:
        super().__init__(model)
        self._model = model
        self._previews = previews
        self._settings = settings
        self.set_font(QFont())

    # -- sizes --------------------------------------------------------------- #

    def set_font(self, font: QFont) -> None:
        """Derive all fonts and sizes from the font of the table."""
        self._font = QFont(font)
        self._strong_font = QFont(font)
        self._strong_font.setWeight(QFont.Weight.DemiBold)
        self._small_font = QFont(font)
        self._small_font.setPointSizeF(font.pointSizeF() * _SMALL_FONT_SCALE)
        self._pill_font = QFont(self._small_font)
        self._pill_font.setWeight(QFont.Weight.DemiBold)
        self._metrics = QFontMetrics(self._font)
        self._strong_metrics = QFontMetrics(self._strong_font)
        self._small_metrics = QFontMetrics(self._small_font)
        self._pill_metrics = QFontMetrics(self._pill_font)
        height = self.row_height() - 2 * _PREVIEW_MARGIN
        self._preview_size = QSize(round(height * _PREVIEW_SHAPE), height)
        self._previews.set_look(self._preview_size, is_whole=self._settings.table_previews_whole)

    def row_height(self) -> int:
        """Return the height every row needs."""
        lines = self._pill_height()
        if self._settings.table_previews:
            lines = self._strong_metrics.height() + _LINE_GAP + self._small_metrics.height()
        return lines + 2 * _ROW_MARGIN

    def _pill_height(self) -> int:
        """Return the height of a pill."""
        return self._pill_metrics.height() + 2 * _PILL_LINE_MARGIN

    def content_width(self, row: int, column: Column) -> int:
        """Return the width a cell needs to show everything."""
        return 2 * CELL_MARGIN + self._inner_width(row, column)

    def _inner_width(self, row: int, column: Column) -> int:
        """Return the width of what is painted into a cell."""
        plan = self._model.plan(row)
        match column:
            case Column.STATUS:
                return self._pill_width(status_pill(plan))
            case Column.ACTION if plan.actions:
                pills = action_pills(plan, self._settings)
                return sum(map(self._pill_width, pills)) + _PILL_GAP * (len(pills) - 1)
            case Column.GPS:
                return _PIN_SIZE
            case Column.CONFIDENCE:
                return _DOT_COUNT * _DOT_DISTANCE
            case Column.FILE if self._settings.table_previews:
                return self._preview_size.width() + _PREVIEW_GAP + self._text_width(self._model.text(row, column))
            case _:
                return self._text_width(self._model.text(row, column))

    def _text_width(self, text: CellText) -> int:
        """Return the width of a text; its detail is below it, or beside it in rows with one line."""
        main = _advance(self._strong_metrics, text.main)
        detail = _advance(self._small_metrics, text.detail) if text.detail else 0
        if self._settings.table_previews or not detail:
            return max(main, detail)
        return main + CELL_MARGIN + detail

    def _pill_width(self, pill: Pill) -> int:
        """Return the width of a pill."""
        icon = _PILL_ICON_SIZE + _PILL_ICON_GAP if pill.icon else 0
        return _advance(self._pill_metrics, pill.text) + icon + 2 * _PILL_MARGIN

    # -- painting ------------------------------------------------------------ #

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        """Paint one cell."""
        row, column = index.row(), Column(index.column())
        plan = self._model.plan(row)
        painter.save()
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        # Covers the edge of the cell before, as rounding leaves a gap in between on scaled screens.
        background = option.rect.adjusted(-1, 0, 0, 0)
        painter.fillRect(background, QColor((Color.SELECTION if is_selected else Color.SURFACE).css))
        painter.setPen(QColor(Color.BORDER_SOFT.css))
        painter.drawLine(background.bottomLeft(), background.bottomRight())
        painter.setClipRect(option.rect)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        area = option.rect.adjusted(CELL_MARGIN, 0, -CELL_MARGIN, 0)
        match column:
            case Column.STATUS:
                self._paint_pills(painter, area, [status_pill(plan)])
            case Column.ACTION if plan.actions:
                self._paint_pills(painter, area, action_pills(plan, self._settings))
            case Column.GPS:
                self._paint_pin(painter, area, has_gps(plan.analysis.metadata.tags))
            case Column.CONFIDENCE:
                self._paint_dots(painter, area, *CONFIDENCE_DOTS[plan.analysis.resolved.confidence])
            case Column.FILE if self._settings.table_previews:
                text_area = self._paint_preview(painter, area, plan)
                self._paint_text(painter, text_area, self._model.text(row, column), is_strong=True)
            case Column.FILE | Column.DATE:
                self._paint_text(painter, area, self._model.text(row, column), is_strong=True)
            case Column.SIZE:
                self._paint_text(painter, area, self._model.text(row, column), alignment=_RIGHT)
            case _:
                self._paint_text(painter, area, self._model.text(row, column))
        painter.restore()

    def _paint_text(
        self,
        painter: QPainter,
        area: QRect,
        text: CellText,
        *,
        is_strong: bool = False,
        alignment: Qt.AlignmentFlag = _LEFT,
    ) -> None:
        """Write a text with its detail below it, or beside it in rows with one line."""
        font, color = (self._strong_font, Color.TEXT_STRONG) if is_strong else (self._font, Color.TEXT)
        if not text.detail:
            _write(painter, area, text.main, font, color, alignment)
            return
        if not self._settings.table_previews:
            detail_width = _advance(self._small_metrics, text.detail)
            _write(painter, area.adjusted(0, 0, -detail_width - CELL_MARGIN, 0), text.main, font, color, alignment)
            _write(painter, area, text.detail, self._small_font, Color.TEXT_MUTED, _RIGHT)
            return
        main_height, detail_height = self._strong_metrics.height(), self._small_metrics.height()
        top = area.top() + (area.height() - main_height - _LINE_GAP - detail_height) // 2
        main_line = QRect(area.left(), top, area.width(), main_height)
        detail_line = QRect(area.left(), top + main_height + _LINE_GAP, area.width(), detail_height)
        _write(painter, main_line, text.main, font, color, alignment)
        _write(painter, detail_line, text.detail, self._small_font, Color.TEXT_MUTED, alignment)

    def _paint_pills(self, painter: QPainter, area: QRect, pills: list[Pill]) -> None:
        """Paint pills side by side; a number says how many did not fit."""
        left = area.left()
        for position, pill in enumerate(pills):
            width = min(self._pill_width(pill), area.width())
            if position and left + width > area.right():
                rest = QRect(left, area.top(), area.right() - left, area.height())
                _write(painter, rest, f"+{len(pills) - position}", self._pill_font, Color.TEXT_MUTED)
                return
            self._paint_pill(painter, QRect(left, area.top(), width, area.height()), pill)
            left += width + _PILL_GAP

    def _paint_pill(self, painter: QPainter, area: QRect, pill: Pill) -> None:
        """Paint a pill in the vertical middle of an area."""
        height = self._pill_height()
        shape = QRectF(area.left(), area.top() + (area.height() - height) // 2, area.width(), height)
        background = QColor(pill.color.css)
        background.setAlphaF(_PILL_OPACITY)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(background)
        painter.drawRoundedRect(shape, height / 2, height / 2)
        text_area = area.adjusted(_PILL_MARGIN, 0, -_PILL_MARGIN, 0)
        if pill.icon is not None:
            _paint_icon(painter, text_area, pill.icon, pill.color, _PILL_ICON_SIZE)
            text_area.adjust(_PILL_ICON_SIZE + _PILL_ICON_GAP, 0, 0, 0)
        _write(painter, text_area, pill.text, self._pill_font, pill.color)

    def _paint_preview(self, painter: QPainter, area: QRect, plan: MediaPlan) -> QRect:
        """Paint the preview at the left and return the area that is left for the text."""
        item = plan.analysis.item
        place = QRect(area.topLeft() + QPoint(0, _PREVIEW_MARGIN), self._preview_size)
        painter.drawPixmap(place, self._previews.picture(item))
        if item.kind == MediaKind.VIDEO:
            _paint_play_mark(painter, QRectF(place).center())
        return area.adjusted(place.width() + _PREVIEW_GAP, 0, 0, 0)

    @staticmethod
    def _paint_pin(painter: QPainter, area: QRect, is_known: bool) -> None:
        """Paint a map pin, which is barely visible if there is no position."""
        _paint_icon(painter, area, Icon.GPS, Color.SUCCESS if is_known else Color.BORDER, _PIN_SIZE)

    @staticmethod
    def _paint_dots(painter: QPainter, area: QRect, filled: int, color: Color) -> None:
        """Paint how reliable the date is as a number of filled dots."""
        painter.setPen(Qt.PenStyle.NoPen)
        for number in range(_DOT_COUNT):
            painter.setBrush(QColor((color if number < filled else Color.BORDER).css))
            center = QPointF(area.left() + _DOT_RADIUS + number * _DOT_DISTANCE, QRectF(area).center().y())
            painter.drawEllipse(center, _DOT_RADIUS, _DOT_RADIUS)


def _advance(metrics: QFontMetrics, text: str) -> int:
    """Return the width a text needs. Qt rounds it down, and the text would then be shortened."""
    return metrics.horizontalAdvance(text) + 1


def _write(
    painter: QPainter, area: QRect, text: str, font: QFont, color: Color, alignment: Qt.AlignmentFlag = _LEFT
) -> None:
    """Write as much of a line as fits."""
    painter.setFont(font)
    painter.setPen(QColor(color.css))
    shortened = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, area.width())
    painter.drawText(area, alignment, shortened)


def _paint_icon(painter: QPainter, area: QRect, icon: Icon, color: Color, size: int) -> None:
    """Paint an icon at the left of an area, vertically centered."""
    picture = icon_pixmap(icon, color, size, painter.device().devicePixelRatioF())
    painter.drawPixmap(QRect(area.left(), area.top() + (area.height() - size) // 2, size, size), picture)


def _paint_play_mark(painter: QPainter, center: QPointF) -> None:
    """Paint the mark that tells videos from pictures."""
    shade = QColor(Color.PHOTO_BACKGROUND.css)
    shade.setAlphaF(_PLAY_CIRCLE_OPACITY)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(shade)
    painter.drawEllipse(center, _PLAY_CIRCLE_RADIUS, _PLAY_CIRCLE_RADIUS)
    painter.setBrush(QColor(Color.ON_COLOR.css))
    painter.drawPolygon(_PLAY_TRIANGLE.translated(center))
