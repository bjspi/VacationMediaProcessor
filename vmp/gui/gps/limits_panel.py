"""Limits that decide which GPS suggestions are safe and which need a review."""

from __future__ import annotations

from math import ceil

from PyQt6.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractSpinBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from ...core.i18n import tr
from ...core.models import GpsRepairSettings, allowed_range
from ..common.form_rows import option_row, stepper

_FIELD_WIDTH = 130
_COLUMN_SPACING = 36


class GpsLimitsPanel(QFrame):
    """Edits a :class:`GpsRepairSettings`; the review limits never fall below the safe ones."""

    changed = pyqtSignal()

    def __init__(self, settings: GpsRepairSettings) -> None:
        super().__init__()
        self.setObjectName("sideSection")
        self._columns = QHBoxLayout(self)
        self._columns.setContentsMargins(14, 12, 14, 14)
        self._columns.setSpacing(_COLUMN_SPACING)
        # In the order of the rows, so that the safe limits raise the minimum of the later ones.
        self._fields: dict[str, QSpinBox | QDoubleSpinBox] = {}
        safe = self._add_column(tr("Sicher bis"))
        self.single_safe = self._add_number(safe, tr("Ein Anker"), "single_safe_minutes", " min")
        self.pair_safe = self._add_number(safe, tr("Zwei Anker"), "pair_safe_minutes", " min")
        self.pair_distance = self._add_decimal(safe, tr("Distanz"), "pair_safe_distance_km", " km")
        self._add_decimal(safe, tr("Geschwindigkeit"), "pair_safe_speed_kmh", " km/h")
        cluster = self._add_column("Cluster")
        self._add_number(cluster, tr("Anker mindestens"), "cluster_min_anchors", "")
        self._add_number(cluster, tr("Mindestdauer"), "cluster_min_span_minutes", " min")
        self._add_number(cluster, tr("Radius"), "cluster_radius_m", " m")
        self._add_number(cluster, tr("Größte Lücke"), "cluster_max_gap_minutes", " min")
        review = self._add_column(tr("Prüfen bis"))
        self.review_single = self._add_number(review, tr("Ein Anker"), "review_single_max_minutes", " min")
        self.review_hours = self._add_number(review, tr("Zwei Anker"), "review_pair_max_hours", " h")
        self.review_distance = self._add_decimal(review, tr("Distanz"), "review_pair_max_distance_km", " km")
        self.single_safe.valueChanged.connect(self.review_single.setMinimum)
        self.pair_safe.valueChanged.connect(lambda minutes: self.review_hours.setMinimum(ceil(minutes / 60)))
        self.pair_distance.valueChanged.connect(self.review_distance.setMinimum)
        reset_button = QPushButton(tr("Defaults wiederherstellen"))
        reset_button.clicked.connect(self._reset)
        review.addWidget(reset_button, alignment=Qt.AlignmentFlag.AlignRight)
        self._show(settings)

    def _add_column(self, title: str) -> QVBoxLayout:
        """Add a column for limits that belong together."""
        title_label = QLabel(title)
        title_label.setObjectName("groupTitle")
        column = QVBoxLayout()
        column.setSpacing(8)
        column.addWidget(title_label)
        self._columns.addLayout(column, 1)
        self._columns.setAlignment(column, Qt.AlignmentFlag.AlignTop)
        return column

    def _add_number(self, column: QVBoxLayout, label: str, name: str, suffix: str) -> QSpinBox:
        """Add a whole-number limit."""
        spinbox = QSpinBox()
        self._add_limit(column, label, name, spinbox, suffix)
        return spinbox

    def _add_decimal(self, column: QVBoxLayout, label: str, name: str, suffix: str) -> QDoubleSpinBox:
        """Add a limit with one decimal place."""
        spinbox = QDoubleSpinBox()
        spinbox.setDecimals(1)
        self._add_limit(column, label, name, spinbox, suffix)
        return spinbox

    def _add_limit(
        self, column: QVBoxLayout, label: str, name: str, spinbox: QSpinBox | QDoubleSpinBox, suffix: str
    ) -> None:
        """Add the finished field to a column and remember which setting it edits."""
        spinbox.setRange(*allowed_range(GpsRepairSettings, name))
        spinbox.setSuffix(suffix)
        spinbox.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        spinbox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        spinbox.valueChanged.connect(self.changed)
        field = stepper(spinbox)
        field.setFixedWidth(_FIELD_WIDTH)
        column.addWidget(option_row(label, field))
        self._fields[name] = spinbox

    def _show(self, settings: GpsRepairSettings) -> None:
        """Show settings without reporting a change for every field."""
        with QSignalBlocker(self):
            for name, spinbox in self._fields.items():
                spinbox.setValue(getattr(settings, name))

    def _reset(self) -> None:
        """Return to the default limits."""
        self._show(GpsRepairSettings())
        self.changed.emit()

    def store(self, settings: GpsRepairSettings) -> None:
        """Write the current limits into the settings."""
        for name, spinbox in self._fields.items():
            setattr(settings, name, spinbox.value())
