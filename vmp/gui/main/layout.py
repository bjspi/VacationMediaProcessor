"""Builds menus, panels and status bar of the main window."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QProgressBar,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ...core.i18n import tr
from ..common.icons import Icon, themed_icon
from ..common.preview_pane import PreviewController, PreviewLabel
from ..common.widgets import ElidedLabel
from .header import build_header
from .overview import Overview
from .start_page import StartPage
from .table import MediaTable
from .workflow import WorkflowPanel

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .window import MainWindow

_SPACING = 10
_WINDOW_MARGIN = 16
_SIDE_WIDTH = 390
_MIN_SIDE_WIDTH = 350
_MIN_PREVIEW_HEIGHT = 200
_MIN_DETAILS_HEIGHT = 150


def build_ui(window: MainWindow) -> None:
    """Build all widgets; those that change later are attached to ``window``."""
    _build_menus(window)
    window.splitter = QSplitter(Qt.Orientation.Horizontal)
    window.splitter.addWidget(_work_panel(window))
    window.splitter.addWidget(_side_panel(window))
    window.splitter.setHandleWidth(_SPACING)
    window.splitter.setStretchFactor(0, 1)
    window.splitter.setStretchFactor(1, 0)
    window.splitter.setSizes([window.width() - _SIDE_WIDTH, _SIDE_WIDTH])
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
    """Build the left side: header, and below it the start page or everything about the open folders."""
    start_page = StartPage(window.settings_model.recent_folders)
    start_page.browseRequested.connect(window.choose_folder)
    start_page.folderChosen.connect(window.open_folder)
    window.pages = QStackedWidget()
    window.pages.addWidget(start_page)
    window.pages.addWidget(_files_page(window))
    panel = QWidget()
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(_SPACING)
    layout.addWidget(build_header(window))
    layout.addLayout(_progress_row(window))
    layout.addWidget(window.pages, 1)
    return panel


def _files_page(window: MainWindow) -> QWidget:
    """Build the overview and the table."""
    table_panel = _table_panel(window)
    window.overview = Overview()
    window.overview.groupChosen.connect(window.table.show_group)
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(_SPACING)
    layout.addWidget(window.overview)
    layout.addWidget(table_panel, 1)
    return page


def _progress_row(window: MainWindow) -> QLayout:
    """Build the status text and the progress bar, which is only visible during work."""
    window.progress = QProgressBar()
    window.progress.setRange(0, 100)
    window.progress.setTextVisible(False)
    # The space stays reserved, so that nothing jumps when work starts.
    policy = window.progress.sizePolicy()
    policy.setRetainSizeWhenHidden(True)
    window.progress.setSizePolicy(policy)
    window.progress.hide()
    window.status_label = ElidedLabel(tr("Bereit. Settings rechts kannst du schon vorbereiten."))
    window.status_label.setObjectName("statusLabel")
    column = QVBoxLayout()
    column.setContentsMargins(4, 0, 4, 0)
    column.setSpacing(5)
    column.addWidget(window.status_label)
    column.addWidget(window.progress)
    return column


def _table_panel(window: MainWindow) -> QWidget:
    """Build the media table and connect what the user does with it."""
    window.table = MediaTable(window.settings_model)
    window.table.removalRequested.connect(window.remove_selected_rows_from_table)
    # The dialog must not open before Windows has finished the drag.
    window.table.droppedOnFile.connect(window.align_times_with, Qt.ConnectionType.QueuedConnection)
    window.table.rowsSelected.connect(window.update_selection)
    window.table.doubleClicked.connect(window._on_table_double_clicked)
    window.table.customContextMenuRequested.connect(window._show_table_context_menu)
    panel = QFrame()
    panel.setObjectName("tablePanel")
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(4, 4, 4, 4)
    layout.setSpacing(0)
    layout.addWidget(window.table)
    return panel


def _side_panel(window: MainWindow) -> QWidget:
    """Build the right side: workflow settings, preview and details of the selected file."""
    window.workflow = WorkflowPanel(window.settings_model)
    window.workflow.plans_outdated.connect(window._on_workflow_settings_changed)
    window.workflow.analysis_outdated.connect(window._on_analysis_settings_changed)
    window.workflow.run.readback_diff_button.clicked.connect(window.open_readback_diff)
    preview = PreviewLabel()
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

    scroll = QScrollArea()
    scroll.setObjectName("sideScroll")
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setMinimumWidth(_MIN_SIDE_WIDTH)
    scroll.setWidget(content)
    return scroll


def _status_bar(window: MainWindow) -> QStatusBar:
    """Build the bottom bar with media counts and sizes."""
    window.stats_label = QLabel(tr("Bereit"))
    window.stats_label.setObjectName("statusLabel")
    bar = QStatusBar(window)
    bar.setContentsMargins(_WINDOW_MARGIN, 0, 0, 0)
    bar.addWidget(window.stats_label, 1)
    return bar
