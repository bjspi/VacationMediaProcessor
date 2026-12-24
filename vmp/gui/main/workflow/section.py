"""A part of the workflow sidebar that opens with a click and otherwise only shows a summary."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ...common.colors import Color
from ...common.icons import Icon, icon_pixmap
from ...common.widgets import CardButton, ElidedLabel

_ICON_SIZE = 18
_ARROW_SIZE = 15


class SectionHeader(CardButton):
    """Icon, title and summary of a section, and an arrow that shows whether it is open."""

    def __init__(self, icon: Icon, title: str) -> None:
        super().__init__()
        self.setObjectName("sectionHeader")
        self.setCheckable(True)
        self.setAccessibleName(title)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        picture = QLabel()
        picture.setPixmap(icon_pixmap(icon, Color.ACCENT, _ICON_SIZE, self.devicePixelRatioF()))
        title_label = QLabel(title)
        title_label.setObjectName("sectionTitle")
        self._summary = ElidedLabel()
        self._summary.setObjectName("sectionSummary")
        self._arrow = QLabel()
        texts = QVBoxLayout()
        texts.setSpacing(1)
        texts.addWidget(title_label)
        texts.addWidget(self._summary)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(12)
        row.addWidget(picture)
        row.addLayout(texts, 1)
        row.addWidget(self._arrow)
        self.toggled.connect(self._show_arrow)
        self._show_arrow(False)

    def show_summary(self, text: str) -> None:
        """Show what is set inside."""
        self._summary.setText(text)

    def _show_arrow(self, is_open: bool) -> None:
        """Point down while the section is open."""
        icon = Icon.MORE if is_open else Icon.CLOSED
        self._arrow.setPixmap(icon_pixmap(icon, Color.TEXT_FAINT, _ARROW_SIZE, self.devicePixelRatioF()))


class Section(QFrame):
    """A header with options below it."""

    def __init__(self, icon: Icon, title: str, options: QWidget) -> None:
        super().__init__()
        self.header = SectionHeader(icon, title)
        self._body = QWidget()
        body_layout = QVBoxLayout(self._body)
        body_layout.setContentsMargins(14, 4, 14, 14)
        body_layout.addWidget(options)
        self._body.hide()
        self.header.toggled.connect(self._body.setVisible)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.header)
        layout.addWidget(self._body)
