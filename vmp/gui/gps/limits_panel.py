"""Limits that decide which GPS suggestions are safe and which need a review."""

from __future__ import annotations

from math import ceil

from PyQt6.QtCore import QSignalBlocker, pyqtSignal
from PyQt6.QtWidgets import QDoubleSpinBox, QFormLayout, QFrame, QPushButton, QSpinBox

from ...core.i18n import tr
from ...core.models import GpsRepairSettings, allowed_range


class GpsLimitsPanel(QFrame):
    """Edits a :class:`GpsRepairSettings`; the review limits never fall below the safe ones."""

    changed = pyqtSignal()

    def __init__(self, settings: GpsRepairSettings) -> None:
        super().__init__()
        self.setObjectName("sideSection")
        self._form = QFormLayout(self)
        # In the order of the rows, so that the safe limits raise the minimum of the later ones.
        self._fields: dict[str, QSpinBox | QDoubleSpinBox] = {}
        self.single_safe = self._add_number(tr("Ein Anker sicher"), "single_safe_minutes", " min")
        self.pair_safe = self._add_number(tr("Zwei Anker sicher"), "pair_safe_minutes", " min")
        self.pair_distance = self._add_decimal(tr("Sichere Distanz"), "pair_safe_distance_km", " km")
        self._add_decimal(tr("Sichere Geschwindigkeit"), "pair_safe_speed_kmh", " km/h")
        self._add_number(tr("Cluster-Anker"), "cluster_min_anchors", "")
        self._add_number(tr("Cluster-Mindestdauer"), "cluster_min_span_minutes", " min")
        self._add_number(tr("Cluster-Radius"), "cluster_radius_m", " m")
        self._add_number(tr("Cluster-Maximallücke"), "cluster_max_gap_minutes", " min")
        self.review_hours = self._add_number(tr("Prüfen: maximale Dauer"), "review_pair_max_hours", " h")
        self.review_distance = self._add_decimal(tr("Prüfen: maximale Distanz"), "review_pair_max_distance_km", " km")
        self.review_single = self._add_number(tr("Prüfen: einzelner Anker"), "review_single_max_minutes", " min")
        self.single_safe.valueChanged.connect(self.review_single.setMinimum)
        self.pair_safe.valueChanged.connect(lambda minutes: self.review_hours.setMinimum(ceil(minutes / 60)))
        self.pair_distance.valueChanged.connect(self.review_distance.setMinimum)
        reset_button = QPushButton(tr("Defaults wiederherstellen"))
        reset_button.clicked.connect(self._reset)
        self._form.addRow("", reset_button)
        self._show(settings)

    def _add_number(self, label: str, name: str, suffix: str) -> QSpinBox:
        """Add a whole-number limit."""
        spinbox = QSpinBox()
        self._add_limit(label, name, spinbox, suffix)
        return spinbox

    def _add_decimal(self, label: str, name: str, suffix: str) -> QDoubleSpinBox:
        """Add a limit with one decimal place."""
        spinbox = QDoubleSpinBox()
        spinbox.setDecimals(1)
        self._add_limit(label, name, spinbox, suffix)
        return spinbox

    def _add_limit(self, label: str, name: str, spinbox: QSpinBox | QDoubleSpinBox, suffix: str) -> None:
        """Add the finished field to the form and remember which setting it edits."""
        spinbox.setRange(*allowed_range(GpsRepairSettings, name))
        spinbox.setSuffix(suffix)
        spinbox.valueChanged.connect(self.changed)
        self._form.addRow(label, spinbox)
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
