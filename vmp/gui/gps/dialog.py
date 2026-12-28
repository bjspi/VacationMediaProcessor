"""Review dialog for media without a GPS position."""

from __future__ import annotations

from html import escape
from pathlib import Path

from PyQt6.QtCore import QBuffer, QIODevice, Qt, pyqtSignal
from PyQt6.QtGui import QCloseEvent, QImage, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QComboBox,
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
from ...gps.records import GpsRepairRecord, GpsRepairReport, GpsSuggestion, GpsSuggestionStatus
from ..common.colors import Color
from ..common.dialog_geometry import relative_geometry, restore_relative_geometry
from ..common.map_dialog import MapDialog
from ..common.thumbnails import ThumbnailService, ThumbRelay
from ..common.tool_launcher import open_in_default_app
from .limits_panel import GpsLimitsPanel
from .map_panel import GpsMapPanel
from .map_scene import build_scene
from .media_list import MissingGpsList, status_name
from .review import GpsReview
from .surroundings import located_surroundings, neighbours
from .timeline import Timeline

_THUMBNAIL_TOKEN = 1


class GpsRepairDialog(MapDialog):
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
        self.resize(1240, 860)
        self.review = GpsReview(records, settings)
        self._settings = settings
        self._scene_paths: set[Path] = set()
        self._is_busy = False

        self._relay = ThumbRelay()
        self._relay.ready.connect(self._thumbnail_ready)
        self._thumbs = ThumbnailService(ffmpeg, self._relay, workers=thumbnail_workers, cache_mode=thumbnail_cache_mode)
        self.media_list = MissingGpsList()
        self.media_list.activeChanged.connect(self._show_active)
        self.media_list.checkToggled.connect(self._choose)
        self.timeline = Timeline()
        self.map_panel = GpsMapPanel(map_settings or MapSettings())
        self.map_panel.pinChanged.connect(self._show_pin)
        self.timeline.placePicked.connect(self.map_panel.place_pin)
        self.timeline.fileChosen.connect(self._go_to)
        self.timeline.targetOpened.connect(lambda path: open_in_default_app(self, path))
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
                "Sichere Vorschläge sind schon ausgewählt. Geh die übrigen durch: "
                "Die Eingabetaste übernimmt, Entf lässt weg, danach kommt die nächste Datei."
            )
        )
        hint.setObjectName("sectionHint")
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._list_panel())
        splitter.addWidget(self._review_panel())
        splitter.setSizes([540, 700])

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
        """Build the frame around the file list."""
        panel = QFrame()
        panel.setObjectName("sideSection")
        QVBoxLayout(panel).addWidget(self.media_list)
        return panel

    def _review_panel(self) -> QWidget:
        """Build everything needed to decide about the active file: reason, neighbours, map and buttons."""
        self._reason_label = QLabel()
        self._reason_label.setWordWrap(True)
        self._reason_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        panel = QFrame()
        panel.setObjectName("sideSection")
        layout = QVBoxLayout(panel)
        layout.setSpacing(10)
        layout.addWidget(self._reason_label)
        layout.addWidget(self.timeline)
        layout.addWidget(self.map_panel, 1)
        layout.addLayout(self._decision_row())
        return panel

    def _decision_row(self) -> QLayout:
        """Build the two buttons that decide about the highlighted files; keys in the list do the same."""
        self._position_label = QLabel()
        self.decline_button = QPushButton(tr("Weglassen"))
        self.decline_button.setToolTip(tr("Ohne Position lassen und weiter (Entf)"))
        self.decline_button.clicked.connect(self.decline)
        self.accept_button = QPushButton()
        self.accept_button.setObjectName("primaryButton")
        self.accept_button.setToolTip(tr("Für das Schreiben auswählen und weiter (Eingabetaste)"))
        self.accept_button.clicked.connect(self.take_over)
        for button in (self.decline_button, self.accept_button):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for key, decide in (
            (Qt.Key.Key_Return, self.take_over),
            (Qt.Key.Key_Enter, self.take_over),
            (Qt.Key.Key_Delete, self.decline),
        ):
            QShortcut(QKeySequence(key), self.media_list, decide, context=Qt.ShortcutContext.WidgetShortcut)
        row = QHBoxLayout()
        row.addWidget(self._position_label, 1)
        row.addWidget(self.decline_button)
        row.addWidget(self.accept_button)
        return row

    def _footer(self) -> QLayout:
        """Build the status text and the final buttons."""
        self._status_label = QLabel(tr("Bereit."))
        self.apply_button = QPushButton(tr("Ausgewählte GPS-Daten schreiben"))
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
            self.timeline.clear()
            self.map_panel.clear()
            self._reason_label.setText(tr("Alle gescannten Dateien enthalten GPS-Positionen."))

    def _show_active(self) -> None:
        """Show why the active file is rated as it is, and its surroundings."""
        path = self.media_list.active_path()
        if path is None:
            return
        suggestion = self.review.suggestions[path]
        self._reason_label.setText(_explanation(suggestion, self.review.errors.get(path, "")))
        before, after = neighbours(self.review.records, suggestion)
        self.timeline.show_file(suggestion, before, after)
        context = located_surroundings(self.review.records, suggestion)
        self._scene_paths = {path, *(record.path for record in context)}
        shown = {record.path: record for record in (*before, *after, *context, suggestion.target)}
        images = {shown_path: self._request_thumbnail(record) for shown_path, record in shown.items()}
        thumbnails = {
            scene_path: _data_url(image)
            for scene_path in self._scene_paths
            if (image := images[scene_path]) is not None
        }
        position = self.review.position_of(path)
        self.map_panel.show_scene(build_scene(context, suggestion, position, path in self.review.manual, thumbnails))

    def _go_to(self, path: Path) -> None:
        """Make another file the active one, also if the filter hides it at the moment."""
        if self.media_list.is_filtered_out(path):
            self._filter_combo.setCurrentIndex(0)
        self.media_list.activate(path)

    def _show_pin(self) -> None:
        """Show what the current pin means for the active file and what the buttons would do."""
        pin = self.map_panel.pin
        self.timeline.show_distances(pin)
        self._position_label.setText(
            f"{pin.latitude:.6f}, {pin.longitude:.6f}" if pin is not None else tr("Klicke auf die Karte.")
        )
        self._update_decision_buttons()

    def _update_decision_buttons(self) -> None:
        """Name the position that would be taken over, and for how many files."""
        count = len(self.media_list.selected_paths())
        label = tr("Pin übernehmen") if self.map_panel.is_pin_moved else tr("Vorschlag übernehmen")
        self.accept_button.setText(f"{label} ({count})" if count > 1 else label)
        self.accept_button.setEnabled(self.map_panel.pin is not None and count > 0 and not self._is_busy)
        self.decline_button.setEnabled(count > 0 and not self._is_busy)

    def _request_thumbnail(self, record: GpsRepairRecord) -> QImage | None:
        """Return the preview, or start decoding it; :meth:`_thumbnail_ready` gets it later."""
        cached = self._thumbs.cached(record.path)
        if cached is None:
            self._thumbs.submit(record.path, _THUMBNAIL_TOKEN)
            return None
        self._show_thumbnail(record.path, cached)
        return cached

    def _thumbnail_ready(self, path_text: str, image: QImage | None, _token: int) -> None:
        """Add a freshly decoded preview to the list and the map."""
        if image is None:
            return
        path = Path(path_text)
        self._show_thumbnail(path, image)
        if path in self._scene_paths:
            self.map_panel.set_thumbnail(path, _data_url(image))

    def _show_thumbnail(self, path: Path, image: QImage) -> None:
        """Show a preview in the list and among the neighbours."""
        self.media_list.set_thumbnail(path, image)
        self.timeline.set_thumbnail(path, image)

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
        """Show how many files would be written and how many still need a decision."""
        undecided = len(self.review.suggestions.keys() - self.review.decided)
        progress = tr("noch {count} zu prüfen").format(count=undecided) if undecided else tr("alles geprüft")
        self._selection_label.setText(
            tr("{count} ausgewählt · {progress}").format(count=len(self.review.chosen), progress=progress)
        )
        self.apply_button.setEnabled(bool(self.review.chosen) and not self._is_busy)
        self._update_decision_buttons()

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

    def take_over(self) -> None:
        """Choose all highlighted files, at the pin if the user moved it, and go on to the next one."""
        paths = self.media_list.selected_paths()
        if self.map_panel.pin is None or not paths:
            return
        if self.map_panel.is_pin_moved:
            self.review.set_position(paths, self.map_panel.pin)
        else:
            self.review.confirm(paths)
        self._go_on_after(paths)

    def decline(self) -> None:
        """Leave the highlighted files without a position and go on to the next one."""
        paths = self.media_list.selected_paths()
        for path in paths:
            self.review.choose(path, False)
        self._go_on_after(paths)

    def _go_on_after(self, paths: list[Path]) -> None:
        """Show the decision about some files and the next one without any."""
        self._decisions_changed()
        self.media_list.activate_next(paths, finished=self.review.decided)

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


def _explanation(suggestion: GpsSuggestion, error: str) -> str:
    """Return rating, reason and doubts of a suggestion as formatted text."""
    name, color = status_name(suggestion.status)
    lines = [f"<b style='color: {color.css}'>{name}</b> · {escape(suggestion.reason)}"]
    if suggestion.doubts:
        doubts = tr("Nicht automatisch sicher: {doubts}.").format(doubts=", ".join(suggestion.doubts))
        lines.append(f"<span style='color: {Color.TEXT_MUTED.css}'>{escape(doubts)}</span>")
    if error:
        message = tr("Fehler: {error}").format(error=error)
        lines.append(f"<span style='color: {Color.ERROR.css}'>{escape(message)}</span>")
    return "<br>".join(lines)


def _data_url(image: QImage) -> str:
    """Encode a small preview for a tooltip on the map page."""
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "JPG"):
        return ""
    return f"data:image/jpeg;base64,{bytes(buffer.data().toBase64()).decode('ascii')}"
