"""The buttons of the main window in the order of the workflow: open, run, review, repair, export."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QAction, QResizeEvent
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QMenu, QToolButton, QWidget

from ...core.i18n import tr
from ..common.colors import Color
from ..common.icons import Icon, set_label_icon, themed_icon
from ..common.widgets import ActionButton, BadgeButton

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .window import MainWindow

_RUN_HEIGHT = 42
_MENU_ICON_SIZE = QSize(16, 16)
_RUN_MENU_WIDTH = 28
_SEPARATOR_SIZE = QSize(1, 36)
_SEPARATOR_MARGIN = 6
_MIN_WIDTH = 400


def build_action_bar(window: MainWindow) -> ActionBar:
    """Create the bar; every action that is disabled at times is attached to ``window``."""
    open_button = _button(
        ActionButton(tr("Ordner"), Icon.FOLDER, tr("Ordner öffnen"), Color.ACCENT), window.choose_folder
    )
    window.scan_button = _button(
        ActionButton("Scan", Icon.SCAN, tr("Medien scannen und Plan bauen"), Color.ACCENT), window.scan
    )
    window.lasso_button = _button(
        ActionButton(
            tr("Reise-Lasso"),
            Icon.LASSO,
            tr("Reise-Lasso: Medien per Karte/Datum auswählen und in einen Ordner verschieben"),
        ),
        window.open_trip_lasso,
    )
    window.pairs_button = _button(
        BadgeButton(tr("Paare"), Icon.PAIRS, tr("Doppelte iPhone-Paare (IMG / IMG_E) aufräumen")),
        window.open_pair_cleanup,
    )
    window.gps_repair_button = _button(
        BadgeButton(
            tr("GPS fehlt"), Icon.GPS_MISSING, tr("Fehlende GPS-Positionen automatisch oder per Karte ergänzen")
        ),
        window.open_gps_repair,
    )
    window.missing_button = _button(
        BadgeButton(tr("Datum fehlt"), Icon.DATE_MISSING, tr("Dateien ohne core EXIF-Datum anzeigen")),
        window.show_missing_exif,
    )
    window.jpeg_fix_button = _button(
        ActionButton("JPG Fix", Icon.ROTATE, tr("JPG Fix: EXIF-Rotation und EXIF-Thumbnail neu bauen")),
        window.run_jpeg_maintenance,
    )
    window.export_button = _button(
        ActionButton("Excel", Icon.REPORT, tr("Excel-Report exportieren")), window.export_excel
    )
    explorer_button = _button(
        ActionButton("Explorer", Icon.EXPLORER, tr("Den Ordner der aktiven Datei im Explorer öffnen")),
        window.open_active_item_location,
    )
    return ActionBar(
        [open_button, window.scan_button],
        [_run_button(window)],
        [
            window.lasso_button,
            window.pairs_button,
            window.gps_repair_button,
            window.missing_button,
            window.jpeg_fix_button,
        ],
        [window.export_button, explorer_button],
    )


class ActionBar(QWidget):
    """Groups of buttons, which lose their names when there is not enough space for them."""

    def __init__(self, *groups: list[QWidget]) -> None:
        super().__init__()
        self._buttons = [widget for group in groups for widget in group if isinstance(widget, ActionButton)]
        self._is_showing_names = True
        self._width_with_names = 0
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        for number, group in enumerate(groups):
            if number:
                row.addSpacing(_SEPARATOR_MARGIN)
                row.addWidget(_separator())
                row.addSpacing(_SEPARATOR_MARGIN)
            for widget in group:
                row.addWidget(widget)
        row.addStretch(1)

    def minimumSizeHint(self) -> QSize:
        """Allow less than the layout asks for; :meth:`resizeEvent` then makes the buttons smaller."""
        return QSize(_MIN_WIDTH, super().minimumSizeHint().height())

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Show the names if they fit."""
        super().resizeEvent(event)
        if self._is_showing_names:
            self._width_with_names = self.layout().minimumSize().width()
        is_wide_enough = event.size().width() >= self._width_with_names
        if is_wide_enough != self._is_showing_names:
            self._is_showing_names = is_wide_enough
            for button in self._buttons:
                button.show_name(is_wide_enough)


def _button(button: ActionButton, clicked: Callable[[], None]) -> ActionButton:
    """Connect a button."""
    button.clicked.connect(clicked)
    return button


def _run_button(window: MainWindow) -> QWidget:
    """Build the main button, with a menu for running only a part."""
    window.run_button = QToolButton()
    window.run_button.setObjectName("runButton")
    window.run_button.setText(tr("Alles verarbeiten"))
    window.run_button.setToolTip(tr("Alle geplanten Schritte ausführen"))
    window.run_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    set_label_icon(window.run_button, Icon.RUN, Color.ON_ACCENT)
    window.run_button.setFixedHeight(_RUN_HEIGHT)
    window.run_button.clicked.connect(window.run_all)

    menu = QMenu(window)
    window.run_images_action = _menu_action(menu, Icon.IMAGE, tr("Nur Bilder"), window.run_images)
    window.run_videos_action = _menu_action(menu, Icon.VIDEO, tr("Nur Videos"), window.run_videos)
    window.run_selected_action = _menu_action(menu, Icon.SELECTION, tr("Nur ausgewählte Dateien"), window.run_selected)
    window.run_menu_button = QToolButton()
    window.run_menu_button.setObjectName("runMenuButton")
    window.run_menu_button.setIcon(themed_icon(Icon.MORE, Color.ON_ACCENT))
    window.run_menu_button.setIconSize(_MENU_ICON_SIZE)
    window.run_menu_button.setFixedSize(_RUN_MENU_WIDTH, _RUN_HEIGHT)
    window.run_menu_button.setToolTip(tr("Nur einen Teil verarbeiten"))
    window.run_menu_button.setAccessibleName(tr("Nur einen Teil verarbeiten"))
    window.run_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    window.run_menu_button.setMenu(menu)

    pair = QWidget()
    row = QHBoxLayout(pair)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(0)
    row.addWidget(window.run_button)
    row.addWidget(window.run_menu_button)
    return pair


def _menu_action(menu: QMenu, icon: Icon, text: str, triggered: Callable[[], None]) -> QAction:
    """Add an entry to a menu."""
    action = menu.addAction(themed_icon(icon), text)
    action.triggered.connect(triggered)
    return action


def _separator() -> QFrame:
    """Return a thin vertical line."""
    line = QFrame()
    line.setObjectName("separator")
    line.setFixedSize(_SEPARATOR_SIZE)
    return line
