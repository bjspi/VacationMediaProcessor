"""Main PyQt6 application window."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QCloseEvent, QIcon, QShowEvent
from PyQt6.QtWidgets import (
    QFileDialog,
    QMainWindow,
    QMessageBox,
)

from ...core.i18n import tr
from ...core.logging_config import (
    configure_logging,
    get_logger,
    log_path,
    setup_gui_logging,
)
from ...core.models import (
    AnalysisResult,
    AppSettings,
    MediaPlan,
)
from ...core.processes import resolve_executable
from ...core.settings import load_settings
from ...reports import missing_exif_rows
from ..common.dialog_geometry import restore_geometry
from ..common.dialogs import show_missing_exif_dialog
from ..common.theme import app_icon_path, stylesheet
from ..common.tool_launcher import launch_helper_tool, open_in_default_app
from ..gps.dialog import GpsRepairDialog
from .apply_flow import ApplyFlowMixin
from .diff_actions import DiffActionsMixin
from .layout import build_ui
from .log_dock import LogDock
from .overlay_flow import OverlayFlowMixin
from .plan_refresh import PlanRefreshMixin
from .scan_flow import FolderRequest, ScanFlowMixin
from .settings_flow import SettingsFlowMixin
from .status_stats import StatusStatsMixin
from .table_actions import TableActionsMixin
from .update_reminder import UpdateReminderMixin
from .worker_lifecycle import WorkerLifecycleMixin

LOGGER = get_logger(__name__)

_FIRST_WINDOW_SIZE = QSize(1080, 680)
_MIN_WINDOW_SIZE = QSize(640, 480)
_MIN_SIDE_WIDTH = 320
_MIN_WORK_WIDTH = 400
_SIDE_MARGIN = 8
# Both collect many quick changes into one update.
_WORKFLOW_REFRESH_DELAY_MS = 250
_STATS_DELAY_MS = 300


def _missing_pipeline_tools(settings: AppSettings) -> list[tuple[str, str]]:
    """Return required pipeline tools that could not be resolved."""
    checks = [
        ("ExifTool", settings.tools.exiftool),
        ("FFmpeg", settings.tools.ffmpeg),
        ("FFprobe", settings.tools.ffprobe),
        ("NConvert", settings.tools.xnconvert),
    ]
    missing: list[tuple[str, str]] = []
    for display_name, configured in checks:
        if resolve_executable(configured) is None:
            missing.append((display_name, configured))
    return missing


class MainWindow(
    ScanFlowMixin,
    ApplyFlowMixin,
    DiffActionsMixin,
    OverlayFlowMixin,
    TableActionsMixin,
    StatusStatsMixin,
    WorkerLifecycleMixin,
    PlanRefreshMixin,
    SettingsFlowMixin,
    UpdateReminderMixin,
    QMainWindow,
):
    """Main window for the Vacation Media Processor GUI."""

    # The window that takes over after a language switch; somebody has to keep a reference to it.
    replaced = pyqtSignal(object)

    def __init__(self) -> None:
        super().__init__()
        self.settings_model = load_settings()
        self.roots: list[Path] = []
        self._waiting_folders: list[FolderRequest] = []
        self._original_sizes: dict[Path, int] = {}
        self._backup_paths: dict[Path, Path] = {}
        self._row_by_path: dict[Path, int] = {}
        self._readback_diff_paths: tuple[Path, Path] | None = None
        self.results: list[AnalysisResult] = []
        self.plans: list[MediaPlan] = []
        self._analysis_refresh_pending = False
        self._workflow_refresh_timer = QTimer(self)
        self._workflow_refresh_timer.setSingleShot(True)
        self._workflow_refresh_timer.setInterval(_WORKFLOW_REFRESH_DELAY_MS)
        self._workflow_refresh_timer.timeout.connect(self._apply_workflow_refresh)
        # Adds up all files, which would be too much work for each one that is finished.
        self._stats_timer = QTimer(self)
        self._stats_timer.setSingleShot(True)
        self._stats_timer.setInterval(_STATS_DELAY_MS)
        self._stats_timer.timeout.connect(self._update_stats)
        self._gps_repair_dialog: GpsRepairDialog | None = None
        self._is_side_panel_fitted = False
        self.worker_thread: QThread | None = None
        self.worker: object | None = None
        self.log_file = configure_logging()
        LOGGER.info("GUI started. Logfile: %s", self.log_file)
        self.setWindowTitle("Vacation Media Processor")
        self.setWindowIcon(QIcon(str(app_icon_path())))
        self.setMinimumSize(_MIN_WINDOW_SIZE)
        if not restore_geometry(self, self.settings_model.main_window_geometry):
            self.resize(_FIRST_WINDOW_SIZE)
        self.setAcceptDrops(True)
        build_ui(self)
        self._refresh_active_buttons()
        self.setStyleSheet(stylesheet("main.qss"))
        self.log_dock = LogDock(self)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.log_dock)
        self.log_dock.hide()
        self.log_action.toggled.connect(self.log_dock.setVisible)
        self.log_dock.visibilityChanged.connect(self.log_action.setChecked)
        setup_gui_logging(self.log_dock.message.emit)
        self._check_tool_status()

    @property
    def root(self) -> Path | None:
        """Return the primary (first) root, or None when no folder is open."""
        return self.roots[0] if self.roots else None

    def closeEvent(self, event: QCloseEvent) -> None:
        """Persist window geometry before closing."""
        if self._has_running_work():
            answer = QMessageBox.question(
                self,
                tr("Laufender Prozess"),
                tr(
                    "Es läuft gerade noch eine Verarbeitung.\n\n"
                    "Soll der laufende Prozess wirklich abgebrochen und das Programm geschlossen werden?"
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self._abort_running_work()
        self._save_settings()
        super().closeEvent(event)

    def populate_table(self) -> None:
        """Show the current plans and everything that is counted from them."""
        self._row_by_path = {plan.analysis.item.path: row for row, plan in enumerate(self.plans)}
        self.table.show_plans(self.plans, self._original_sizes)
        self._update_stats()
        self._update_badges()

    def _fit_side_panel(self) -> None:
        """Size the sidebar exactly wide enough that no control is clipped.

        Only works after the first show: the stylesheet widens spin boxes and combo boxes.
        """
        content = self.side_scroll.widget()
        content.adjustSize()
        scrollbar = self.side_scroll.verticalScrollBar().sizeHint().width()
        frame = self.side_scroll.frameWidth() * 2
        width = max(_MIN_SIDE_WIDTH, content.sizeHint().width() + scrollbar + frame + _SIDE_MARGIN)
        self.side_scroll.setMinimumWidth(width)
        self.splitter.setSizes([max(_MIN_WORK_WIDTH, self.splitter.width() - width), width])

    def showEvent(self, event: QShowEvent) -> None:
        """Fit the sidebar once the window is shown for the first time."""
        super().showEvent(event)
        if not self._is_side_panel_fitted:
            self._is_side_panel_fitted = True
            QTimer.singleShot(0, self._fit_side_panel)

    def _check_tool_status(self) -> None:
        """Check required external tools and warn if missing."""
        missing = _missing_pipeline_tools(self.settings_model)
        if not missing:
            self.status_label.setText(tr("Bereit. Pipeline-Tools gefunden – Ordner öffnen und loslegen."))
            return

        body_lines = [tr("Diese Pipeline-Tools wurden nicht gefunden:"), ""]
        body_lines.extend(f"- {display_name}: {configured}" for display_name, configured in missing)
        body_lines.extend(
            [
                "",
                tr("Bitte installieren, in PATH legen oder unter Settings > Settings öffnen ... konfigurieren."),
            ]
        )
        message = "\n".join(body_lines)
        missing_names = ", ".join(display_name for display_name, _configured in missing)
        self.status_label.setText(tr("⚠️ Pipeline-Tools fehlen: {missing_names}.").format(missing_names=missing_names))
        LOGGER.warning(
            "Missing pipeline tools at startup: %s",
            "; ".join(f"{display_name}={configured}" for display_name, configured in missing),
        )
        QMessageBox.warning(
            self,
            tr("Pipeline Tools fehlen"),
            message,
        )

    def launch_configured_tool(self, executable: str, display_name: str, pass_root: bool) -> None:
        """Launch a configured GUI tool without blocking the app."""
        arguments = [str(self.root)] if pass_root and self.root is not None else []
        launch_helper_tool(self, executable, display_name, arguments)

    def open_logfile(self) -> None:
        """Open the active logfile in the default editor."""
        open_in_default_app(self, configure_logging() or log_path())

    def export_excel(self) -> None:
        """Export the current plan to an Excel workbook."""
        if not self.plans or self.root is None:
            return
        default_path = self.root / "vmp_preview.xlsx"
        selected, _ = QFileDialog.getSaveFileName(
            self,
            tr("Excel Report speichern"),
            str(default_path),
            "Excel Workbook (*.xlsx)",
        )
        if not selected:
            return
        # Importing openpyxl is slow, so it must not delay the start of the app.
        from ...excel_report import export_excel_report

        try:
            export_excel_report(self.plans, Path(selected), self.settings_model)
        except OSError as exc:
            QMessageBox.critical(self, "Excel Export", str(exc))
            return
        QMessageBox.information(self, "Excel Export", tr("Report gespeichert."))

    def show_missing_exif(self) -> None:
        """Show files without core EXIF datetime values."""
        rows = missing_exif_rows(self.results)
        if not rows:
            QMessageBox.information(self, "Missing EXIF", tr("Keine Dateien ohne core EXIF-Datum gefunden."))
            return
        show_missing_exif_dialog(self, rows)
