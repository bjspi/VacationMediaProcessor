"""Shows both images of a pair side by side in full size."""

from __future__ import annotations

import threading
from pathlib import Path

from PyQt6.QtCore import QObject, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QImage, QResizeEvent
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLayout, QPushButton, QVBoxLayout, QWidget

from ...core.i18n import tr
from ...pair_cleanup import PairCandidate
from ..common.dialog_geometry import add_window_buttons, restore_geometry
from ..common.image_decoding import decode_image
from ..common.tool_launcher import open_in_default_app
from .comparison import comparison_box, draw_bigger, draw_smaller

_DECODE_SIZE = 2000
_MIN_VIEW_SIZE = QSize(200, 200)
_VIEW_MARGIN = QSize(8, 8)


class _DecodedImages(QObject):
    """Hands the decoded images to the GUI thread; may outlive the viewer."""

    ready = pyqtSignal(object, object)  # bigger, smaller: QImage | None


class PairViewer(QDialog):
    """Compares two versions of a photo; for different looks one of them can be chosen."""

    keepOnlyRequested = pyqtSignal(object)  # Path

    def __init__(self, parent: QWidget, pair: PairCandidate, ffmpeg: str | None, geometry: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(
            tr("Vergleich: {big} ↔ {small}").format(big=pair.bigger_path.name, small=pair.smaller_path.name)
        )
        add_window_buttons(self)
        self.resize(1280, 760)
        self._pair = pair
        self._bigger_image: QImage | None = None
        self._smaller_image: QImage | None = None
        self._bigger_view = _image_view()
        self._smaller_view = _image_view()
        layout = QHBoxLayout(self)
        layout.addLayout(self._image_column(tr("Original"), pair.bigger_path, self._bigger_view), 1)
        layout.addLayout(self._image_column(tr("Bearbeitet"), pair.smaller_path, self._smaller_view), 1)
        restore_geometry(self, geometry)

        self._decoded = _DecodedImages()
        self._decoded.ready.connect(self._show_images)
        threading.Thread(target=_decode_pair, args=(pair, ffmpeg, self._decoded), daemon=True).start()

    def _image_column(self, title: str, path: Path, view: QLabel) -> QLayout:
        """Put the buttons for one file around its image."""
        name_label = QLabel(f"{title}: {path.name}")
        name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column = QVBoxLayout()
        column.addWidget(name_label)
        if not self._pair.is_crop:
            keep_button = QPushButton(tr("Nur dieses Bild behalten"))
            keep_button.clicked.connect(lambda: self._keep_only(path))
            column.addWidget(keep_button)
        open_button = QPushButton(tr("Im Standardprogramm öffnen"))
        open_button.clicked.connect(lambda: open_in_default_app(self, path))
        column.addWidget(view, 1)
        column.addWidget(open_button)
        return column

    def _keep_only(self, path: Path) -> None:
        """Report the chosen file and close."""
        self.keepOnlyRequested.emit(path)
        self.accept()

    def _show_images(self, bigger: QImage | None, smaller: QImage | None) -> None:
        """Show the decoded images."""
        self._bigger_image, self._smaller_image = bigger, smaller
        for view, image in ((self._bigger_view, bigger), (self._smaller_view, smaller)):
            if image is None:
                view.setText(tr("kein Bild"))
        self._draw()

    def _draw(self) -> None:
        """Draw both images as large as the smaller of both views allows."""
        if self._bigger_image is None:
            return
        available = self._bigger_view.size().boundedTo(self._smaller_view.size()) - _VIEW_MARGIN
        box = comparison_box(self._bigger_image.size(), available)
        self._bigger_view.setPixmap(draw_bigger(self._bigger_image, box))
        if self._smaller_image is not None:
            self._smaller_view.setPixmap(draw_smaller(self._smaller_image, self._bigger_image, self._pair, box))

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Fit the images to the new size."""
        super().resizeEvent(event)
        self._draw()


def _image_view() -> QLabel:
    """Return an empty view."""
    view = QLabel(tr("lädt…"))
    view.setAlignment(Qt.AlignmentFlag.AlignCenter)
    view.setMinimumSize(_MIN_VIEW_SIZE)
    return view


def _decode_pair(pair: PairCandidate, ffmpeg: str | None, decoded: _DecodedImages) -> None:
    """Decode both images, which takes seconds for large HEIC files (runs on its own thread)."""
    bigger, smaller = (decode_image(path, ffmpeg, _DECODE_SIZE) for path in (pair.bigger_path, pair.smaller_path))
    decoded.ready.emit(bigger, smaller)
