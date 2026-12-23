"""Builder for the main window's branded top action bar."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from ...core.i18n import tr
from ..common.theme import app_icon_path, asset_icon
from ..common.widgets import BadgeHeaderButton

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .window import MainWindow

_LOGO_SIZE = 56
_LOGO_IMAGE_SIZE = 52


def build_header(window: MainWindow) -> QWidget:
    """Create the header bar; every button that changes later is attached to ``window``."""
    header = QFrame()
    header.setObjectName("header")
    layout = QVBoxLayout(header)
    layout.setContentsMargins(14, 12, 14, 12)
    layout.setSpacing(10)
    layout.addLayout(_brand_row(window))
    layout.addLayout(_action_row(window))
    return header


def _brand_row(window: MainWindow) -> QLayout:
    """Build logo, title and the label of the open folder."""
    logo = QLabel()
    logo.setObjectName("logo")
    logo.setPixmap(
        QPixmap(str(app_icon_path())).scaled(
            _LOGO_IMAGE_SIZE,
            _LOGO_IMAGE_SIZE,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    )
    logo.setFixedSize(_LOGO_SIZE, _LOGO_SIZE)
    logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
    title = QLabel("Vacation Media Processor")
    title.setObjectName("appTitle")
    subtitle = QLabel(tr("Fotos, Videos, EXIF und Rename in einem sicheren Batch-Workflow"))
    subtitle.setObjectName("appSubtitle")
    window.folder_label = QLabel(tr("Kein Ordner geöffnet"))
    window.folder_label.setObjectName("folderLabel")
    titles = QVBoxLayout()
    titles.setSpacing(2)
    titles.addWidget(title)
    titles.addWidget(subtitle)
    titles.addWidget(window.folder_label)
    row = QHBoxLayout()
    row.setSpacing(12)
    row.addWidget(logo)
    row.addLayout(titles, 1)
    return row


def _action_row(window: MainWindow) -> QLayout:
    """Build the buttons in the order of the workflow: open, scan, run, review, repair."""
    icon = window.style().standardIcon
    pixmap = QStyle.StandardPixmap
    open_button = _action_button(
        tr("Ordner"), icon(pixmap.SP_DirOpenIcon), tr("Ordner öffnen"), window.choose_folder, "primaryButton"
    )
    window.scan_button = _action_button(
        "Scan", icon(pixmap.SP_BrowserReload), tr("Medien scannen und Plan bauen"), window.scan, "secondaryButton"
    )
    window.run_button = _action_button(
        "Run", icon(pixmap.SP_MediaPlay), tr("Alle geplanten Schritte ausführen"), window.run_all, "runButton"
    )
    window.run_images_button = _action_button(
        "Img", icon(pixmap.SP_FileIcon), tr("Nur Bild-Pläne ausführen"), window.run_images, "secondaryButton"
    )
    window.run_videos_button = _action_button(
        "Vid", icon(pixmap.SP_ComputerIcon), tr("Nur Video-Pläne ausführen"), window.run_videos, "secondaryButton"
    )
    window.run_selected_button = _action_button(
        "Sel",
        icon(pixmap.SP_DialogApplyButton),
        tr("Ausgewählte Dateien verarbeiten"),
        window.run_selected,
        "secondaryButton",
    )
    window.export_button = _action_button(
        "XLS", icon(pixmap.SP_DialogSaveButton), tr("Excel-Report exportieren"), window.export_excel
    )
    window.missing_button = _badge_button(
        "EXIF",
        icon(pixmap.SP_MessageBoxWarning),
        tr("Dateien ohne core EXIF-Datum anzeigen"),
        window.show_missing_exif,
    )
    window.jpeg_fix_button = _action_button(
        "JPG",
        asset_icon("rotate.svg"),
        tr("JPG Fix: EXIF-Rotation und EXIF-Thumbnail neu bauen"),
        window.run_jpeg_maintenance,
    )
    explorer_button = _action_button(
        "EX",
        icon(pixmap.SP_DirOpenIcon),
        tr("Den Ordner der aktiven Datei im Explorer öffnen"),
        window.open_active_item_location,
    )
    window.lasso_button = _action_button(
        "Trip",
        asset_icon("lasso.svg"),
        tr("Reise-Lasso: Medien per Karte/Datum auswählen und in einen Ordner verschieben"),
        window.open_trip_lasso,
    )
    window.pairs_button = _badge_button(
        "Pairs",
        asset_icon("pairs.svg"),
        tr("Doppelte iPhone-Paare (IMG / IMG_E) aufräumen"),
        window.open_pair_cleanup,
    )
    window.gps_repair_button = _badge_button(
        "Missing GPS",
        asset_icon("gps_missing.svg"),
        tr("Fehlende GPS-Positionen automatisch oder per Karte ergänzen"),
        window.open_gps_repair,
    )
    row = QHBoxLayout()
    row.setSpacing(6)
    for button in (
        open_button,
        window.scan_button,
        window.run_button,
        window.run_images_button,
        window.run_videos_button,
        window.run_selected_button,
        window.export_button,
        window.missing_button,
        window.jpeg_fix_button,
        explorer_button,
        window.lasso_button,
        window.pairs_button,
        window.gps_repair_button,
    ):
        row.addWidget(button)
    row.addStretch(1)
    return row


def _action_button(
    name: str, icon: QIcon, tooltip: str, clicked: Callable[[], None], style_name: str = "ghostButton"
) -> QPushButton:
    """Build a compact button that shows only its icon."""
    button = QPushButton()
    _set_up(button, name, icon, tooltip, clicked, style_name)
    return button


def _badge_button(name: str, icon: QIcon, tooltip: str, clicked: Callable[[], None]) -> BadgeHeaderButton:
    """Build an icon button with a counter."""
    button = BadgeHeaderButton()
    _set_up(button, name, icon, tooltip, clicked, "ghostButton")
    return button


def _set_up(
    button: QPushButton, name: str, icon: QIcon, tooltip: str, clicked: Callable[[], None], style_name: str
) -> None:
    """Give all buttons of the bar the same size; the name is only for screen readers."""
    button.setAccessibleName(name)
    button.setObjectName(style_name)
    button.setProperty("headerAction", True)
    button.setIcon(icon)
    button.setIconSize(QSize(20, 20))
    button.setFixedSize(44, 36)
    button.setToolTip(tooltip)
    button.clicked.connect(clicked)
