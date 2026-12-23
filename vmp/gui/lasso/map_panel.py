"""Map of all media with a polygon tool."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ...core.i18n import tr
from ...core.models import MapSettings
from ...gps.positions import Position
from ..common.map_provider import MapProviderSwitch
from .trip_selection import TripRecord


class _LassoBridge(QObject):
    """Hands the media positions to the page and receives the drawn polygon."""

    polygonDrawn = pyqtSignal(list)  # corners as positions; empty after deleting

    def __init__(self, parent: QObject, points: str) -> None:
        super().__init__(parent)
        self._points = points

    @pyqtSlot(result=str)
    def get_points(self) -> str:
        """Return all media positions once the page is ready to draw."""
        return self._points

    @pyqtSlot(str)
    def polygon_drawn(self, vertices: str) -> None:
        """Relay the polygon the user finished or deleted."""
        self.polygonDrawn.emit([Position(latitude, longitude) for latitude, longitude in json.loads(vertices)])


class LassoMapPanel(QWidget):
    """Shows every file with a position and lets the user draw around a trip."""

    polygonDrawn = pyqtSignal(list)

    def __init__(self, records: Iterable[TripRecord], map_settings: MapSettings) -> None:
        super().__init__()
        from ..common.leaflet_view import LeafletView

        points = [
            {"id": str(record.path), "lat": record.position.latitude, "lon": record.position.longitude}
            for record in records
            if record.position is not None
        ]
        bridge = _LassoBridge(self, json.dumps(points))
        bridge.polygonDrawn.connect(self.polygonDrawn)
        self._view = LeafletView("lasso.html", bridge, map_settings)
        self._view.setMinimumSize(560, 380)

        provider_combo = MapProviderSwitch(map_settings)
        provider_combo.switched.connect(self._view.apply_provider)
        provider_combo.setEnabled(False)
        self._view.loadFinished.connect(provider_combo.setEnabled)
        provider_row = QHBoxLayout()
        provider_row.addWidget(QLabel(tr("Kartenanbieter:")))
        provider_row.addWidget(provider_combo)
        provider_row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        layout.addLayout(provider_row)
        layout.addWidget(self._view, 1)

    def highlight(self, records: Iterable[TripRecord]) -> None:
        """Emphasize the given files and fade out all others."""
        self._view.call("highlight", [str(record.path) for record in records if record.position is not None])

    def reset_colors(self) -> None:
        """Show all files alike."""
        self._view.call("resetColors")

    def remove(self, paths: Iterable[Path]) -> None:
        """Take moved files and the polygon around them off the map."""
        self._view.call("clearPolygon")
        self._view.call("removeMarkers", [str(path) for path in paths])
