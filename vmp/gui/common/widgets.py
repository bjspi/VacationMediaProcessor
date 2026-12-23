"""Reusable custom widgets."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QResizeEvent
from PyQt6.QtWidgets import QLabel, QPushButton

_MAX_BADGE_COUNT = 99
_BADGE_HEIGHT = 18
_BADGE_PADDING = 6
_MAX_BADGE_WIDTH = 28


class BadgeHeaderButton(QPushButton):
    """Compact header button with an overlaid numeric badge."""

    def __init__(self) -> None:
        super().__init__()
        self._badge = QLabel(self)
        self._badge.setObjectName("badgeBubble")
        self._badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.set_count(0)

    def set_count(self, count: int) -> None:
        """Show a number on the button; zero hides the bubble.

        The bubble is never wider than fits on the button, so large numbers are capped.
        """
        self._badge.setText(str(count) if count <= _MAX_BADGE_COUNT else f"{_MAX_BADGE_COUNT}+")
        self._badge.setVisible(count > 0)
        self._badge.adjustSize()
        width = self._badge.sizeHint().width() + _BADGE_PADDING
        self._badge.setFixedSize(min(max(width, _BADGE_HEIGHT), _MAX_BADGE_WIDTH), _BADGE_HEIGHT)
        self._position_badge()

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Keep the badge pinned to the top-right corner."""
        super().resizeEvent(event)
        self._position_badge()

    def _position_badge(self) -> None:
        """Place the badge in the top-right corner, growing leftward over the icon."""
        badge = self._badge
        # Right-align to the button's right edge so a wider bubble extends left
        # over the icon instead of spilling past the right edge.
        x = max(0, self.width() - badge.width())
        badge.move(x, 0)
        badge.raise_()
