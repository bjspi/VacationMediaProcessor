"""Thumbnails of the selected media, with the day histogram above them."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import QIcon, QImage, QPixmap
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QListWidgetItem, QSlider, QVBoxLayout, QWidget

from ...core.i18n import tr
from ..common.colors import Color
from ..common.icons import Icon, themed_icon
from ..common.thumbnails import ThumbnailService, ThumbRelay
from .histogram import DayHistogramWidget
from .thumb_strip import ThumbStrip
from .trip_selection import TripRecord, TripSelection

THUMB_DEFAULT_SIZE = 132
_THUMB_MIN_SIZE = 90
_THUMB_MAX_SIZE = 240
# Room for the checkbox beside and the filename below a thumbnail.
_ITEM_PADDING = QSize(20, 34)
_RESIZE_DELAY_MS = 120


class SelectionView(QWidget):
    """Shows a :class:`TripSelection`; unchecking a file leaves it out of the transfer."""

    def __init__(self, ffmpeg: str | None, cache_mode: str, workers: int, thumbnail_size: int) -> None:
        super().__init__()
        self._items: dict[Path, QListWidgetItem] = {}
        # Previews of an older selection carry an older token and are ignored.
        self._token = 0
        self._relay = ThumbRelay()
        self._relay.ready.connect(self._thumbnail_ready)
        self._thumbs = ThumbnailService(ffmpeg, self._relay, cache_mode=cache_mode, workers=workers)
        # Resizing touches every item, so it waits until the slider rests.
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(_RESIZE_DELAY_MS)
        self._resize_timer.timeout.connect(self._resize_items)

        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.setRange(_THUMB_MIN_SIZE, _THUMB_MAX_SIZE)
        self._slider.setValue(thumbnail_size)
        self._slider.setFixedWidth(160)
        self._slider.setToolTip(tr("Thumbnail-Größe"))
        self._slider.valueChanged.connect(self._size_changed)
        self.histogram = DayHistogramWidget()
        self.histogram.setVisible(False)
        self._strip = ThumbStrip()
        self._strip.setIconSize(self._icon_size())

        title = QLabel(tr("Auswahl (Häkchen entfernen, um auszuschließen):"))
        title.setObjectName("result")
        header = QHBoxLayout()
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(QLabel(tr("Größe:")))
        header.addWidget(self._slider)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addLayout(header)
        layout.addWidget(self.histogram)
        layout.addWidget(self._strip, 1)

    def thumbnail_size(self) -> int:
        """Return the size chosen with the slider."""
        return self._slider.value()

    def show_selection(self, selection: TripSelection) -> None:
        """Replace the thumbnails by those of another selection."""
        self._token += 1
        self._thumbs.invalidate_before(self._token)
        self._strip.clear()
        self._items = {record.path: self._add_item(record, selection) for record in selection.included}
        for record in selection.included:
            self._show_thumbnail(record)

    def _add_item(self, record: TripRecord, selection: TripSelection) -> QListWidgetItem:
        """Add one checked file with its hints."""
        marks: list[str] = []
        time_text = record.local_dt.strftime("%Y-%m-%d %H:%M") if record.local_dt else tr("ohne Zeit")
        tooltip = [record.path.name, time_text]
        if record.path in selection.edge_day:
            marks.append("⚑")
            tooltip.append(tr("Erster/letzter Tag – Reisetag prüfen"))
        if record.position is not None:
            marks.append("📍")
            tooltip.append(tr("GPS-Treffer innerhalb der Fläche"))
        else:
            marks.append("🕘")
            tooltip.append(tr("Über den Zeitraum ergänzt (kein GPS)"))
        item = QListWidgetItem(f"{''.join(marks)} {record.path.name}")
        item.setToolTip("\n".join(tooltip))
        item.setData(Qt.ItemDataRole.UserRole, str(record.path))
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked)
        item.setSizeHint(self._icon_size() + _ITEM_PADDING)
        self._strip.addItem(item)
        return item

    def _show_thumbnail(self, record: TripRecord) -> None:
        """Show a cached preview or start decoding it."""
        cached = self._thumbs.cached(record.path)
        if cached is not None:
            self._items[record.path].setIcon(QIcon(QPixmap.fromImage(cached)))
        else:
            self._thumbs.submit(record.path, self._token)

    def _thumbnail_ready(self, path_text: str, image: QImage | None, token: int) -> None:
        """Show a freshly decoded preview, or a file icon when decoding failed."""
        item = self._items.get(Path(path_text))
        if token != self._token or item is None:
            return
        if image is None:
            item.setIcon(themed_icon(Icon.IMAGE, Color.TEXT_FAINT))
        else:
            item.setIcon(QIcon(QPixmap.fromImage(image)))

    def _icon_size(self) -> QSize:
        """Return the thumbnail size as a square."""
        return QSize(self._slider.value(), self._slider.value())

    def _size_changed(self) -> None:
        """Scale the thumbnails at once and their cells when the slider rests."""
        self._strip.setIconSize(self._icon_size())
        self._resize_timer.start()

    def _resize_items(self) -> None:
        """Fit the cells to the thumbnail size."""
        for item in self._items.values():
            item.setSizeHint(self._icon_size() + _ITEM_PADDING)

    def checked_paths(self) -> list[Path]:
        """Return the files that were not left out."""
        return [path for path, item in self._items.items() if item.checkState() == Qt.CheckState.Checked]

    def stop(self) -> None:
        """Stop decoding previews."""
        self._thumbs.stop()
