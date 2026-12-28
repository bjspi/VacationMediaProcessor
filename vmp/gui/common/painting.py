"""Painting that rows of tables and lists have in common."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRect, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPolygonF

from .colors import Color

ALIGN_LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter

_PLAY_CIRCLE_RADIUS = 9
_PLAY_CIRCLE_OPACITY = 0.55
_PLAY_TRIANGLE = QPolygonF([QPointF(-2.6, -4.2), QPointF(4.4, 0), QPointF(-2.6, 4.2)])


def write_line(
    painter: QPainter, area: QRect, text: str, font: QFont, color: Color, alignment: Qt.AlignmentFlag = ALIGN_LEFT
) -> None:
    """Write as much of a line as fits."""
    painter.setFont(font)
    painter.setPen(QColor(color.css))
    shortened = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, area.width())
    painter.drawText(area, alignment, shortened)


def paint_play_mark(painter: QPainter, center: QPointF) -> None:
    """Paint the mark that tells videos from pictures."""
    shade = QColor(Color.PHOTO_BACKGROUND.css)
    shade.setAlphaF(_PLAY_CIRCLE_OPACITY)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(shade)
    painter.drawEllipse(center, _PLAY_CIRCLE_RADIUS, _PLAY_CIRCLE_RADIUS)
    painter.setBrush(QColor(Color.ON_COLOR.css))
    painter.drawPolygon(_PLAY_TRIANGLE.translated(center))
