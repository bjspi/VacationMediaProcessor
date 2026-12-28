"""Worker-thread lifecycle, busy state, and progress handling for the main window (mixin)."""

from __future__ import annotations

from PyQt6.QtCore import Qt, QThread
from PyQt6.QtWidgets import QMessageBox

from ...core.i18n import tr
from ...core.logging_config import get_logger
from ...core.models import PipelineProgress
from ...core.processes import active_process_count, kill_active_processes
from ..workers import ScanWorker

LOGGER = get_logger(__name__)


class WorkerLifecycleMixin:
    """Single-slot worker thread management: start, guard, abort, progress, busy UI."""

    def _start_worker(self, worker, finished_slot) -> None:
        """Run a worker on a fresh QThread with the standard signal wiring.

        Only its work runs there. The worker itself belongs to the thread of the window, which
        also deletes it: deleted in its own thread, it could hold a lock of Qt while waiting for
        Python, and the window the other way round. Then the window would freeze for good.
        """
        thread = QThread(self)
        thread.started.connect(worker.run, Qt.ConnectionType.DirectConnection)
        worker.progress.connect(self.on_progress)
        # Request event-loop shutdown before scheduling potentially modal GUI
        # result handlers. This prevents nested dialogs from re-entering the
        # completion chain while the worker thread is still live.
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(finished_slot)
        worker.failed.connect(self.on_worker_failed)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._clear_worker_refs)
        self.worker_thread = thread
        self.worker = worker
        thread.start()

    def _clear_worker_refs(self) -> None:
        """Release finished worker references and continue with what had to wait."""
        LOGGER.info("Worker thread finished, clearing refs")
        self.worker_thread = None
        self.worker = None
        self._load_waiting_folders()
        self._look_up_missing_places()

    def _has_running_work(self) -> bool:
        """Return whether a worker thread or child process is still active."""
        return bool(self.worker_thread and self.worker_thread.isRunning()) or active_process_count() > 0

    def _block_if_busy(self) -> bool:
        """Warn and return True when a scan/apply/maintenance run is still active.

        A single worker slot cannot represent two concurrent runs, so every entry
        point that would start a new worker (scan, apply, JPEG fix, opening a
        folder) must refuse while one is live. Without this, a second run would
        overwrite ``self.worker_thread`` and orphan the first thread and its child
        ffmpeg/nconvert processes.
        """
        if self._has_running_work():
            QMessageBox.information(
                self,
                tr("Verarbeitung läuft"),
                tr(
                    "Es läuft gerade noch eine Verarbeitung.\n\n"
                    "Bitte warte, bis der aktuelle Vorgang abgeschlossen ist, "
                    "bevor du einen neuen Ordner öffnest oder einen weiteren Lauf startest."
                ),
            )
            return True
        return False

    def _may_abort_work(self) -> bool:
        """Ask before closing the window interrupts a run."""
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
        return answer == QMessageBox.StandardButton.Yes

    def _abort_running_work(self) -> None:
        """Cancel cooperatively, kill child tools, and wait for safe unwind."""
        if self.worker_thread is None or self.worker is None:
            kill_active_processes()
            return
        # The window is closing: the interrupted work must not open any dialog or start anything afterwards.
        self._waiting_folders.clear()
        self._stop_asking_for_places()
        self.worker.blockSignals(True)
        self.worker.cancel()
        killed = kill_active_processes()
        LOGGER.warning("Abort requested: killed %s external process(es)", killed)
        self.worker_thread.quit()
        while self.worker_thread.isRunning() and not self.worker_thread.wait(1000):
            # QThread.terminate() can cut through a backup, rename, or metadata
            # write. Keep the close path blocked until the worker reaches one of
            # the cooperative cancellation boundaries instead.
            LOGGER.warning("Waiting for worker thread to stop safely after cancellation")

    def on_progress(self, event: PipelineProgress) -> None:
        """Update progress controls."""
        total = max(event.total, 1)
        self.progress.setValue(int(event.current / total * 100))
        self.status_label.setText(event.message)
        LOGGER.info(
            "Progress phase=%s current=%s total=%s message=%s",
            event.phase.value,
            event.current,
            event.total,
            event.message,
        )

    def on_worker_failed(self, message: str) -> None:
        """Show worker failure."""
        if isinstance(self.worker, ScanWorker):
            # Drop unfinished placeholders before a later additive scan.
            del self.plans[len(self.results) :]
            self.populate_table()
        self._set_busy(False)
        self._waiting_folders.clear()
        LOGGER.error("Worker failed: %s", message)
        QMessageBox.critical(self, tr("Fehler"), message)
        self.status_label.setText(tr("Fehler."))

    def _set_busy(self, busy: bool) -> None:
        """Enable or disable controls during long-running work."""
        self.progress.setValue(0)
        self.progress.setVisible(busy)
        self.status_label.setProperty("busy", busy)
        self.status_label.style().polish(self.status_label)  # Style sheets do not notice changed properties.
        self.workflow.setEnabled(not busy)
        self.open_action.setEnabled(not busy)
        self.scan_button.setEnabled(not busy)
        self._refresh_active_buttons(busy=busy)
