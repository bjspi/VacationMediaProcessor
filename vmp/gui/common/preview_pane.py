"""Preview of one file, as large as the space allows."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QImage, QMouseEvent, QPixmap, QResizeEvent
from PyQt6.QtWidgets import QLabel, QSizePolicy

from ...core.i18n import tr
from ...core.models import AppSettings
from .image_decoding import decode_image
from .thumbnails import ImageCache, ThumbKey, thumb_key

# Sharp on a large screen with a wide side panel; full photos would only cost time.
_DECODE_SIZE = 1280

# Well over a hundred previews, for as long as the app runs. Not shared with the small thumbnails,
# which a few large previews would push out.
_CACHE = ImageCache(512 * 1024 * 1024)


class PreviewLabel(QLabel):
    """Shows a picture as large as the label allows, or a text."""

    doubleClicked = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._picture = QPixmap()
        self.setObjectName("preview")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # The layout decides about the size. Following the picture would let both grow in turns.
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.show_hint()

    def show_hint(self) -> None:
        """Say how to get a preview."""
        self.show_text(tr("Wähle eine Datei in der Tabelle aus."))

    def show_text(self, text: str) -> None:
        """Replace the picture by a text."""
        self._picture = QPixmap()
        self.setText(text)

    def show_picture(self, picture: QPixmap) -> None:
        """Replace the text by a picture."""
        self._picture = picture
        self._fit_picture()

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Fit the picture to the new size."""
        super().resizeEvent(event)
        self._fit_picture()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """Report a double click of the left button."""
        super().mouseDoubleClickEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit()

    def _fit_picture(self) -> None:
        """Scale the original picture, so that repeated resizing does not blur it."""
        if not self._picture.isNull():
            self.setPixmap(
                self._picture.scaled(
                    self.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
            )


class _DecodedPreview(QObject):
    """Hands a decoded file to the GUI thread; has no parent, as it may outlive the window."""

    ready = pyqtSignal(int, object)  # request, QImage | None


class PreviewController(QObject):
    """Decodes the selected file in the background.

    One file at a time is enough: while the user moves quickly through the table, all
    files but the last one are skipped. Files seen before are shown at once.
    """

    def __init__(self, label: PreviewLabel, settings: AppSettings) -> None:
        super().__init__(label)
        self._label = label
        self._settings = settings
        self._latest_request = 0
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="preview")
        self._decoded = _DecodedPreview()
        self._decoded.ready.connect(self._show)

    def clear(self) -> None:
        """Show nothing, also when a file is still being decoded."""
        self._latest_request += 1
        self._label.show_hint()

    def request(self, path: Path) -> None:
        """Show the preview of a file as soon as it is decoded."""
        self._latest_request += 1
        key = thumb_key(path, _DECODE_SIZE)
        known = _CACHE.get(key)
        if known is not None:
            self._label.show_picture(QPixmap.fromImage(known))
            return
        self._label.show_text(tr("Vorschau wird geladen …"))
        self._pool.submit(self._decode, self._latest_request, path, key)

    def wait_until_idle(self) -> None:
        """Return once no file is open anymore: Windows does not replace a file that somebody is reading."""
        self._pool.submit(lambda: None).result()

    def _decode(self, request: int, path: Path, key: ThumbKey) -> None:
        """Decode a file unless another one was selected in the meantime (background thread)."""
        if request != self._latest_request:
            return
        image = decode_image(path, self._settings.tools.ffmpeg, _DECODE_SIZE)
        if image is not None:
            _CACHE.put(key, image)
        self._decoded.ready.emit(request, image)

    def _show(self, request: int, image: QImage | None) -> None:
        """Show a decoded image if it still belongs to the selected file."""
        if request != self._latest_request:
            return
        if image is None:
            self._label.show_text(tr("Keine Vorschau verfügbar"))
        else:
            self._label.show_picture(QPixmap.fromImage(image))
