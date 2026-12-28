"""Opening folders and scanning them (main window mixin).

Every way to open folders ends in :meth:`ScanFlowMixin._load_folders`. Folders dropped
during a scan wait until it is finished.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtGui import QDragEnterEvent, QDropEvent
from PyQt6.QtWidgets import QFileDialog, QMessageBox

from ...core.discovery import normalize_root
from ...core.i18n import tr
from ...core.logging_config import get_logger
from ...core.models import (
    AnalysisResult,
    Confidence,
    MediaItem,
    MediaPlan,
    PlanStatus,
    RawMetadata,
    ResolvedTimestamp,
)
from ...reports import vacation_span_warning
from ..workers import ScanWorker

LOGGER = get_logger(__name__)

_MAX_RECENT_FOLDERS = 5


@dataclass(frozen=True, slots=True)
class FolderRequest:
    """Folders to open, instead of or in addition to the current ones."""

    folders: list[Path]
    replaces_current: bool


class ScanFlowMixin:
    """Opens folders and shows their files while they are scanned."""

    # -- ways to open a folder ----------------------------------------------- #

    def choose_folder(self) -> None:
        """Let the user pick a folder."""
        selected = QFileDialog.getExistingDirectory(self, tr("Medienordner öffnen"))
        if selected:
            self.open_folder(Path(selected))

    def open_folder(self, path: Path) -> None:
        """Open a folder; if there is one already, the user decides whether to replace it."""
        if self._block_if_busy():
            return
        try:
            folder = normalize_root(path)
        except OSError as exc:
            QMessageBox.critical(self, tr("Ordner öffnen"), str(exc))
            return
        question = tr(
            "Es ist bereits ein Ordner geöffnet.\n\n"
            "Neu: {folder}\n\n"
            "Ja = Nur diesen neuen Ordner verwenden (ersetzen)\n"
            "Nein = Dateien zusätzlich hinzufügen (additiv)"
        ).format(folder=folder)
        replaces_current = self._ask_to_replace(question) if self.roots else True
        if self._may_open(replaces_current):
            self._load_folders(FolderRequest([folder], replaces_current))

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        """Accept files and folders; :meth:`dropEvent` sorts out what is no folder."""
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        """Open all dropped folders."""
        self._open_dropped_folders([Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()])

    def _open_dropped_folders(self, paths: list[Path]) -> None:
        """Open folders at once, or after the scan that is running."""
        folders = _usable_folders(paths)
        if not folders:
            QMessageBox.warning(self, "Drop folder", tr("Bitte einen Ordner droppen."))
            return
        if not self._is_scanning() and self._block_if_busy():
            return
        replaces_current = self._should_drop_replace(folders)
        if not self._may_open(replaces_current):
            return
        request = FolderRequest(folders, replaces_current)
        # Asked again, because the scan may have ended while a question was open.
        if self._has_running_work():
            self._queue_folders(request)
        else:
            self._load_folders(request)

    def _should_drop_replace(self, folders: list[Path]) -> bool | None:
        """Return whether dropped folders replace the current ones; None if the user cancelled."""
        if not self.roots:
            return True
        behavior = self.settings_model.folder_drop_behavior
        if behavior != "ask":
            return behavior == "replace"
        return self._ask_to_replace(
            tr(
                "Es ist bereits eine Dateiliste geöffnet.\n\n"
                "Neu gedroppte Ordner ({count}):\n{folders}\n\n"
                "Ja = Vorhandene Liste ersetzen\n"
                "Nein = Dateien zusätzlich hinzufügen"
            ).format(count=len(folders), folders="\n".join(f"• {folder}" for folder in folders))
        )

    def _ask_to_replace(self, question: str) -> bool | None:
        """Ask whether to replace the current folders; None if the user cancelled."""
        buttons = QMessageBox.StandardButton
        answer = QMessageBox.question(
            self, tr("Ordner hinzufügen"), question, buttons.Yes | buttons.No | buttons.Cancel
        )
        return None if answer == buttons.Cancel else answer == buttons.Yes

    def _may_open(self, replaces_current: bool | None) -> bool:
        """Return whether the user neither cancelled nor wants to keep corrections that would get lost."""
        if replaces_current is None:
            return False
        return not replaces_current or self._may_discard_corrections()

    # -- waiting for a running scan ------------------------------------------ #

    def _is_scanning(self) -> bool:
        """Return whether the running work is a scan."""
        return isinstance(self.worker, ScanWorker) and self._has_running_work()

    def _queue_folders(self, request: FolderRequest) -> None:
        """Open folders after the running scan."""
        if request.replaces_current:
            self._waiting_folders.clear()
        self._waiting_folders.append(request)
        self.status_label.setText(
            tr("{count} Ordner zum laufenden Scan vorgemerkt.").format(count=len(request.folders))
        )

    def _load_waiting_folders(self) -> None:
        """Open the next waiting folders; called when the thread of the last scan has ended."""
        if self._waiting_folders:
            self._load_folders(self._waiting_folders.pop(0))

    # -- scanning ------------------------------------------------------------ #

    def scan(self) -> None:
        """Scan all open folders again."""
        if self._block_if_busy():
            return
        if not self.roots:
            QMessageBox.warning(self, tr("Kein Ordner"), tr("Bitte zuerst einen Ordner öffnen."))
            return
        if not self._may_discard_corrections():
            return
        self._clear_files()
        self._start_scan(self.roots)

    def _load_folders(self, request: FolderRequest) -> None:
        """Open folders and scan them; the files of folders that stay open are not read again."""
        if request.replaces_current:
            self.roots = []
            self._clear_files()
        new_folders = [folder for folder in request.folders if folder not in self.roots]
        if not new_folders:
            self._set_busy(False)
            QMessageBox.information(self, tr("Ordner"), tr("Dieser Ordner ist bereits geöffnet."))
            return
        self.roots.extend(new_folders)
        self._show_folders()
        self._remember_folders(new_folders)
        self._start_scan(new_folders)

    def _show_folders(self) -> None:
        """Show the names of the open folders and the table instead of the start page."""
        self.folder_label.setText(" + ".join(folder.name or str(folder) for folder in self.roots))
        self.folder_label.setToolTip("\n".join(map(str, self.roots)))
        self.pages.setCurrentIndex(self.pages.count() - 1)

    def _remember_folders(self, folders: list[Path]) -> None:
        """Offer these folders first on the start page next time."""
        newest = [str(folder) for folder in folders]
        older = [folder for folder in self.settings_model.recent_folders if folder not in newest]
        self.settings_model.recent_folders = [*newest, *older][:_MAX_RECENT_FOLDERS]

    def _clear_files(self) -> None:
        """Empty the table and everything that belongs to the selected file."""
        self.results = []
        self.plans = []
        self.populate_table()
        self.details.clear()
        self._preview_controller.clear()
        self.table.previews.forget_all()

    def _start_scan(self, folders: list[Path]) -> None:
        """Search the folders for files and read their metadata in the background."""
        LOGGER.info("Scanning %s", folders)
        self._sync_settings_from_ui()
        self._are_places_unavailable = False
        self._set_busy(True)
        self.status_label.setText(tr("Ordner geöffnet. Dateiliste wird aufgebaut..."))
        known_paths = {plan.analysis.item.path for plan in self.plans}
        worker = ScanWorker(folders, known_paths, self.settings_model)
        worker.filesFound.connect(self.on_files_found)
        worker.itemScanned.connect(self.on_item_scanned)
        self._start_worker(worker, self.on_scan_finished)

    def on_files_found(self, items: list[MediaItem]) -> None:
        """Show a waiting row for every file before the slow reading starts."""
        LOGGER.info("Found %s files", len(items))
        self.plans.extend(_waiting_plan(item) for item in items)
        self.populate_table()
        self.status_label.setText(tr("{count} verarbeitbare Datei(en). Scan startet...").format(count=len(self.plans)))

    def on_item_scanned(self, plan: MediaPlan) -> None:
        """Fill the waiting row of a file that was just read; files arrive in the order of the rows."""
        row = len(self.results)
        self.results.append(plan.analysis)
        self.plans[row] = plan
        self.table.update_row(row, plan)
        if not self._stats_timer.isActive():
            self._stats_timer.start()

    def on_scan_finished(self, plans: list[MediaPlan]) -> None:
        """Show the final plan."""
        LOGGER.info("Scan finished, %s of %s files are new", len(plans), len(self.plans))
        # Names for files that are already done can only be planned after all others.
        self.plans[len(self.plans) - len(plans) :] = plans
        self.populate_table()
        if self._waiting_folders:
            # The buttons stay disabled for the short time until the next scan starts.
            self.status_label.setText(
                tr("Ordnerscan abgeschlossen. Noch {count} Ordner in der Warteschlange.").format(
                    count=sum(len(request.folders) for request in self._waiting_folders)
                )
            )
            return
        self._set_busy(False)
        self._show_plan_ready()

    def _show_plan_ready(self) -> None:
        """Say in the status line that the plan is ready, and whether the capture dates look too far apart."""
        ready = tr("Plan bereit: {count} Dateien.").format(count=len(self.results))
        warning = vacation_span_warning(self.results, self.settings_model.metadata.vacation_span_weeks)
        self.status_label.setText(ready if warning is None else f"{ready} {warning}")


def _usable_folders(paths: list[Path]) -> list[Path]:
    """Return the folders among dropped paths, each one once."""
    folders: list[Path] = []
    for path in paths:
        try:
            folder = normalize_root(path)
        except OSError as exc:
            LOGGER.warning("Dropped path is no usable folder: %s (%s)", path, exc)
            continue
        if folder not in folders:
            folders.append(folder)
    return folders


def _waiting_plan(item: MediaItem) -> MediaPlan:
    """Return what the table shows for a file that was not read yet."""
    analysis = AnalysisResult(
        item=item,
        metadata=RawMetadata(source_file=str(item.path), tags={}),
        resolved=ResolvedTimestamp(None, None, None, Confidence.LOW, tr("Scan ausstehend")),
        status=PlanStatus.SKIP,
        warnings=[tr("Scan ausstehend.")],
    )
    return MediaPlan(analysis=analysis)
