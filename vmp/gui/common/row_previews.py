"""Small rounded previews for the rows of tables and lists."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QObject, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPainterPath, QPixmap

from ...core.models import AppSettings, MediaItem, MediaKind
from .colors import Color
from .icons import Icon, icon_pixmap
from .thumbnails import ThumbnailService, ThumbRelay

_CORNER_RADIUS = 7
# More pixels than the row has, so that previews stay sharp on high-resolution screens.
_PIXEL_RATIO = 2
_PLACEHOLDER_ICON_SIZE = 18
# Far more than fit on a screen; older ones come back quickly from the cache of the service.
_MAX_REMEMBERED = 600
_WORKERS = 3


class RowPreviews(QObject):
    """Decodes the previews of the rows on the screen.

    While files are being written, nothing is decoded: Windows does not replace a file that
    somebody is reading.
    """

    changed = pyqtSignal()

    def __init__(self, settings: AppSettings, parent: QObject) -> None:
        super().__init__(parent)
        self._settings = settings
        self._size = QSize()
        self._is_whole = False
        self._pictures: dict[Path, QPixmap] = {}
        self._requested: set[Path] = set()
        self._token = 0
        self._is_paused = False
        self._service: ThumbnailService | None = None
        # Has no parent, because a preview may be finished after the window is gone.
        self._relay = ThumbRelay()
        self._relay.ready.connect(self._decoded)

    def set_look(self, size: QSize, *, is_whole: bool = False) -> None:
        """Change the size of all previews, and whether they show the whole picture or its middle."""
        if (size, is_whole) != (self._size, self._is_whole):
            self._size, self._is_whole = size, is_whole
            self.forget_all()
            self.changed.emit()

    def picture(self, item: MediaItem) -> QPixmap:
        """Return the preview of a file, or a placeholder until it is decoded."""
        known = self._pictures.get(item.path)
        if known is not None:
            return known
        self._request(item.path)
        return preview_placeholder(item.kind, self._size)

    def move(self, old: Path, new: Path) -> None:
        """Keep the preview of a file that got another name."""
        if old in self._pictures:
            self._pictures[new] = self._pictures.pop(old)

    def forget_all(self) -> None:
        """Decode everything again when it is needed."""
        self._pictures.clear()
        self.skip_waiting()

    def skip_waiting(self) -> None:
        """Drop requests that were not started yet, because other rows are on the screen now."""
        self._requested.clear()
        self._token += 1
        if self._service is not None:
            self._service.invalidate_before(self._token)

    def pause(self) -> None:
        """Stop decoding and wait until no file is open anymore."""
        self._is_paused = True
        self._requested.clear()
        if self._service is not None:
            self._service.stop()
            self._service.wait()
            self._service = None

    def resume(self) -> None:
        """Decode again."""
        self._is_paused = False
        self.changed.emit()

    def _request(self, path: Path) -> None:
        """Let a background thread decode a file, once."""
        if self._is_paused or path in self._requested:
            return
        if self._service is None:
            self._service = ThumbnailService(
                self._settings.tools.ffmpeg,
                self._relay,
                workers=_WORKERS,
                cache_mode=self._settings.lasso_thumbnail_cache_mode,
            )
        self._requested.add(path)
        self._service.submit(path, self._token)

    def _decoded(self, path: str, image: QImage | None, _token: int) -> None:
        """Remember a preview; if there is none, the placeholder stays."""
        if image is None:
            return
        if len(self._pictures) >= _MAX_REMEMBERED:
            del self._pictures[next(iter(self._pictures))]
        draw = whole_preview if self._is_whole else rounded_preview
        self._pictures[Path(path)] = draw(image, self._size)
        self.changed.emit()


def rounded_preview(image: QImage, size: QSize) -> QPixmap:
    """Cut out the middle of an image and round its corners, so that all previews have the same shape."""
    pixels = size * _PIXEL_RATIO
    scaled = image.scaled(
        pixels, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation
    )
    middle = QRect(0, 0, pixels.width(), pixels.height())
    middle.moveCenter(scaled.rect().center())
    picture, painter = _empty_picture(size)
    painter.drawImage(QRectF(0, 0, size.width(), size.height()), scaled, QRectF(middle))
    painter.end()
    return picture


def whole_preview(image: QImage, size: QSize) -> QPixmap:
    """Show all of an image on a soft background, so that portrait and landscape differ at first sight.

    The background gives every preview the same outline, or the rows would look restless.
    """
    area = QRect(0, 0, size.width(), size.height())
    place = QRect(0, 0, 0, 0)
    place.setSize(image.size().scaled(size, Qt.AspectRatioMode.KeepAspectRatio))
    place.moveCenter(area.center())
    scaled = image.scaled(
        place.size() * _PIXEL_RATIO, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
    )
    picture, painter = _empty_picture(size)
    painter.fillRect(area, QColor(Color.CONTROL.css))
    painter.drawImage(place, scaled)
    painter.end()
    return picture


def preview_placeholder(kind: MediaKind, size: QSize) -> QPixmap:
    """Return an icon on a soft background for a file whose preview is not decoded yet."""
    picture, painter = _empty_picture(size)
    area = QRect(0, 0, size.width(), size.height())
    painter.fillRect(area, QColor(Color.CONTROL.css))
    icon = Icon.IMAGE if kind == MediaKind.IMAGE else Icon.VIDEO
    place = QRect(0, 0, _PLACEHOLDER_ICON_SIZE, _PLACEHOLDER_ICON_SIZE)
    place.moveCenter(area.center())
    painter.drawPixmap(place, icon_pixmap(icon, Color.TEXT_FAINT, _PLACEHOLDER_ICON_SIZE, _PIXEL_RATIO))
    painter.end()
    return picture


def _empty_picture(size: QSize) -> tuple[QPixmap, QPainter]:
    """Return a transparent picture and a painter that stays inside its round corners."""
    picture = QPixmap(size * _PIXEL_RATIO)
    picture.setDevicePixelRatio(_PIXEL_RATIO)
    picture.fill(Qt.GlobalColor.transparent)
    painter = QPainter(picture)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    corners = QPainterPath()
    corners.addRoundedRect(QRectF(0, 0, size.width(), size.height()), _CORNER_RADIUS, _CORNER_RADIUS)
    painter.setClipPath(corners)
    return picture, painter
