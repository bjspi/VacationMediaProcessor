"""Controls beside the lasso map: how to select, and the details of that mode."""

from __future__ import annotations

from collections.abc import Collection
from datetime import date
from enum import IntEnum

from PyQt6.QtCore import QDate, pyqtSignal
from PyQt6.QtWidgets import QDateEdit, QFrame, QLabel, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from ...core.i18n import tr

# Object names in the style sheet.
_HINT_STYLE = "hint"
_RESULT_STYLE = "result"


class LassoMode(IntEnum):
    """Ways to select a trip, in the order of their buttons and pages."""

    MAP = 0
    DATE = 1
    HISTOGRAM = 2


class ModeControls(QStackedWidget):
    """One page per :class:`LassoMode`."""

    dateRangeApplied = pyqtSignal()

    def __init__(self, days: Collection[date]) -> None:
        super().__init__()
        self.setFixedWidth(260)
        self._window_label = _wrapped_label(_RESULT_STYLE)
        self._days_label = _wrapped_label(_RESULT_STYLE)
        today = QDate.currentDate().toPyDate()
        self._date_from = _date_edit(min(days, default=today))
        self._date_to = _date_edit(max(days, default=today))
        apply_button = QPushButton(tr("Anwenden"))
        apply_button.clicked.connect(self.dateRangeApplied)
        map_hint = _wrapped_label(
            _HINT_STYLE,
            tr(
                "Zeichne mit dem Polygon-Werkzeug (oben links auf der Karte) eine "
                "Fläche um deine Reise. Medien ohne GPS im gleichen Zeitraum werden "
                "automatisch ergänzt."
            ),
        )
        histogram_hint = _wrapped_label(
            _HINT_STYLE,
            tr("Klicke oder ziehe über Tage mit vielen Medien. Die Auswahl unten enthält genau diese Tage."),
        )
        self.insertWidget(LassoMode.MAP, _page(map_hint, self._window_label))
        self.insertWidget(
            LassoMode.DATE,
            _page(QLabel(tr("Von:")), self._date_from, QLabel(tr("Bis:")), self._date_to, apply_button),
        )
        self.insertWidget(LassoMode.HISTOGRAM, _page(histogram_hint, self._days_label))

    def date_range(self) -> tuple[date, date]:
        """Return the chosen days in chronological order, whichever field holds the earlier one."""
        first, last = sorted((self._date_from.date().toPyDate(), self._date_to.date().toPyDate()))
        return first, last

    def show_window(self, text: str) -> None:
        """Show the period covered by the current selection."""
        self._window_label.setText(text)

    def show_days(self, days: Collection[date]) -> None:
        """Show which days are selected in the histogram."""
        if not days:
            self._days_label.setText(tr("Keine Tage ausgewählt."))
            return
        first, last = min(days).isoformat(), max(days).isoformat()
        label = first if first == last else f"{first} – {last}"
        self._days_label.setText(tr("Ausgewählte Tage: {count} ({label})").format(count=len(days), label=label))


def _page(*widgets: QWidget) -> QWidget:
    """Stack widgets at the top of a page."""
    page = QFrame()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    for widget in widgets:
        layout.addWidget(widget)
    layout.addStretch(1)
    return page


def _wrapped_label(style: str, text: str = "") -> QLabel:
    """Return a label that breaks its text into lines."""
    label = QLabel(text)
    label.setWordWrap(True)
    label.setObjectName(style)
    return label


def _date_edit(day: date) -> QDateEdit:
    """Return a date field with a calendar popup."""
    edit = QDateEdit(day)
    edit.setCalendarPopup(True)
    edit.setDisplayFormat("yyyy-MM-dd")
    return edit
