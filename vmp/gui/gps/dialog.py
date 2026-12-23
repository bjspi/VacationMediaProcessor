"""Review dialog for media without a GPS position."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QBuffer, QIODevice, Qt, pyqtSignal
from PyQt6.QtGui import QCloseEvent, QImage
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QMessageBox,
    QPushButton,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ...core.i18n import tr
from ...core.models import GpsRepairSettings, MapSettings
from ...gps.records import GpsRepairRecord, GpsRepairReport, GpsSuggestionStatus
from ..common.dialog_geometry import relative_geometry, restore_relative_geometry
from ..common.thumbnails import ThumbnailService, ThumbRelay
from ..common.tool_launcher import open_in_default_app
from .limits_panel import GpsLimitsPanel
from .map_panel import GpsMapPanel
from .map_scene import build_scene, context_records
from .media_list import MissingGpsList
from .review import GpsReview

_THUMBNAIL_SIZE = 112
_THUMBNAIL_TOKEN = 1


class GpsRepairDialog(QDialog):
    """Review suggestions, place manual pins, and request a standalone write batch."""

    applyRequested = pyqtSignal(object, bool)  # list[GpsAssignment], create backups

    def __init__(
        self,
        parent: QWidget | None,
        records: list[GpsRepairRecord],
        settings: GpsRepairSettings,
        *,
        geometry: str = "",
        ffmpeg: str = "ffmpeg",
        thumbnail_workers: int = 4,
        thumbnail_cache_mode: str = "ram",
        map_settings: MapSettings | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Fehlende GPS-Positionen ergänzen"))
        self.setMinimumSize(900, 600)
        self.resize(1180, 760)
        self.review = GpsReview(records, settings)
        self._settings = settings
        self._scene_paths: set[Path] = set()
        self._is_busy = False

        self._relay = ThumbRelay()
        self._relay.ready.connect(self._thumbnail_ready)
        self._thumbs = ThumbnailService(
            ffmpeg, self._relay, size=_THUMBNAIL_SIZE, workers=thumbnail_workers, cache_mode=thumbnail_cache_mode
        )
        self.media_list = MissingGpsList()
        self.media_list.activeChanged.connect(self._show_active)
        self.media_list.checkToggled.connect(self._choose)
        self.map_panel = GpsMapPanel(map_settings or MapSettings())
        self.map_panel.positionConfirmed.connect(self.apply_pin_to_selection)
        self.limits_panel = GpsLimitsPanel(settings)
        self.limits_panel.changed.connect(self._limits_changed)
        self._build_ui()
        self._show_review()
        if geometry:
            restore_relative_geometry(self, geometry)

    def result_geometry(self) -> str:
        """Return size/state plus a position relative to the parent's top-left corner."""
        return relative_geometry(self)

    # -- layout -------------------------------------------------------------- #

    def _build_ui(self) -> None:
        """Arrange toolbar, list, map, limits and buttons."""
        title = QLabel(tr("GPS-Lücken prüfen und ergänzen"))
        title.setObjectName("sectionTitle")
        hint = QLabel(
            tr(
                "Automatische Positionen sind Vorschläge. Wähle sichere Fälle gesammelt aus "
                "oder setze den Pin für eine oder mehrere Dateien manuell."
            )
        )
        hint.setWordWrap(True)
        hint.setObjectName("sectionHint")
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._list_panel())
        splitter.addWidget(self.map_panel)
        splitter.setSizes([470, 710])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addLayout(self._toolbar())
        layout.addWidget(splitter, 1)
        layout.addWidget(_expander(tr("Automatik-Grenzen"), self.limits_panel))
        layout.addWidget(self.limits_panel)
        layout.addLayout(self._footer())

    def _toolbar(self) -> QLayout:
        """Build the filter and the buttons that choose many files at once."""
        self._filter_combo = QComboBox()
        self._filter_combo.currentIndexChanged.connect(self._apply_filter)
        self.safe_button = QPushButton(tr("Sichere auswählen"))
        self.safe_button.clicked.connect(self._choose_safe)
        clear_button = QPushButton(tr("Auswahl aufheben"))
        clear_button.clicked.connect(self._choose_none)
        self._selection_label = QLabel()
        toolbar = QHBoxLayout()
        toolbar.addWidget(self._filter_combo)
        toolbar.addWidget(self.safe_button)
        toolbar.addWidget(clear_button)
        toolbar.addStretch(1)
        toolbar.addWidget(self._selection_label)
        return toolbar

    def _list_panel(self) -> QWidget:
        """Build the file list with the details of the active file."""
        self._detail_label = QLabel()
        self._detail_label.setWordWrap(True)
        self._detail_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        panel = QFrame()
        panel.setObjectName("sideSection")
        layout = QVBoxLayout(panel)
        layout.addWidget(self.media_list, 1)
        layout.addWidget(_expander(tr("Details"), self._detail_label))
        layout.addWidget(self._detail_label)
        return panel

    def _footer(self) -> QLayout:
        """Build the status text and the final buttons."""
        self._status_label = QLabel(tr("Bereit."))
        self.apply_button = QPushButton(tr("Ausgewählte GPS-Daten schreiben"))
        self.apply_button.setObjectName("primaryButton")
        self.apply_button.clicked.connect(self._request_apply)
        close_button = QPushButton(tr("Schließen"))
        close_button.clicked.connect(self.reject)
        footer = QHBoxLayout()
        footer.addWidget(self._status_label, 1)
        footer.addWidget(self.apply_button)
        footer.addWidget(close_button)
        return footer

    # -- showing the review -------------------------------------------------- #

    def _show_review(self) -> None:
        """Show all suggestions after they were calculated."""
        self.media_list.show_review(self.review)
        for suggestion in self.review.suggestions.values():
            self._request_thumbnail(suggestion.target)
        self._rebuild_filter()
        self._update_selection_state()
        if not self.review.suggestions:
            self.map_panel.clear()
            self._detail_label.setText(tr("Alle gescannten Dateien enthalten GPS-Positionen."))

    def _show_active(self) -> None:
        """Show details and surroundings of the active file."""
        path = self.media_list.active_path()
        if path is None:
            return
        suggestion = self.review.suggestions[path]
        details = [suggestion.summary, *suggestion.details]
        if path in self.review.errors:
            details.append(tr("Fehler: {error}").format(error=self.review.errors[path]))
        self._detail_label.setText("\n".join(details))

        context = context_records(self.review.records, suggestion)
        shown = [*context, suggestion.target]
        self._scene_paths = {record.path for record in shown}
        images = {record.path: self._request_thumbnail(record) for record in shown}
        thumbnails = {path: _data_url(image) for path, image in images.items() if image is not None}
        position = self.review.position_of(path)
        self.map_panel.show_scene(build_scene(context, suggestion, position, path in self.review.manual, thumbnails))

    def _request_thumbnail(self, record: GpsRepairRecord) -> QImage | None:
        """Return the preview, or start decoding it; :meth:`_thumbnail_ready` gets it later."""
        cached = self._thumbs.cached(record.path)
        if cached is None:
            self._thumbs.submit(record.path, _THUMBNAIL_TOKEN)
            return None
        self.media_list.set_thumbnail(record.path, cached)
        return cached

    def _thumbnail_ready(self, path_text: str, image: QImage | None, _token: int) -> None:
        """Add a freshly decoded preview to the list and the map."""
        if image is None:
            return
        path = Path(path_text)
        self.media_list.set_thumbnail(path, image)
        if path in self._scene_paths:
            self.map_panel.set_thumbnail(path, _data_url(image))

    def _rebuild_filter(self) -> None:
        """Offer the ratings with their current number of files."""
        statuses = [suggestion.status for suggestion in self.review.suggestions.values()]
        entries = (
            (tr("Alle ({count})"), None, len(statuses)),
            (tr("Sicher ({count})"), GpsSuggestionStatus.SAFE, statuses.count(GpsSuggestionStatus.SAFE)),
            (tr("Prüfen ({count})"), GpsSuggestionStatus.REVIEW, statuses.count(GpsSuggestionStatus.REVIEW)),
            (tr("Manuell ({count})"), GpsSuggestionStatus.MANUAL, statuses.count(GpsSuggestionStatus.MANUAL)),
        )
        selected = max(self._filter_combo.currentIndex(), 0)
        self._filter_combo.blockSignals(True)
        self._filter_combo.clear()
        for label, status, count in entries:
            self._filter_combo.addItem(label.format(count=count), status)
        self._filter_combo.setCurrentIndex(selected)
        self._filter_combo.blockSignals(False)
        self._apply_filter()

    def _apply_filter(self) -> None:
        """Show only files with the selected rating."""
        wanted = self._filter_combo.currentData()
        self.media_list.show_only(
            {path for path, suggestion in self.review.suggestions.items() if wanted in (None, suggestion.status)}
        )

    def _update_selection_state(self) -> None:
        """Show how many files would be written."""
        self._selection_label.setText(tr("{count} ausgewählt").format(count=len(self.review.chosen)))
        self.apply_button.setEnabled(bool(self.review.chosen) and not self._is_busy)

    # -- decisions ----------------------------------------------------------- #

    def _limits_changed(self) -> None:
        """Rate all suggestions again with the new limits."""
        self.limits_panel.store(self._settings)
        self.review.recalculate()
        self._show_review()

    def _choose(self, path: Path, chosen: bool) -> None:
        """Take over a checkbox the user clicked."""
        self.review.choose(path, chosen)
        self._update_selection_state()

    def _choose_safe(self) -> None:
        """Choose every safe suggestion."""
        self.review.choose_safe()
        self._decisions_changed()

    def _choose_none(self) -> None:
        """Leave out all files."""
        self.review.choose_none()
        self._decisions_changed()

    def _decisions_changed(self) -> None:
        """Show decisions that affect more than one file."""
        self.media_list.refresh_marks(self.review)
        self._update_selection_state()

    def apply_pin_to_selection(self) -> None:
        """Place all highlighted files at the pin and move on to the next one."""
        paths = self.media_list.selected_paths()
        if self.map_panel.pin is None or not paths:
            return
        self.review.set_position(paths, self.map_panel.pin)
        self._decisions_changed()
        self.media_list.activate_next(paths, finished=self.review.manual)

    # -- writing ------------------------------------------------------------- #

    def _request_apply(self) -> None:
        """Ask about backups and hand the batch to the main window."""
        assignments, without_position = self.review.chosen_assignments()
        if without_position:
            message = tr("{count} ausgewählte Datei(en) haben noch keine Position.")
            QMessageBox.warning(self, tr("GPS ergänzen"), message.format(count=len(without_position)))
            return
        answer = QMessageBox.question(
            self,
            tr("GPS-Backup"),
            tr(
                "Vor dem Schreiben ein versioniertes Backup der {count} Datei(en) erstellen?\n\n"
                "Ja = Backup erstellen\nNein = ohne Backup fortfahren"
            ).format(count=len(assignments)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Cancel:
            return
        self.set_busy(True)
        self.applyRequested.emit(assignments, answer == QMessageBox.StandardButton.Yes)

    def set_busy(self, busy: bool) -> None:
        """Block all decisions while GPS data is written."""
        self._is_busy = busy
        self.media_list.setEnabled(not busy)
        self.safe_button.setEnabled(not busy)
        self.map_panel.set_busy(busy)
        self._update_selection_state()
        self._status_label.setText(tr("GPS-Daten werden geschrieben …") if busy else tr("Bereit."))

    def apply_report(self, report: GpsRepairReport) -> None:
        """Take over the result of a write batch and show it."""
        self.set_busy(False)
        self.review.take_over(report)
        self._show_review()
        summary = tr("{changed} GPS-Position(en) geschrieben, {failed} Fehler.").format(
            changed=report.changed, failed=report.failed
        )
        self._status_label.setText(summary)
        self._show_summary(summary, report.manifest_paths[0] if report.manifest_paths else None)

    def _show_summary(self, summary: str, manifest: Path | None) -> None:
        """Show the outcome and offer to open the folder of the manifest."""
        message = QMessageBox(QMessageBox.Icon.Information, tr("GPS ergänzen"), summary, parent=self)
        message.addButton(QMessageBox.StandardButton.Ok)
        if manifest is not None:
            message.addButton(QMessageBox.StandardButton.Open)
            message.setInformativeText(tr("Manifest: {path}\nMit „Öffnen“ den Ordner anzeigen.").format(path=manifest))
        if message.exec() == QMessageBox.StandardButton.Open and manifest is not None:
            open_in_default_app(self, manifest.parent)

    # -- closing ------------------------------------------------------------- #

    def reject(self) -> None:
        """Refuse to close while GPS data is written."""
        if self._is_busy:
            QMessageBox.information(
                self, tr("GPS ergänzen"), tr("Bitte warte, bis der laufende Schreibvorgang beendet ist.")
            )
            return
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        """Close through :meth:`reject`, also when the dialog was never executed."""
        if self._is_busy:
            event.ignore()
            return
        self._thumbs.stop()
        super().closeEvent(event)

    def done(self, result: int) -> None:
        """Stop background work together with the dialog."""
        self._thumbs.stop()
        super().done(result)


def _expander(title: str, content: QWidget) -> QToolButton:
    """Return a button that shows and hides ``content``, which starts hidden."""
    button = QToolButton()
    button.setCheckable(True)

    def show(expanded: bool) -> None:
        content.setVisible(expanded)
        button.setText(f"{'▼' if expanded else '▶'} {title}")

    button.toggled.connect(show)
    show(False)
    return button


def _data_url(image: QImage) -> str:
    """Encode a small preview for a tooltip on the map page."""
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        return ""
    return f"data:image/png;base64,{bytes(buffer.data().toBase64()).decode('ascii')}"
