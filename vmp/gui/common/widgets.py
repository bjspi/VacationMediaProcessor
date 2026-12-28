"""Reusable custom widgets."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import QChildEvent, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QResizeEvent
from PyQt6.QtWidgets import QLabel, QMenu, QPushButton, QToolButton, QWidget

from .colors import Color
from .icons import Icon, themed_icon

_ICON_SIZE = QSize(21, 21)

_MAX_BADGE_COUNT = 99
_BADGE_HEIGHT = 18
_BADGE_PADDING = 6
_MAX_BADGE_WIDTH = 28
# How far the bubble reaches over the icon from the right.
_BADGE_OVERLAP = 7


class ActionButton(QToolButton):
    """Button with an icon above its name; the name can be left out where space is short."""

    def __init__(self, text: str, icon: Icon, tooltip: str, color: Color = Color.TEXT) -> None:
        super().__init__()
        self.setText(text)
        self.setIcon(themed_icon(icon, color))
        self.setIconSize(_ICON_SIZE)
        self.setToolTip(tooltip)
        self.show_name(True)

    def show_name(self, is_shown: bool) -> None:
        """Show the name below the icon, or only the icon."""
        styles = Qt.ToolButtonStyle
        self.setToolButtonStyle(styles.ToolButtonTextUnderIcon if is_shown else styles.ToolButtonIconOnly)


class BadgeButton(ActionButton):
    """Action button with a number in a bubble at its icon; it looks faded while there is nothing to do."""

    def __init__(self, text: str, icon: Icon, tooltip: str) -> None:
        super().__init__(text, icon, tooltip)
        self._icon = icon
        self._badge = QLabel(self)
        self._badge.setObjectName("badgeBubble")
        self._badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.set_count(0)

    def set_count(self, count: int) -> None:
        """Show a number on the button; zero hides the bubble and fades the button, which still works.

        The bubble is never wider than fits on the button, so large numbers are capped.
        """
        self._fade(count == 0)
        self._badge.setText(str(count) if count <= _MAX_BADGE_COUNT else f"{_MAX_BADGE_COUNT}+")
        self._badge.setVisible(count > 0)
        self._badge.adjustSize()
        width = self._badge.sizeHint().width() + _BADGE_PADDING
        self._badge.setFixedSize(min(max(width, _BADGE_HEIGHT), _MAX_BADGE_WIDTH), _BADGE_HEIGHT)
        self._place_badge()

    def _fade(self, is_faded: bool) -> None:
        """Paint icon and name in a lighter color, or in the usual one."""
        self.setIcon(themed_icon(self._icon, Color.TEXT_FADED if is_faded else Color.TEXT))
        self.setProperty("faded", is_faded)
        self.style().polish(self)  # Style sheets do not notice changed properties on their own.

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Keep the bubble at the icon."""
        super().resizeEvent(event)
        self._place_badge()

    def _place_badge(self) -> None:
        """Put the bubble at the top right of the icon, but never outside the button."""
        beside_icon = (self.width() + _ICON_SIZE.width()) // 2 - _BADGE_OVERLAP
        self._badge.move(max(0, min(beside_icon, self.width() - self._badge.width())), 0)


class CardButton(QPushButton):
    """Button that shows a layout of its own instead of a text."""

    def sizeHint(self) -> QSize:
        """Return the size of the contents; a push button would only count its own text."""
        return self.layout().sizeHint()

    def minimumSizeHint(self) -> QSize:
        """Let the contents be cut off instead of making the window wider."""
        return QSize(0, self.sizeHint().height())

    def childEvent(self, event: QChildEvent) -> None:
        """Let clicks on the contents reach the button."""
        super().childEvent(event)
        child = event.child()
        if event.added() and isinstance(child, QWidget):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


class OptionsMenu(QMenu):
    """Menu for trying out several options; it stays open until the user clicks beside it or presses Esc."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        # The click that closes the menu does nothing else. On the button that opened it, it would open it again.
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay)

    def add_option(self, text: str, is_on: bool, switched: Callable[[bool], None]) -> QAction:
        """Add an entry with a check mark."""
        action = self.addAction(text)
        action.setCheckable(True)
        action.setChecked(is_on)
        action.toggled.connect(switched)
        return action

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """Trigger the clicked entry; the menu itself would close as well."""
        self._trigger(self.actionAt(event.position().toPoint()))

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Let the keys for choosing an entry do the same as a click."""
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._trigger(self.activeAction())
        else:
            super().keyPressEvent(event)

    @staticmethod
    def _trigger(action: QAction | None) -> None:
        """Trigger an entry, if there is one; disabled ones ignore it."""
        if action is not None:
            action.trigger()


class ElidedLabel(QLabel):
    """One line of text that is shortened with an ellipsis instead of demanding its full width."""

    def minimumSizeHint(self) -> QSize:
        """Let the layout make the label as narrow as necessary."""
        return QSize(0, super().minimumSizeHint().height())

    def paintEvent(self, _event: QPaintEvent) -> None:
        """Paint as much of the text as fits."""
        painter = QPainter(self)
        self.drawFrame(painter)
        area = self.contentsRect()
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, area.width())
        painter.drawText(area, self.alignment(), text)


class ClickableLabel(ElidedLabel):
    """Label that reports a click."""

    clicked = pyqtSignal()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """Report the click of the left button."""
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
