"""Builds menus, panels and status bar of the main window."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ...core.i18n import tr
from ..common.colors import Color
from ..common.icons import Icon, themed_icon
from ..common.preview_pane import PreviewController, PreviewLabel
from ..common.widgets import ElidedLabel
from .header import build_header
from .overview import Overview
from .start_page import StartPage
from .table import Column, MediaTable
from .workflow import WorkflowPanel

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .window import MainWindow

_SPACING = 10
_WINDOW_MARGIN = 16
_MIN_SIDE_WIDTH = 350
_MIN_PREVIEW_HEIGHT = 200
_MIN_DETAILS_HEIGHT = 150
_STATUS_INDENT = 14  # in line with the contents of the panels above and below
_VIEW_ICON_SIZE = QSize(18, 18)


def build_ui(window: MainWindow) -> None:
    """Build all widgets; those that change later are attached to ``window``."""
    _build_menus(window)
    window.splitter = QSplitter(Qt.Orientation.Horizontal)
    window.splitter.addWidget(_work_panel(window))
    window.splitter.addWidget(_side_panel(window))
    window.splitter.setHandleWidth(_SPACING)
    window.splitter.setStretchFactor(0, 1)
    window.splitter.setStretchFactor(1, 0)
    side_width = window.settings_model.sidebar_width
    window.splitter.setSizes([max(window.width() - side_width, 0), side_width])
    root = QWidget()
    layout = QHBoxLayout(root)
    layout.setContentsMargins(_WINDOW_MARGIN, 14, _WINDOW_MARGIN, 4)
    layout.addWidget(window.splitter, 1)
    window.setCentralWidget(root)
    window.setStatusBar(_status_bar(window))


def _build_menus(window: MainWindow) -> None:
    """Build the menu bar."""
    tools = window.settings_model.tools
    window.open_action = _action(window, tr("Ordner öffnen"), Icon.FOLDER, window.choose_folder)
    window.log_action = QAction(themed_icon(Icon.LOG_PANEL), tr("Log-Panel"), window)
    window.log_action.setCheckable(True)

    window.menuBar().addMenu(tr("Datei")).addAction(window.open_action)
    tools_menu = window.menuBar().addMenu("Tools")
    tools_menu.addActions(
        [
            _action(
                window,
                tr("XnConvert öffnen"),
                Icon.PROGRAM,
                lambda: window.launch_configured_tool(tools.xnconvert_gui, "XnConvert", False),
            ),
            _action(
                window,
                tr("XnView MP öffnen"),
                Icon.PAIRS,
                lambda: window.launch_configured_tool(tools.xnviewmp, "XnView MP", True),
            ),
            _action(
                window,
                tr("Shutter Encoder öffnen"),
                Icon.VIDEO_PROGRAM,
                lambda: window.launch_configured_tool(tools.shutter_encoder, "Shutter Encoder", False),
            ),
        ]
    )
    tools_menu.addSeparator()
    tools_menu.addAction(window.log_action)
    tools_menu.addAction(_action(window, tr("Logfile öffnen"), Icon.LOG_FILE, window.open_logfile))
    settings_menu = window.menuBar().addMenu("Settings")
    settings_menu.addAction(_action(window, tr("Settings öffnen ..."), Icon.ADJUST, window.open_settings_dialog))
    settings_menu.addSeparator()
    settings_menu.addAction(
        _action(window, tr("Aktuelle Einstellungen speichern"), Icon.SAVE, window.save_current_settings)
    )


def _action(window: MainWindow, text: str, icon: Icon, triggered: Callable[[], None]) -> QAction:
    """Return a menu entry."""
    action = QAction(themed_icon(icon), text, window)
    action.triggered.connect(triggered)
    return action


def _work_panel(window: MainWindow) -> QWidget:
    """Build the left side: header, status, and below them the start page or everything about the open folders."""
    start_page = StartPage(window.settings_model.recent_folders)
    start_page.browseRequested.connect(window.choose_folder)
    start_page.folderChosen.connect(window.open_folder)
    window.pages = QStackedWidget()
    window.pages.addWidget(start_page)
    window.pages.addWidget(_files_panel(window))
    panel = QWidget()
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(_SPACING)
    layout.addWidget(build_header(window))
    layout.addWidget(_status_line(window))
    layout.addWidget(window.pages, 1)
    return panel


def _status_line(window: MainWindow) -> QWidget:
    """Build the line below the buttons that says what the app is doing, with its progress during work."""
    window.status_label = ElidedLabel(tr("Bereit. Settings rechts kannst du schon vorbereiten."))
    window.status_label.setObjectName("statusLabel")
    window.progress = QProgressBar()
    window.progress.setRange(0, 100)
    window.progress.setTextVisible(False)
    size_policy = window.progress.sizePolicy()
    size_policy.setRetainSizeWhenHidden(True)  # Otherwise the table would jump whenever work starts or ends.
    window.progress.setSizePolicy(size_policy)
    window.progress.hide()
    line = QWidget()
    layout = QVBoxLayout(line)
    layout.setContentsMargins(_STATUS_INDENT, 0, _STATUS_INDENT, 0)
    layout.setSpacing(5)
    layout.addWidget(window.status_label)
    layout.addWidget(window.progress)
    return line


def _files_panel(window: MainWindow) -> QWidget:
    """Build the media table with the cards that filter it, and connect what the user does with them."""
    window.table = MediaTable(window.settings_model)
    window.table.removalRequested.connect(window.remove_selected_rows_from_table)
    # The dialog must not open before Windows has finished the drag.
    window.table.droppedOnFile.connect(window.align_times_with, Qt.ConnectionType.QueuedConnection)
    window.table.rowsSelected.connect(window.update_selection)
    window.table.doubleClicked.connect(window._on_table_double_clicked)
    window.table.customContextMenuRequested.connect(window._show_table_context_menu)
    window.overview = Overview()
    window.overview.setContentsMargins(6, 6, 6, 0)
    window.overview.groupChosen.connect(window.table.show_group)
    panel = QFrame()
    panel.setObjectName("tablePanel")
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(4, 4, 4, 4)
    layout.setSpacing(4)
    top_row = QHBoxLayout()
    top_row.addWidget(window.overview, 1)
    top_row.addWidget(_view_button(window.table), alignment=Qt.AlignmentFlag.AlignVCenter)
    layout.addLayout(top_row)
    layout.addWidget(window.table, 1)
    return panel


def _view_button(table: MediaTable) -> QToolButton:
    """Build the visible way to the menu that a right click on the table header opens."""
    button = QToolButton()
    button.setObjectName("viewButton")
    button.setIcon(themed_icon(Icon.COLUMNS, Color.TEXT_MUTED))
    button.setIconSize(_VIEW_ICON_SIZE)
    button.setToolTip(tr("Spalten und Vorschaubilder"))
    button.setAccessibleName(tr("Spalten und Vorschaubilder"))
    button.clicked.connect(lambda: table.open_view_menu(button.mapToGlobal(button.rect().bottomLeft())))
    return button


def _side_panel(window: MainWindow) -> QWidget:
    """Build the right side: workflow settings, preview and details of the selected file."""
    window.workflow = WorkflowPanel(window.settings_model)
    window.workflow.plans_outdated.connect(window._on_workflow_settings_changed)
    window.workflow.analysis_outdated.connect(window._on_analysis_settings_changed)
    window.workflow.metadata.place_check.toggled.connect(partial(window.table.show_column, Column.PLACE))
    window.workflow.run.readback_diff_button.clicked.connect(window.open_readback_diff)
    preview = PreviewLabel()
    preview.doubleClicked.connect(window.open_previewed_file)
    window._preview_controller = PreviewController(preview, window.settings_model)
    window.details = QTextEdit()
    window.details.setObjectName("details")
    window.details.setReadOnly(True)
    window.details.setPlaceholderText(
        tr("Hier stehen Aufnahmedatum, Kamera und geplante Schritte der gewählten Datei.")
    )
    preview.setMinimumHeight(_MIN_PREVIEW_HEIGHT)
    window.details.setMinimumHeight(_MIN_DETAILS_HEIGHT)
    content = QWidget()
    content.setObjectName("sideContent")
    layout = QVBoxLayout(content)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(_SPACING)
    layout.addWidget(window.workflow)
    layout.addWidget(preview, 3)
    layout.addWidget(window.details, 2)

    scroll = window.side_scroll = QScrollArea()
    scroll.setObjectName("sideScroll")
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setMinimumWidth(_MIN_SIDE_WIDTH)
    scroll.setWidget(content)
    return scroll


def _status_bar(window: MainWindow) -> QStatusBar:
    """Build the bottom bar with counts and sizes of the files."""
    window.stats_label = QLabel()
    window.stats_label.setObjectName("hint")
    bar = QStatusBar(window)
    bar.setContentsMargins(_WINDOW_MARGIN, 0, 0, 0)
    bar.addPermanentWidget(window.stats_label)
    return bar
