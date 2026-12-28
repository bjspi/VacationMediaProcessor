"""The icons of the app: line drawings that take on the colors of the design."""

from __future__ import annotations

from enum import StrEnum

from PyQt6.QtCore import QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPixmap, QPixmapCache
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import QAbstractButton

from .colors import Color
from .theme import asset_path

# Larger than any icon on the screen, so that Qt only ever has to shrink it.
_BUTTON_ICON_SIZE = 64

# In front of the text of a button. Qt itself leaves too little space between the two.
_LABEL_ICON_SIZE = 17
_LABEL_ICON_GAP = 5


class Icon(StrEnum):
    """File names in ``assets/icons`` by what the icons stand for."""

    ADJUST = "sliders-horizontal"
    ARROW = "arrow-right"
    CLOCK = "clock"
    CLOSED = "chevron-right"
    COLUMNS = "columns-3"
    DATE_MISSING = "calendar-x"
    DONE = "circle-check"
    EXPLORER = "external-link"
    FOLDER = "folder-open"
    GPS = "map-pin"
    GPS_MISSING = "map-pin-off"
    IMAGE = "image"
    LASSO = "route"
    LOG_FILE = "file-text"
    LOG_PANEL = "panel-bottom"
    MOON = "moon"
    MORE = "chevron-down"
    PAIRS = "images"
    PROGRAM = "app-window"
    READY = "check"
    RECENT = "history"
    REMOVE = "list-x"
    REPORT = "file-spreadsheet"
    REVIEW = "triangle-alert"
    ROTATE = "rotate-cw"
    RUN = "play"
    SAVE = "save"
    SCAN = "scan-search"
    SELECTION = "list-checks"
    SIZE = "hard-drive"
    SUN = "sun"
    TAG = "tag"
    TEXT_DIFF = "file-diff"
    VIDEO = "video"
    VIDEO_PROGRAM = "clapperboard"


def icon_pixmap(icon: Icon, color: Color, size: int, device_ratio: float = 1.0) -> QPixmap:
    """Return an icon with an edge of ``size`` logical pixels."""
    pixels = round(size * device_ratio)
    key = f"vmp-icon/{icon}/{color.css}/{pixels}"
    pixmap = QPixmapCache.find(key)
    if pixmap is None:
        pixmap = _render(icon, color, pixels)
        QPixmapCache.insert(key, pixmap)
    pixmap.setDevicePixelRatio(device_ratio)
    return pixmap


def themed_icon(icon: Icon, color: Color = Color.TEXT) -> QIcon:
    """Return an icon for buttons and menus, including its disabled look."""
    themed = QIcon(icon_pixmap(icon, color, _BUTTON_ICON_SIZE))
    themed.addPixmap(icon_pixmap(icon, Color.TEXT_DISABLED, _BUTTON_ICON_SIZE), QIcon.Mode.Disabled)
    return themed


def set_label_icon(button: QAbstractButton, icon: Icon, color: Color = Color.TEXT) -> None:
    """Put an icon in front of the text of a button."""
    themed = QIcon(_with_gap(icon_pixmap(icon, color, _BUTTON_ICON_SIZE)))
    themed.addPixmap(_with_gap(icon_pixmap(icon, Color.TEXT_DISABLED, _BUTTON_ICON_SIZE)), QIcon.Mode.Disabled)
    button.setIcon(themed)
    button.setIconSize(QSize(_LABEL_ICON_SIZE + _LABEL_ICON_GAP, _LABEL_ICON_SIZE))


def _with_gap(pixmap: QPixmap) -> QPixmap:
    """Return the picture with the space between icon and text at its right."""
    wider = QPixmap(pixmap.width() + pixmap.height() * _LABEL_ICON_GAP // _LABEL_ICON_SIZE, pixmap.height())
    wider.fill(Qt.GlobalColor.transparent)
    painter = QPainter(wider)
    painter.drawPixmap(0, 0, pixmap)
    painter.end()
    return wider


def _render(icon: Icon, color: Color, pixels: int) -> QPixmap:
    """Draw the file and fill its lines, which are black there, with the given color."""
    pixmap = QPixmap(pixels, pixels)
    pixmap.fill(Qt.GlobalColor.transparent)
    area = QRectF(pixmap.rect())
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(str(asset_path(f"icons/{icon}.svg"))).render(painter, area)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(area, QColor(color.css))
    painter.end()
    return pixmap
