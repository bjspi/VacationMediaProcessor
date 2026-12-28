"""Trip Lasso: pick a trip by map, date or day histogram and move it to its own folder."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ...core.i18n import tr
from ...core.logging_config import get_logger
from ...core.models import MapSettings
from ..common.dialog_geometry import add_window_buttons, restore_geometry, window_geometry
from ..common.map_dialog import MapDialog
from .destination_bar import DestinationBar
from .folder_name import FolderNameSuggester
from .map_panel import LassoMapPanel
from .mode_controls import LassoMode, ModeControls
from .selection_view import THUMB_DEFAULT_SIZE, SelectionView
from .transfer_worker import TransferWorker
from .trip_selection import (
    Polygon,
    TripRecord,
    TripSelection,
    default_folder_name,
    select_by_date_range,
    select_by_days,
    select_by_polygon,
)

LOGGER = get_logger(__name__)

_SPLITTER_SIZES = [440, 300]
_MAX_LISTED_ERRORS = 8


class LassoDialog(MapDialog):
    """Connects the ways to select a trip with its preview and the transfer."""

    mediaMoved = pyqtSignal(list)  # original paths that no longer exist

    def __init__(
        self,
        parent: QWidget | None,
        records: list[TripRecord],
        default_root: Path | None,
        ffmpeg: str | None,
        *,
        geometry: str = "",
        load_target_after_move: bool = False,
        thumbnail_cache_mode: str = "ram",
        thumbnail_workers: int = 8,
        thumbnail_display_size: int = THUMB_DEFAULT_SIZE,
        map_settings: MapSettings | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Reise-Lasso – Medien auswählen und verschieben"))
        add_window_buttons(self)
        self.resize(1180, 760)
        self.setModal(True)

        # Folder the main window should open next; set when the dialog was accepted.
        self.folder_to_load: Path | None = None
        self._records = records
        self._polygon: Polygon = []
        self._days: set[date] = set()
        self._transfer_thread: QThread | None = None
        self._transfer_worker: TransferWorker | None = None

        self._map = LassoMapPanel(records, map_settings or MapSettings())
        self._map.polygonDrawn.connect(self._polygon_drawn)
        self._controls = ModeControls([record.local_dt.date() for record in records if record.local_dt is not None])
        self._controls.dateRangeApplied.connect(self._select)
        self._view = SelectionView(ffmpeg, thumbnail_cache_mode, thumbnail_workers, thumbnail_display_size)
        self._view.histogram.set_records(records)
        self._view.histogram.selectionChanged.connect(self._days_changed)
        self._destination = DestinationBar(default_root, load_target_after_move)
        self._destination.transferRequested.connect(self._request_transfer)
        self._destination.cancelRequested.connect(self.reject)
        self._names = FolderNameSuggester(self)
        self._names.suggested.connect(self._destination.suggest_name)
        self._build_ui()
        self._controls.show_days(self._days)
        self._show_selection(TripSelection())
        restore_geometry(self, geometry)

    # -- what the main window remembers -------------------------------------- #

    def result_geometry(self) -> str:
        """Return size, position and maximized state."""
        return window_geometry(self)

    def thumbnail_display_size(self) -> int:
        """Return the thumbnail size chosen with the slider."""
        return self._view.thumbnail_size()

    def load_target_after_move(self) -> bool:
        """Return whether the destination should be opened after moving."""
        return self._destination.load_target_check.isChecked()

    # -- layout -------------------------------------------------------------- #

    def _build_ui(self) -> None:
        """Arrange mode buttons, map, thumbnails and destination."""
        self._splitter = QSplitter(Qt.Orientation.Vertical)
        self._splitter.addWidget(self._map_section())
        self._splitter.addWidget(self._view)
        self._splitter.setStretchFactor(0, 3)
        self._splitter.setStretchFactor(1, 2)
        self._splitter.setSizes(_SPLITTER_SIZES)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)
        layout.addLayout(self._mode_row())
        layout.addWidget(self._splitter, 1)
        layout.addWidget(self._destination)

    def _mode_row(self) -> QLayout:
        """Build the mode buttons and the summary of the selection."""
        self._mode_group = QButtonGroup(self)
        row = QHBoxLayout()
        for mode, title in (
            (LassoMode.MAP, tr("Karte (Polygon)")),
            (LassoMode.DATE, tr("Datum")),
            (LassoMode.HISTOGRAM, tr("Histogramm")),
        ):
            button = QRadioButton(title)
            self._mode_group.addButton(button, mode)
            row.addWidget(button)
        self._mode_group.button(LassoMode.MAP).setChecked(True)
        self._mode_group.idClicked.connect(self._mode_changed)
        self._summary_label = QLabel()
        self._summary_label.setObjectName("hint")
        row.addStretch(1)
        row.addWidget(self._summary_label)
        return row

    def _map_section(self) -> QWidget:
        """Build the framed map with its controls, which can be collapsed."""
        self._map_toggle = QPushButton(tr("▾  Karte"))
        self._map_toggle.setObjectName("sectionToggle")
        self._map_toggle.setCheckable(True)
        self._map_toggle.setChecked(True)
        self._map_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self._map_toggle.setToolTip(tr("Karte ein-/ausklappen, um mehr Thumbnails zu sehen"))
        self._map_toggle.toggled.connect(self._toggle_map)
        self._map_row = QWidget()
        row = QHBoxLayout(self._map_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        row.addWidget(self._map, 1)
        row.addWidget(self._controls)

        section = QFrame()
        section.setObjectName("sideSection")
        layout = QVBoxLayout(section)
        layout.setContentsMargins(8, 6, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(self._map_toggle)
        layout.addWidget(self._map_row, 1)
        return section

    def _toggle_map(self, expanded: bool) -> None:
        """Give the height of a collapsed map to the thumbnails."""
        self._map_row.setVisible(expanded)
        self._map_toggle.setText(tr("▾  Karte") if expanded else tr("▸  Karte  (eingeklappt)"))
        collapsed_sizes = [self._map_toggle.sizeHint().height(), self._splitter.height()]
        self._splitter.setSizes(_SPLITTER_SIZES if expanded else collapsed_sizes)

    # -- selecting ----------------------------------------------------------- #

    def _mode_changed(self, mode: int) -> None:
        """Show the controls of another mode and select with them."""
        self._controls.setCurrentIndex(mode)
        self._view.histogram.setVisible(mode == LassoMode.HISTOGRAM)
        self._select()

    def _polygon_drawn(self, polygon: Polygon) -> None:
        """Select the files inside a freshly drawn polygon."""
        self._polygon = polygon
        if self._mode_group.checkedId() == LassoMode.MAP:
            self._select()

    def _days_changed(self, days: set[date]) -> None:
        """Select the days marked in the histogram."""
        self._days = days
        self._select()

    def _select(self) -> None:
        """Select with the controls of the current mode and show the result."""
        mode = self._mode_group.checkedId()
        if mode == LassoMode.MAP:
            selection = select_by_polygon(self._records, self._polygon) if self._polygon else TripSelection()
            self._map.reset_colors()
        else:
            selection = self._select_by_time(mode)
            self._map.highlight(selection.included)
        self._controls.show_days(self._days)
        self._show_selection(selection)

    def _select_by_time(self, mode: int) -> TripSelection:
        """Select the date range or the marked days."""
        if mode == LassoMode.HISTOGRAM:
            return select_by_days(self._records, self._days)
        return select_by_date_range(self._records, *self._controls.date_range())

    def _show_selection(self, selection: TripSelection) -> None:
        """Show the selected files with their summary and a matching folder name."""
        self._view.show_selection(selection)
        summary = _summary(selection)
        period = _period(selection)
        self._summary_label.setText(summary)
        self._controls.show_window(tr("Zeitraum: {window}").format(window=period) if period else "")
        LOGGER.info("Lasso selection: %s; period=%s", summary, period)
        if selection.included:
            self._destination.suggest_name(default_folder_name(selection.window))
        self._names.look_up(selection)

    # -- moving and copying -------------------------------------------------- #

    def _request_transfer(self) -> None:
        """Check the input and let the user confirm the transfer."""
        sources = self._view.checked_paths()
        target = self._destination.target_folder()
        if not sources:
            QMessageBox.warning(self, tr("Reise-Lasso"), tr("Es sind keine Medien ausgewählt."))
            return
        if target is None:
            QMessageBox.warning(self, tr("Reise-Lasso"), tr("Bitte Zielverzeichnis und Ordnername angeben."))
            return
        copy = self._destination.copy_check.isChecked()
        question = tr("{count} Medien nach\n{target}\n{verb}?").format(
            count=len(sources), target=target, verb=tr("kopieren") if copy else tr("verschieben")
        )
        corrected = {record.path for record in self._records if record.has_corrected_time}.intersection(sources)
        if corrected:
            question += "\n\n" + tr(
                "{count} davon haben eine korrigierte Aufnahmezeit, die noch nicht in der Datei steht. "
                "Im Zielordner fehlt sie."
            ).format(count=len(corrected))
        answer = QMessageBox.question(self, tr("Reise-Lasso"), question)
        if answer == QMessageBox.StandardButton.Yes:
            self._start_transfer(TransferWorker(sources, target, copy))

    def _start_transfer(self, worker: TransferWorker) -> None:
        """Run the transfer on its own thread; large trips take minutes."""
        self._destination.set_busy(True)
        self._transfer_worker = worker
        self._transfer_thread = QThread(self)
        worker.moveToThread(self._transfer_thread)
        worker.progressed.connect(self._show_progress)
        worker.finished.connect(self._transfer_thread.quit)
        self._transfer_thread.started.connect(worker.run)
        # The results are shown after the thread has ended, so the dialog may close at once.
        self._transfer_thread.finished.connect(self._finish_transfer)
        self._transfer_thread.finished.connect(self._transfer_thread.deleteLater)
        self._transfer_thread.start()

    def _show_progress(self, done: int, total: int) -> None:
        """Show how many files were transferred."""
        self._summary_label.setText(tr("Übertrage {done} / {total} …").format(done=done, total=total))

    def _finish_transfer(self) -> None:
        """Report the outcome of a transfer and prepare the next one."""
        worker, self._transfer_worker, self._transfer_thread = self._transfer_worker, None, None
        self._destination.set_busy(False)
        if worker.errors:
            self._report_errors(worker)
        if not worker.transferred:
            self._summary_label.setText(tr("{count} Übertragung(en) fehlgeschlagen.").format(count=len(worker.errors)))
        elif worker.copy:
            message = tr("{count} Medien kopiert.").format(count=len(worker.transferred))
            self._summary_label.setText(message)
            QMessageBox.information(self, tr("Reise-Lasso"), message)
        else:
            self._forget_moved(worker.transferred)
            if self.load_target_after_move():
                self.folder_to_load = worker.target
                self.accept()

    def _report_errors(self, worker: TransferWorker) -> None:
        """List the files that stayed where they were."""
        lines = [f"• {source.name}: {message}" for source, message in worker.errors[:_MAX_LISTED_ERRORS]]
        unlisted = len(worker.errors) - len(lines)
        if unlisted:
            lines.append(tr("… und {count} weitere").format(count=unlisted))
        QMessageBox.warning(
            self,
            tr("Reise-Lasso"),
            tr("{moved} übertragen, {failed} fehlgeschlagen:\n{details}").format(
                moved=len(worker.transferred), failed=len(worker.errors), details="\n".join(lines)
            ),
        )

    def _forget_moved(self, moved: list[Path]) -> None:
        """Remove moved files everywhere and start over with an empty selection."""
        gone = set(moved)
        self._records = [record for record in self._records if record.path not in gone]
        self._polygon = []
        self._days = set()
        self._map.remove(moved)
        self._view.histogram.set_records(self._records)
        self._destination.reset_name()
        self._controls.show_days(self._days)
        self._show_selection(TripSelection())
        self._summary_label.setText(tr("Auswahl verschoben. Bereit für den nächsten Umkreis."))
        self.mediaMoved.emit(moved)

    # -- closing ------------------------------------------------------------- #

    def reject(self) -> None:
        """Refuse to close during a transfer; the close button of the window ends up here as well."""
        if self._transfer_thread is not None:
            QMessageBox.information(
                self, tr("Reise-Lasso"), tr("Bitte warten, bis die laufende Übertragung abgeschlossen ist.")
            )
            return
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        """Stop decoding previews, also when the dialog was never executed."""
        super().closeEvent(event)
        if event.isAccepted():
            self._view.stop()

    def done(self, result: int) -> None:
        """Stop decoding previews together with the dialog."""
        self._view.stop()
        super().done(result)


def _summary(selection: TripSelection) -> str:
    """Describe how many files were selected and why."""
    if not selection.included:
        return tr("Noch keine Auswahl.")
    with_gps = sum(record.position is not None for record in selection.included)
    without_gps = len(selection.included) - with_gps
    parts = [tr("{count} Medien").format(count=len(selection.included))]
    if with_gps:
        parts.append(tr("📍 {count} mit GPS").format(count=with_gps))
    if without_gps:
        parts.append(tr("🕘 {count} über Zeitraum").format(count=without_gps))
    if selection.unplaceable:
        parts.append(tr("{count} ungeklärt (ohne Zeit/GPS)").format(count=len(selection.unplaceable)))
    return " · ".join(parts)


def _period(selection: TripSelection) -> str:
    """Return the first and last day of a selection."""
    if selection.window is None:
        return ""
    first, last = selection.window
    return f"{first.date().isoformat()} – {last.date().isoformat()}"
