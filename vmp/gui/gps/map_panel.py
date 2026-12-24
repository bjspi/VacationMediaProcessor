"""Map with the surrounding GPS anchors and a pin the user can move."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QObject, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ...core.i18n import tr
from ...core.logging_config import get_logger
from ...core.models import MapSettings
from ...gps.positions import Position, normalize_position
from ..common.colors import Color
from ..common.map_provider import MapProviderSwitch, webengine_available

LOGGER = get_logger(__name__)


class _GpsMapBridge(QObject):
    """Hands the first scene to the page and receives pin moves and status messages."""

    pinMoved = pyqtSignal(float, float)
    statusChanged = pyqtSignal(str)

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self.scene: dict[str, Any] | None = None

    @pyqtSlot(result=str)
    def get_scene(self) -> str:
        """Return the current scene once the page is ready to draw."""
        return json.dumps(self.scene) if self.scene is not None else ""

    @pyqtSlot(float, float)
    def pin_moved(self, latitude: float, longitude: float) -> None:
        """Relay a pin the user placed or dragged."""
        self.pinMoved.emit(latitude, longitude)

    @pyqtSlot(str)
    def map_status(self, status: str) -> None:
        """Relay what the page reports about itself."""
        self.statusChanged.emit(status)


class GpsMapPanel(QFrame):
    """Shows one scene at a time; the position is only taken over on request."""

    positionConfirmed = pyqtSignal()

    def __init__(self, map_settings: MapSettings) -> None:
        super().__init__()
        self.setObjectName("sideSection")
        self.pin: Position | None = None
        self._is_ready = False
        self._is_busy = False
        self._bridge = _GpsMapBridge(self)
        self._bridge.pinMoved.connect(self.move_pin)
        self._bridge.statusChanged.connect(self._show_status)

        self._status_label = QLabel(tr("Karte wird geladen …"))
        self._status_label.setObjectName("sectionHint")
        self._provider_combo = MapProviderSwitch(map_settings)
        self._provider_combo.setEnabled(False)
        header = QHBoxLayout()
        header.addWidget(self._status_label, 1)
        header.addWidget(QLabel(tr("Kartenanbieter:")))
        header.addWidget(self._provider_combo)

        self._coordinate_label = QLabel()
        self.confirm_button = QPushButton(tr("Position für Auswahl übernehmen"))
        self.confirm_button.clicked.connect(self.positionConfirmed)
        footer = QHBoxLayout()
        footer.addWidget(self._coordinate_label, 1)
        footer.addWidget(self.confirm_button)

        layout = QVBoxLayout(self)
        layout.addLayout(header)
        layout.addWidget(self._legend())
        layout.addWidget(self._map_or_notice(map_settings), 1)
        layout.addLayout(footer)
        self._show_pin(None)

    @staticmethod
    def _legend() -> QLabel:
        """Explain the marker colors."""
        legend = QLabel(
            f'<span style="color:{Color.MARKER_HIGHLIGHT.css}">●</span> '
            + tr("Für Vorschlag verwendeter GPS-Anker")
            + f' &nbsp;&nbsp; <span style="color:{Color.MARKER.css}">●</span> '
            + tr("Zusätzliches zeitliches Umfeld")
            + " &nbsp;&nbsp; 📍 "
            + tr("Zielposition des ausgewählten Bildes")
        )
        legend.setWordWrap(True)
        legend.setObjectName("sectionHint")
        return legend

    def _map_or_notice(self, map_settings: MapSettings) -> QWidget:
        """Return the map, or a note when QtWebEngine is missing."""
        if not webengine_available():
            self._view = None
            notice = QLabel(
                tr("Kartendarstellung ist nicht verfügbar. Auto-Vorschläge können weiterhin verwendet werden.")
            )
            notice.setWordWrap(True)
            notice.setAlignment(Qt.AlignmentFlag.AlignCenter)
            return notice
        from ..common.leaflet_view import LeafletView

        self._view = LeafletView("gps.html", self._bridge, map_settings)
        self._view.loadFinished.connect(self._page_loaded)
        self._provider_combo.switched.connect(self._view.apply_provider)
        return self._view

    def show_scene(self, scene: dict[str, Any]) -> None:
        """Show another file with its surroundings."""
        self._bridge.scene = scene
        self._show_pin(scene["pin"])
        if self._view is not None and self._is_ready:
            self._view.call("render", scene)

    def clear(self) -> None:
        """Forget the pin when there is no file left to place."""
        self._show_pin(None)

    def set_thumbnail(self, path: Path, data_url: str) -> None:
        """Add a preview that was decoded after the scene was shown."""
        if self._bridge.scene is not None:
            # A page that is still loading asks for the whole scene later.
            self._bridge.scene["thumbnails"][str(path)] = data_url
        if self._view is not None and self._is_ready:
            self._view.call("setThumbnail", str(path), data_url)

    def move_pin(self, latitude: float, longitude: float) -> None:
        """Take over a pin the user moved on the map."""
        # The page already wraps the longitudes of repeated worlds. Normalize again so a
        # value from the page can never reach the writer out of range.
        position = normalize_position(latitude, longitude)
        if position is None:
            LOGGER.warning("Ignoring out-of-range map pin %s, %s", latitude, longitude)
            return
        self._show_pin(position)

    def set_busy(self, busy: bool) -> None:
        """Block taking over positions while GPS data is written."""
        self._is_busy = busy
        self._update_confirm_button()

    def _show_pin(self, position: Position | None) -> None:
        """Show the coordinates of the pin."""
        self.pin = position
        self._coordinate_label.setText(
            f"{position.latitude:.6f}, {position.longitude:.6f}" if position is not None else "—"
        )
        self._update_confirm_button()

    def _update_confirm_button(self) -> None:
        """Allow confirming only a visible pin."""
        self.confirm_button.setEnabled(self._is_ready and self.pin is not None and not self._is_busy)

    def _page_loaded(self, ok: bool) -> None:
        """Report a page that could not be loaded; a loaded one reports for itself."""
        if not ok:
            self._show_status("page_load_failed")

    def _show_status(self, status: str) -> None:
        """Show what the page reports about itself."""
        LOGGER.info("GPS map: status=%s", status)
        self._is_ready = status == "ready"
        self._provider_combo.setEnabled(self._is_ready)
        messages = {
            "ready": tr("Karte bereit – klicken oder Pin verschieben."),
            "leaflet_missing": tr("Kartenbibliothek konnte nicht geladen werden; Auto-Vorschläge bleiben nutzbar."),
            "javascript_error": tr("Kartenfehler; Auto-Vorschläge bleiben nutzbar."),
            "page_load_failed": tr("Kartenseite konnte nicht geladen werden; Auto-Vorschläge bleiben nutzbar."),
        }
        self._status_label.setText(messages.get(status, tr("Karte offline; Auto-Vorschläge bleiben nutzbar.")))
        self._update_confirm_button()
