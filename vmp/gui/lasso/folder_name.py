"""Suggests a folder name for a selected trip."""

from __future__ import annotations

import threading

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from ...gps.places import look_up_place
from ...gps.positions import Position
from ...naming import sanitize_name
from .trip_selection import TripSelection, centroid_of

_LOOKUP_DELAY_MS = 400


class _FoundName(QObject):
    """Hands a name to the GUI thread; has no parent, as it may outlive the dialog."""

    ready = pyqtSignal(str, int)  # name, number of the request


class FolderNameSuggester(QObject):
    """Looks up the place of a selection once the user stops changing it."""

    suggested = pyqtSignal(str)

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._selection = TripSelection()
        self._request = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_LOOKUP_DELAY_MS)
        self._timer.timeout.connect(self._start_lookup)
        self._found = _FoundName()
        self._found.ready.connect(self._deliver)

    def look_up(self, selection: TripSelection) -> None:
        """Search a name for the selection; answers for earlier ones are dropped."""
        self._selection = selection
        self._request += 1
        self._timer.start()

    def _start_lookup(self) -> None:
        """Ask the geocoder in the background."""
        center = centroid_of(self._selection.included)
        if center is None:
            return
        window = self._selection.window
        year = f" {window[0].year}" if window is not None else ""
        threading.Thread(target=self._look_up, args=(*center, year, self._request), daemon=True).start()

    def _look_up(self, latitude: float, longitude: float, year: str, request: int) -> None:
        """Translate the position into a place name (runs on its own thread)."""
        place = look_up_place(Position(latitude, longitude))
        if place is not None and place.name:
            self._found.ready.emit(sanitize_name(f"{place.name}{year}"), request)

    def _deliver(self, name: str, request: int) -> None:
        """Pass on a name unless the selection changed in the meantime."""
        if name and request == self._request:
            self.suggested.emit(name)
