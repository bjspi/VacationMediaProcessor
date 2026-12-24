"""The card at the top of the main window: name, open folders, and all actions."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLayout, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from ...core.i18n import tr
from ..common.colors import Color, are_colors_dark
from ..common.icons import Icon, themed_icon
from ..common.theme import app_icon_path
from ..common.widgets import ElidedLabel
from .action_bar import build_action_bar

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .window import MainWindow

_LOGO_SIZE = 34
# The picture has more pixels than the label, so that it stays sharp on high-resolution screens.
_LOGO_PIXEL_RATIO = 3
_SMALL_BUTTON_SIZE = QSize(34, 34)
_SMALL_ICON_SIZE = QSize(18, 18)


def build_header(window: MainWindow) -> QWidget:
    """Create the header; everything in it that changes later is attached to ``window``."""
    header = QFrame()
    header.setObjectName("header")
    layout = QVBoxLayout(header)
    layout.setContentsMargins(14, 10, 14, 8)
    layout.setSpacing(6)
    layout.addLayout(_title_row(window))
    layout.addWidget(build_action_bar(window))
    return header


def _title_row(window: MainWindow) -> QLayout:
    """Build logo, title, the names of the open folders, and the buttons for look and settings."""
    title = QLabel("Vacation Media Processor")
    title.setObjectName("appTitle")
    window.folder_label = ElidedLabel(tr("Kein Ordner geöffnet"))
    window.folder_label.setObjectName("folderLabel")
    window.folder_label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    window.folder_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    design_icon, design_tooltip = (
        (Icon.SUN, tr("Zum hellen Design wechseln"))
        if are_colors_dark()
        else (Icon.MOON, tr("Zum dunklen Design wechseln"))
    )
    row = QHBoxLayout()
    row.setSpacing(10)
    row.addWidget(_logo())
    row.addWidget(title)
    row.addWidget(window.folder_label, 1)
    row.addStretch(0)
    row.addWidget(_small_button(design_icon, design_tooltip, window.toggle_design))
    row.addWidget(_small_button(Icon.ADJUST, tr("Settings öffnen ..."), window.open_settings_dialog))
    return row


def _logo() -> QLabel:
    """Return the app icon."""
    edge = _LOGO_SIZE * _LOGO_PIXEL_RATIO
    picture = QPixmap(str(app_icon_path())).scaled(
        edge, edge, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
    )
    picture.setDevicePixelRatio(_LOGO_PIXEL_RATIO)
    logo = QLabel()
    logo.setPixmap(picture)
    return logo


def _small_button(icon: Icon, tooltip: str, clicked: Callable[[], None]) -> QToolButton:
    """Return a button without a frame."""
    button = QToolButton()
    button.setIcon(themed_icon(icon, Color.TEXT_MUTED))
    button.setIconSize(_SMALL_ICON_SIZE)
    button.setFixedSize(_SMALL_BUTTON_SIZE)
    button.setToolTip(tooltip)
    button.setAccessibleName(tooltip)
    button.clicked.connect(clicked)
    return button
