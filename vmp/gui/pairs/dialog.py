"""Dialog to clean up photos that an iPhone delivered twice (``IMG_`` and ``IMG_E``).

Nothing is deleted for good: chosen files move to a backup folder. Only crops whose pixels
were found in the original are preselected.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path

from PyQt6.QtCore import QThread
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLayout,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...core.generated_dirs import PAIR_CLEANUP_DIR_NAME
from ...core.i18n import tr
from ...core.models import MediaItem
from ...pair_cleanup import PairCandidate
from ..common.dialog_geometry import add_window_buttons, restore_geometry, window_geometry
from ..common.file_transfer import transfer_file
from .row import PairRow
from .viewer import PairViewer
from .worker import PairWorker


class PairCleanupDialog(QDialog):
    """Lists all pairs and moves what the user does not want to keep."""

    def __init__(
        self,
        parent: QWidget,
        pairs: list[PairCandidate],
        ffmpeg: str | None,
        workers: int,
        geometry: str,
        viewer_geometry: str,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("iPhone-Paare aufräumen (IMG / IMG_E)"))
        add_window_buttons(self)
        self.resize(1100, 780)
        # Read by the main window when the dialog was closed.
        self.moved_paths: list[Path] = []
        self.viewer_geometry = viewer_geometry
        self._ffmpeg = ffmpeg
        self._rows = [PairRow(pair) for pair in pairs]
        self._build_ui()
        restore_geometry(self, geometry)

        self._worker = PairWorker(pairs, ffmpeg, workers)
        self._worker.biggerReady.connect(self._show_bigger)
        self._worker.smallerReady.connect(self._show_smaller)
        self._worker.containmentChecked.connect(self._show_containment)
        self._worker.progressed.connect(self._show_progress)
        self._thread = QThread(self)
        self._worker.moveToThread(self._thread)
        self._worker.finished.connect(self._thread.quit)
        self._thread.started.connect(self._worker.run)
        self._thread.start()

    def result_geometry(self) -> str:
        """Return size, position and maximized state."""
        return window_geometry(self)

    # -- layout -------------------------------------------------------------- #

    def _build_ui(self) -> None:
        """Arrange summary, progress, pairs and buttons."""
        crops = sum(row.pair.is_crop for row in self._rows)
        summary = QLabel(
            tr(
                "{total} Paare gefunden — {crops} Crop (löschbar), "
                "{looks} Portrait/Blur (Review). Crop-Paare werden nach Pixel-Prüfung vorausgewählt."
            ).format(total=len(self._rows), crops=crops, looks=len(self._rows) - crops)
        )
        summary.setWordWrap(True)
        self._progress = QProgressBar()
        self._progress.setRange(0, len(self._rows))
        self._progress.setTextVisible(False)
        layout = QVBoxLayout(self)
        layout.addWidget(summary)
        layout.addWidget(self._progress)
        layout.addWidget(self._row_list(), 1)
        layout.addLayout(self._footer())

    def _row_list(self) -> QWidget:
        """Build the scrollable list of pairs."""
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setSpacing(6)
        for row in self._rows:
            row.comparisonRequested.connect(partial(self._compare, row))
            layout.addWidget(row)
        layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        return scroll

    def _footer(self) -> QLayout:
        """Build the filter, selection and closing buttons."""
        footer = QHBoxLayout()
        for text, clicked in (
            (tr("Nur Portrait / Blur anzeigen"), self._show_only_looks),
            (tr("Alle anzeigen"), self._show_all),
            (tr("Alle Crops auswählen"), self._select_crops),
            (tr("Auswahl aufheben"), self._keep_all),
        ):
            footer.addWidget(_button(text, clicked))
        footer.addStretch(1)
        footer.addWidget(_button(tr("Ausgewählte löschen → Backup"), self._request_move))
        footer.addWidget(_button(tr("Schließen"), self.reject))
        return footer

    # -- results of the worker ----------------------------------------------- #

    def _show_progress(self, checked: int) -> None:
        """Show how many pairs are checked; the bar goes away after the last one."""
        self._progress.setValue(checked)
        self._progress.setVisible(checked < self._progress.maximum())

    def _show_bigger(self, index: int, image: QImage | None) -> None:
        """Show the preview of an original."""
        self._rows[index].show_bigger(image)

    def _show_smaller(self, index: int, image: QImage | None) -> None:
        """Show the preview of an edit."""
        self._rows[index].show_smaller(image)

    def _show_containment(self, index: int, is_contained: bool, score: float) -> None:
        """Show the result of comparing the pixels."""
        self._rows[index].show_containment(is_contained, score)

    # -- buttons ------------------------------------------------------------- #

    def _show_only_looks(self) -> None:
        """Hide the crops."""
        for row in self._rows:
            row.setVisible(not row.pair.is_crop)

    def _show_all(self) -> None:
        """Show every pair."""
        for row in self._rows:
            row.setVisible(True)

    def _select_crops(self) -> None:
        """Choose all crops, also those that could not be confirmed."""
        for row in self._rows:
            row.select_crop()

    def _keep_all(self) -> None:
        """Delete nothing."""
        for row in self._rows:
            row.keep_all()

    def _compare(self, row: PairRow) -> None:
        """Show both images of a pair in full size."""
        viewer = PairViewer(self, row.pair, self._ffmpeg, self.viewer_geometry)
        viewer.keepOnlyRequested.connect(row.keep_only)
        viewer.exec()
        self.viewer_geometry = window_geometry(viewer)
        viewer.deleteLater()

    # -- moving -------------------------------------------------------------- #

    def _request_move(self) -> None:
        """Let the user confirm, move the chosen files and report the outcome."""
        chosen = [(row, item) for row in self._rows for item in row.items_to_delete()]
        if not chosen:
            QMessageBox.information(self, tr("Keine Auswahl"), tr("Es sind keine Dateien zum Löschen ausgewählt."))
            return
        answer = QMessageBox.question(
            self,
            tr("Löschen bestätigen"),
            tr("{count} Datei(en) in den Backup-Ordner\n„{folder}“ verschieben?").format(
                count=len(chosen), folder=PAIR_CLEANUP_DIR_NAME
            ),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        moved = [(row, item) for row, item in chosen if _move_to_backup(item)]
        for row, item in moved:
            row.finish()
            self.moved_paths.append(item.path)
        message = tr("{count} Datei(en) nach „{folder}“ verschoben.").format(
            count=len(moved), folder=PAIR_CLEANUP_DIR_NAME
        )
        failed = len(chosen) - len(moved)
        if failed:
            message += "\n" + tr("{count} Fehler (siehe Log).").format(count=failed)
        QMessageBox.information(self, tr("Fertig"), message)

    # -- closing ------------------------------------------------------------- #

    def done(self, result: int) -> None:
        """Wait for the images that are being decoded; destroying a running thread crashes the app."""
        self._worker.stop()
        self._thread.quit()
        self._thread.wait()
        super().done(result)


def _button(text: str, clicked) -> QPushButton:
    """Return a button."""
    button = QPushButton(text)
    button.clicked.connect(clicked)
    return button


def _move_to_backup(item: MediaItem) -> bool:
    """Move a file to the same subfolder of the backup folder; return whether that worked."""
    folder = item.root / PAIR_CLEANUP_DIR_NAME / item.relative_path.parent
    return transfer_file(item.path, folder, copy=False) is None
