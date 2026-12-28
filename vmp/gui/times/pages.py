"""The three ways to correct capture times, each as a page of the dialog."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from PyQt6.QtCore import QDateTime, Qt, QTime, QTimeZone, pyqtSignal
from PyQt6.QtGui import QShowEvent
from PyQt6.QtWidgets import QAbstractSpinBox, QDateTimeEdit, QHBoxLayout, QLabel, QSpinBox, QVBoxLayout, QWidget

from ...core.i18n import tr
from ...core.models import AnalysisResult, AppSettings
from ...metadata.camera import camera_model
from ...timestamps.correction import has_capture_time
from ..common.form_rows import choice_combo, option_row, stepper
from ..common.preview_pane import PreviewController, PreviewLabel
from ..common.switch import Switch
from .reference_list import ReferenceList

_DATE_TIME_FORMAT = "yyyy-MM-dd HH:mm:ss"
_FIELD_WIDTH = 200
_STEPPER_WIDTH = 120
_MIN_PREVIEW_HEIGHT = 90
# A camera that lost its clock starts over in the year 2000 or even 1980.
_MAX_DAYS = 20_000
_LATER, _EARLIER = "later", "earlier"


class ChangePage(QWidget):
    """Tells which time a file gets."""

    changed = pyqtSignal()

    def new_time(self, result: AnalysisResult) -> datetime | None:
        """Return the corrected time of a file, or None if it cannot be corrected this way."""
        raise NotImplementedError

    def suggested_offset(self) -> timedelta | None:
        """Return the time zone that comes with the new time, if it is known."""
        return None


class SetPage(ChangePage):
    """Enter the time of one file; the others keep their distance to it."""

    def __init__(self, lead: AnalysisResult) -> None:
        super().__init__()
        self._lead = lead
        self._has_lead_time = has_capture_time(lead)
        self._field = QDateTimeEdit()
        # In UTC every time exists; local time skips an hour when daylight saving time begins.
        self._field.setTimeSpec(Qt.TimeSpec.UTC)
        self._field.setDisplayFormat(_DATE_TIME_FORMAT)
        self._field.setCalendarPopup(True)
        self._field.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self._field.setFixedWidth(_FIELD_WIDTH)
        self._field.setDateTime(_as_qt(lead.resolved.local_dt or _file_date(lead)))
        self._field.dateTimeChanged.connect(self.changed)
        self._distance_switch = Switch(self._has_lead_time)
        self._distance_switch.toggled.connect(self.changed)
        layout = QVBoxLayout(self)
        layout.addWidget(option_row(tr("Aufnahmezeit von {name}").format(name=lead.item.path.name), self._field))
        self._distance_row = option_row(
            tr("Weitere Dateien um dieselbe Zeitspanne verschieben"),
            self._distance_switch,
            tr("Ausgeschaltet bekommen alle Dateien genau die eingegebene Zeit."),
        )
        self._distance_row.setVisible(self._has_lead_time)
        layout.addWidget(self._distance_row)
        layout.addStretch(1)

    def new_time(self, result: AnalysisResult) -> datetime | None:
        """Return the entered time, moved by the distance to the first file.

        The field shows whole seconds. The fraction of a file stays, or bursts would lose their order.
        """
        entered = self._field.dateTime().toPyDateTime().replace(tzinfo=None)
        if not self._distance_switch.isChecked():
            return entered
        if not has_capture_time(result):
            return None
        return result.resolved.local_dt + (entered - self._lead.resolved.local_dt.replace(microsecond=0))


class ShiftPage(ChangePage):
    """Shift all files by the same span of time."""

    def __init__(self) -> None:
        super().__init__()
        self._direction = choice_combo(_LATER, ((tr("später (+)"), _LATER), (tr("früher (−)"), _EARLIER)))
        self._direction.currentIndexChanged.connect(self.changed)
        self._days = self._number(_MAX_DAYS, tr(" Tage"))
        self._hours = self._number(23, " h")
        self._minutes = self._number(59, " min")
        self._seconds = self._number(59, " s")
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Alle Zeiten um")))
        for number in (self._days, self._hours, self._minutes, self._seconds):
            field = stepper(number)
            field.setFixedWidth(_STEPPER_WIDTH)
            row.addWidget(field)
        row.addWidget(self._direction)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addLayout(row)
        layout.addStretch(1)

    def _number(self, maximum: int, suffix: str) -> QSpinBox:
        """Return the field for one unit."""
        spinbox = QSpinBox()
        spinbox.setRange(0, maximum)
        spinbox.setSuffix(suffix)
        spinbox.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        spinbox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        spinbox.valueChanged.connect(self.changed)
        return spinbox

    def new_time(self, result: AnalysisResult) -> datetime | None:
        """Return the shifted time."""
        span = timedelta(
            days=self._days.value(),
            hours=self._hours.value(),
            minutes=self._minutes.value(),
            seconds=self._seconds.value(),
        )
        if not span or not has_capture_time(result):
            return None
        return result.resolved.local_dt + (span if self._direction.currentData() == _LATER else -span)


class ReferencePage(ChangePage):
    """Choose a picture that was taken at the same moment and has the right time."""

    referenceChosen = pyqtSignal()

    def __init__(self, lead: AnalysisResult, candidates: list[AnalysisResult], settings: AppSettings) -> None:
        super().__init__()
        self._lead = lead
        self._reference: AnalysisResult | None = None
        self._list = ReferenceList(candidates, settings)
        self._list.chosen.connect(self._show_reference)
        lead_preview, self._reference_preview = PreviewLabel(), PreviewLabel()
        self._reference_controller = PreviewController(self._reference_preview, settings)
        self._reference_preview.show_text(tr("Wähle unten ein Bild mit der richtigen Zeit."))
        self._lead_controller = PreviewController(lead_preview, settings)
        self._lead_controller.request(lead.item.path)
        self._reference_label = QLabel(tr("Referenz"))
        previews = QHBoxLayout()
        previews.addLayout(_labeled_preview(QLabel(_describe(lead)), lead_preview))
        previews.addLayout(_labeled_preview(self._reference_label, self._reference_preview))
        hint = QLabel(
            tr(
                "Welches Bild entstand im selben Moment wie {name}? Alle Dateien werden um den Unterschied verschoben."
            ).format(name=lead.item.path.name)
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addLayout(previews, 1)
        layout.addWidget(self._list, 1)

    def choose(self, reference: AnalysisResult) -> None:
        """Use a picture as reference."""
        self._list.select(reference)

    def showEvent(self, event: QShowEvent) -> None:
        """Begin the list near the time of the file, as clocks are rarely off by more than hours."""
        super().showEvent(event)
        if self._reference is not None:
            self._list.select(self._reference)
        elif self._lead.resolved.local_dt is not None:
            self._list.scroll_to(self._lead.resolved.local_dt)

    def stop_previews(self) -> None:
        """Close all files, as the dialog is about to go."""
        self._list.stop_previews()
        self._lead_controller.wait_until_idle()
        self._reference_controller.wait_until_idle()

    def new_time(self, result: AnalysisResult) -> datetime | None:
        """Return the time shifted by the difference between the two pictures."""
        if self._reference is None or result.item.path == self._reference.item.path:
            return None
        right_time = self._reference.resolved.local_dt
        if result.item.path == self._lead.item.path:
            return right_time
        if not has_capture_time(self._lead) or not has_capture_time(result):
            return None
        return result.resolved.local_dt + (right_time - self._lead.resolved.local_dt)

    def suggested_offset(self) -> timedelta | None:
        """Return the time zone of the reference."""
        return self._reference.resolved.offset if self._reference is not None else None

    def _show_reference(self, reference: AnalysisResult) -> None:
        """Take over the picture the user chose."""
        self._reference = reference
        self._reference_label.setText(_describe(reference))
        self._reference_controller.request(reference.item.path)
        self.referenceChosen.emit()


def _labeled_preview(label: QLabel, preview: PreviewLabel) -> QVBoxLayout:
    """Put a description above a preview."""
    label.setObjectName("result")
    preview.setMinimumHeight(_MIN_PREVIEW_HEIGHT)
    column = QVBoxLayout()
    column.addWidget(label)
    column.addWidget(preview, 1)
    return column


def _describe(result: AnalysisResult) -> str:
    """Return name, camera and time of a file."""
    moment = result.resolved.local_dt
    time_text = f"{moment:%Y-%m-%d %H:%M:%S}" if has_capture_time(result) else tr("ohne Uhrzeit")
    return " · ".join(filter(None, (result.item.path.name, camera_model(result.metadata.tags), time_text)))


def _as_qt(moment: datetime) -> QDateTime:
    """Return a wall-clock time for a field that works in UTC."""
    clock = QTime(moment.hour, moment.minute, moment.second)
    return QDateTime(moment.date(), clock, QTimeZone.utc())


def _file_date(result: AnalysisResult) -> datetime:
    """Return when a file was last changed: the best start for a file that has no date at all."""
    try:
        changed = datetime.fromtimestamp(result.item.path.stat().st_mtime, tz=UTC)
    except OSError:
        return datetime.now()
    return changed.astimezone().replace(tzinfo=None)
