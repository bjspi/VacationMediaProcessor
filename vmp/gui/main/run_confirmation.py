"""Asks before files are processed, and names what should be done by hand first."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...core.i18n import tr
from ...core.models import AnalysisResult
from ...metadata import has_gps
from ...pair_cleanup import find_pairs
from ...reports import lacks_capture_date
from ...timestamps.correction import has_capture_time
from ..common.colors import Color
from ..common.icons import Icon, icon_pixmap

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .window import MainWindow

_ICON_SIZE = 19
_MIN_WIDTH = 440


@dataclass(frozen=True, slots=True)
class ManualStep:
    """Something only the user can do, with one of the tools of the action bar."""

    icon: Icon
    text: str
    count: int
    button_text: str
    open_tool: Callable[[], None]


def open_steps(window: MainWindow, results: list[AnalysisResult]) -> list[ManualStep]:
    """Return the tools that these files need, in the order in which they help each other.

    Without pairs there are fewer files to look at, and positions are suggested by capture
    time. Dates that the app finds in the file name are written anyway and need no tool.
    """
    without_time = [result for result in results if lacks_capture_date(result) and not has_capture_time(result)]
    without_gps = [result for result in results if not has_gps(result.metadata.tags)]
    steps = (
        ManualStep(
            Icon.PAIRS,
            tr("Doppelte iPhone-Paare"),
            len(find_pairs(results)),
            tr("Paare aufräumen"),
            window.open_pair_cleanup,
        ),
        ManualStep(
            Icon.DATE_MISSING,
            tr("Dateien ohne Aufnahmezeit"),
            len(without_time),
            tr("Dateien ansehen"),
            window.show_missing_exif,
        ),
        ManualStep(
            Icon.GPS_MISSING,
            tr("Dateien ohne GPS-Position"),
            len(without_gps),
            tr("GPS ergänzen"),
            window.open_gps_repair,
        ),
    )
    return [step for step in steps if step.count]


class RunConfirmation(QDialog):
    """The question before a run. ``chosen_step`` is set if the user goes to a tool instead."""

    def __init__(self, parent: QWidget | None, title: str, message: str, steps: Sequence[ManualStep]) -> None:
        super().__init__(parent)
        self.chosen_step: ManualStep | None = None
        self.setWindowTitle(title)
        self.setMinimumWidth(_MIN_WIDTH)
        message_label = QLabel(message)
        message_label.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(14)
        layout.addWidget(message_label)
        if steps:
            layout.addWidget(self._reminder(steps))
        layout.addLayout(self._buttons(tr("Trotzdem verarbeiten") if steps else tr("Verarbeiten")))

    def _reminder(self, steps: Sequence[ManualStep]) -> QWidget:
        """List the open steps, each with a button that opens its tool."""
        panel = QFrame()
        panel.setObjectName("sideSection")
        title = QLabel(tr("Am besten vorher von Hand erledigen"))
        title.setObjectName("groupTitle")
        rows = QGridLayout(panel)
        rows.setContentsMargins(14, 12, 14, 12)
        rows.setHorizontalSpacing(10)
        rows.setVerticalSpacing(8)
        rows.setColumnStretch(1, 1)
        rows.addWidget(title, 0, 0, 1, 3)
        for row, step in enumerate(steps, start=1):
            picture = QLabel()
            picture.setPixmap(icon_pixmap(step.icon, Color.ERROR, _ICON_SIZE, self.devicePixelRatioF()))
            button = QPushButton(step.button_text)
            button.setAutoDefault(False)
            button.clicked.connect(partial(self._go_to, step))
            rows.addWidget(picture, row, 0)
            rows.addWidget(QLabel(f"{step.text}: <b>{step.count}</b>"), row, 1)
            rows.addWidget(button, row, 2)
        return panel

    def _buttons(self, run_text: str) -> QLayout:
        """Build the buttons that answer the question."""
        cancel_button = QPushButton(tr("Abbrechen"))
        cancel_button.setAutoDefault(False)
        cancel_button.clicked.connect(self.reject)
        run_button = QPushButton(run_text)
        run_button.setObjectName("primaryButton")
        run_button.setDefault(True)
        run_button.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(cancel_button)
        row.addWidget(run_button)
        return row

    def _go_to(self, step: ManualStep) -> None:
        """Do not run now, but open a tool."""
        self.chosen_step = step
        self.reject()
