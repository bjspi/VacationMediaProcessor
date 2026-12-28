"""Shows a file without a position between the files taken before and after it."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ...core.i18n import tr
from ...gps.positions import Position, distance_km
from ...gps.records import GpsRepairRecord, GpsSuggestion
from ...gps.suggestions import distance_text, time_from
from ..common.row_previews import preview_placeholder, rounded_preview
from ..common.widgets import CardButton

_PICTURE_SIZE = QSize(96, 72)
# Closer than this, a different position says more about the satellites than about the place.
_SAME_PLACE_KM = 0.01


class Timeline(QWidget):
    """A row of cards in the order of the capture times, with the file to place in the middle."""

    placePicked = pyqtSignal(object)  # Position of the card the user clicked
    fileChosen = pyqtSignal(object)  # Path of a neighbour that has no position either
    targetOpened = pyqtSignal(object)  # Path

    def __init__(self) -> None:
        super().__init__()
        self._cards: dict[Path, _Card] = {}
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)

    def show_file(
        self, suggestion: GpsSuggestion, before: Sequence[GpsRepairRecord], after: Sequence[GpsRepairRecord]
    ) -> None:
        """Show a file between its neighbours."""
        self.clear()
        target = suggestion.target
        self._layout.addStretch(1)
        for record in before:
            self._add_neighbour(target, record, record.path in suggestion.anchor_paths)
        self._add_target(target)
        for record in after:
            self._add_neighbour(target, record, record.path in suggestion.anchor_paths)
        self._layout.addStretch(1)

    def clear(self) -> None:
        """Remove all cards."""
        self._cards.clear()
        while (item := self._layout.takeAt(0)) is not None:
            if (card := item.widget()) is not None:
                card.hide()
                card.deleteLater()

    def _add_target(self, target: GpsRepairRecord) -> None:
        """Add the file that has no position yet."""
        time_text = f"{target.local_dt:%H:%M:%S}" if target.local_dt and not target.date_only else tr("ohne Zeit")
        card = _Card(target, tr("Diese Datei"), "timelineTarget")
        card.show_note(time_text)
        card.setToolTip(tr("{name}\nKlicken öffnet die Datei.").format(name=target.path.name))
        card.clicked.connect(lambda: self.targetOpened.emit(target.path))
        self._add(card)

    def _add_neighbour(self, target: GpsRepairRecord, record: GpsRepairRecord, is_used: bool) -> None:
        """Add a file taken before or after the target."""
        assert target.local_dt is not None and record.local_dt is not None
        card = _Card(
            record, time_from(target.local_dt, record.local_dt), "timelineAnchor" if is_used else "timelineCard"
        )
        if record.position is None:
            card.show_note(tr("ohne GPS"))
            card.setToolTip(tr("{name}\nKlicken wechselt zu dieser Datei.").format(name=record.path.name))
            card.clicked.connect(lambda: self.fileChosen.emit(record.path))
        else:
            card.setToolTip(
                tr("{name}\nKlicken setzt den Pin auf den Ort dieser Aufnahme.").format(name=record.path.name)
            )
            card.clicked.connect(lambda: self.placePicked.emit(record.position))
        self._add(card)

    def _add(self, card: _Card) -> None:
        """Append a card."""
        self._cards[card.record.path] = card
        self._layout.addWidget(card)

    def show_distances(self, position: Position | None) -> None:
        """Say how far each file is away from the position the target would get."""
        for card in self._cards.values():
            if card.record.position is not None:
                card.show_note(_distance_note(card.record.position, position))

    def set_thumbnail(self, path: Path, image: QImage) -> None:
        """Show the preview of a file, if it has a card."""
        if path in self._cards:
            self._cards[path].show_picture(image)


class _Card(CardButton):
    """A preview with two lines of text below it."""

    def __init__(self, record: GpsRepairRecord, title: str, object_name: str) -> None:
        super().__init__()
        self.record = record
        self.setObjectName(object_name)
        # The keys for deciding belong to the file list, which must not lose the focus.
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._picture = QLabel()
        self._picture.setFixedSize(_PICTURE_SIZE)
        self._picture.setPixmap(preview_placeholder(record.kind, _PICTURE_SIZE))
        title_label = QLabel(title)
        title_label.setObjectName("groupTitle")
        self._note = QLabel()
        self._note.setObjectName("fieldLabel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 5)
        layout.setSpacing(2)
        for label in (self._picture, title_label, self._note):
            layout.addWidget(label, alignment=Qt.AlignmentFlag.AlignHCenter)

    def show_note(self, text: str) -> None:
        """Show the second line."""
        self._note.setText(text)

    def show_picture(self, image: QImage) -> None:
        """Replace the placeholder."""
        self._picture.setPixmap(rounded_preview(image, _PICTURE_SIZE))


def _distance_note(place: Position, target: Position | None) -> str:
    """Return how far a file is away from the target."""
    if target is None:
        return ""
    distance = distance_km(place, target)
    return (
        tr("gleicher Ort")
        if distance < _SAME_PLACE_KM
        else tr("{distance} entfernt").format(distance=distance_text(distance))
    )
