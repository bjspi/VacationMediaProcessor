"""An on/off switch."""

from __future__ import annotations

from PyQt6.QtCore import QPoint, QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PyQt6.QtWidgets import QCheckBox, QSizePolicy

from .colors import Color

_TRACK_SIZE = QSize(34, 19)
_KNOB_MARGIN = 3
_FOCUS_LINE_WIDTH = 1.5


class Switch(QCheckBox):
    """Checkbox without a text that looks like a switch."""

    def __init__(self, is_on: bool) -> None:
        super().__init__()
        self.setChecked(is_on)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self) -> QSize:
        """Return the size of the track."""
        return _TRACK_SIZE

    def minimumSizeHint(self) -> QSize:
        """Return the size of the track."""
        return _TRACK_SIZE

    def hitButton(self, position: QPoint) -> bool:
        """Accept clicks everywhere; a checkbox would only accept its box."""
        return self.rect().contains(position)

    def paintEvent(self, _event: QPaintEvent) -> None:
        """Paint track and knob."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(QPointF(0, 0), QRectF(self.rect()).size())
        radius = track.height() / 2
        is_visibly_focused = self.hasFocus() and self.isEnabled()
        painter.setPen(QPen(QColor(Color.TEXT.css), _FOCUS_LINE_WIDTH) if is_visibly_focused else Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._track_color().css))
        painter.drawRoundedRect(track.adjusted(1, 1, -1, -1), radius - 1, radius - 1)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor((Color.ON_COLOR if self.isEnabled() else Color.TEXT_DISABLED).css))
        knob_x = track.right() - radius if self.isChecked() else radius
        painter.drawEllipse(QPointF(knob_x, radius), radius - _KNOB_MARGIN, radius - _KNOB_MARGIN)

    def _track_color(self) -> Color:
        """Return the color of the track for the current state."""
        if not self.isEnabled():
            return Color.CONTROL_HOVER
        return Color.ACCENT if self.isChecked() else Color.BORDER_STRONG
