"""Builds menus, panels and status bar of the main window."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QScrollArea,
    QSplitter,
    QStatusBar,
    QStyle,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ...core.i18n import tr
from ..common.theme import asset_icon
from .header import build_header
from .preview_pane import PreviewController, PreviewLabel
from .table import MediaTable
from .workflow import WorkflowPanel

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .window import MainWindow


def build_ui(window: MainWindow) -> None:
    """Build all widgets; those that change later are attached to ``window``."""
    _build_menus(window)
    window.splitter = QSplitter(Qt.Orientation.Horizontal)
    window.splitter.addWidget(_work_panel(window))
    window.splitter.addWidget(_side_panel(window))
    window.splitter.setStretchFactor(0, 1)
    window.splitter.setStretchFactor(1, 0)
    root = QWidget()
    layout = QHBoxLayout(root)
    layout.setContentsMargins(16, 16, 16, 16)
    layout.setSpacing(12)
    layout.addWidget(window.splitter, 1)
    window.setCentralWidget(root)
    window.setStatusBar(_status_bar(window))


def _build_menus(window: MainWindow) -> None:
    """Build the menu bar."""
    icon = window.style().standardIcon
    pixmap = QStyle.StandardPixmap
    window.open_action = _action(window, tr("Ordner öffnen"), icon(pixmap.SP_DirOpenIcon), window.choose_folder)
    window.log_action = QAction(icon(pixmap.SP_FileDialogDetailedView), tr("Log-Panel"), window)
    window.log_action.setCheckable(True)

    window.menuBar().addMenu(tr("Datei")).addAction(window.open_action)
    tools_menu = window.menuBar().addMenu("Tools")
    tools_menu.addActions(
        [
            _action(
                window,
                tr("XnConvert öffnen"),
                icon(pixmap.SP_FileDialogDetailedView),
                lambda: window.launch_configured_tool(window.settings_model.tools.xnconvert_gui, "XnConvert", False),
            ),
            _action(
                window,
                tr("XnView MP öffnen"),
                icon(pixmap.SP_FileDialogContentsView),
                lambda: window.launch_configured_tool(window.settings_model.tools.xnviewmp, "XnView MP", True),
            ),
            _action(
                window,
                tr("Shutter Encoder öffnen"),
                icon(pixmap.SP_MediaPlay),
                lambda: window.launch_configured_tool(
                    window.settings_model.tools.shutter_encoder, "Shutter Encoder", False
                ),
            ),
        ]
    )
    tools_menu.addSeparator()
    tools_menu.addAction(window.log_action)
    tools_menu.addAction(_action(window, tr("Logfile öffnen"), icon(pixmap.SP_FileDialogInfoView), window.open_logfile))
    settings_menu = window.menuBar().addMenu("Settings")
    settings_menu.addAction(
        _action(window, tr("Settings öffnen ..."), asset_icon("gear.svg"), window.open_settings_dialog)
    )
    settings_menu.addSeparator()
    settings_menu.addAction(
        _action(
            window,
            tr("Aktuelle Einstellungen speichern"),
            icon(pixmap.SP_DialogSaveButton),
            window.save_current_settings,
        )
    )


def _action(window: MainWindow, text: str, icon: QIcon, triggered: Callable[[], None]) -> QAction:
    """Return a menu entry."""
    action = QAction(icon, text, window)
    action.triggered.connect(triggered)
    return action


def _work_panel(window: MainWindow) -> QWidget:
    """Build the left side: header, progress and media table."""
    panel = QWidget()
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(12)
    layout.addWidget(build_header(window))
    layout.addWidget(_progress_panel(window))
    layout.addWidget(_table_panel(window), 1)
    return panel


def _progress_panel(window: MainWindow) -> QWidget:
    """Build the progress bar with the status text."""
    window.progress = QProgressBar()
    window.progress.setRange(0, 100)
    window.status_label = QLabel(tr("Bereit. Settings rechts kannst du schon vorbereiten."))
    window.status_label.setObjectName("statusLabel")
    panel = QFrame()
    panel.setObjectName("progressPanel")
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(12, 8, 12, 10)
    layout.setSpacing(6)
    layout.addWidget(window.progress)
    layout.addWidget(window.status_label)
    return panel


def _table_panel(window: MainWindow) -> QWidget:
    """Build the media table and connect what the user does with it."""
    window.table = MediaTable(window.settings_model)
    window.table.removalRequested.connect(window.remove_selected_rows_from_table)
    window.table.rowsSelected.connect(window.update_selection)
    window.table.doubleClicked.connect(window._on_table_double_clicked)
    window.table.customContextMenuRequested.connect(window._show_table_context_menu)
    panel = QFrame()
    panel.setObjectName("tablePanel")
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(0, 0, 0, 0)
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
    window.details.setReadOnly(True)
    content = QWidget()
    layout = QVBoxLayout(content)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    layout.addWidget(window.workflow)
    layout.addWidget(preview, 3)
    layout.addWidget(window.details, 2)

    window.side_scroll = QScrollArea()
    window.side_scroll.setObjectName("sideScroll")
    window.side_scroll.setWidgetResizable(True)
    window.side_scroll.setFrameShape(QFrame.Shape.NoFrame)
    window.side_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    window.side_scroll.setWidget(content)
    return window.side_scroll


def _status_bar(window: MainWindow) -> QStatusBar:
    """Build the bottom bar with media counts and sizes."""
    window.stats_label = QLabel(tr("Bereit"))
    window.stats_label.setObjectName("statusLabel")
    bar = QStatusBar(window)
    bar.addWidget(window.stats_label, 1)
    return bar
