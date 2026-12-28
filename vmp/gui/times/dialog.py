"""Dialog that corrects the capture times of one or many files and shows the result beforehand."""

from __future__ import annotations

from datetime import timedelta
from enum import IntEnum

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import (
    QBoxLayout,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from ...core.i18n import tr
from ...core.models import AnalysisResult, AppSettings, MediaKind
from ...timestamps.correction import correct_capture_time, has_capture_time
from ...timestamps.parsing import format_offset
from ..common.colors import Color
from ..common.dialog_geometry import relative_geometry, restore_relative_geometry
from ..common.form_rows import option_row
from ..common.icons import Icon, icon_pixmap
from .moved_files import COMBO_WIDTH, TITLE_HEIGHT, MovedFiles
from .pages import ChangePage, ReferencePage, SetPage, ShiftPage
from .scope import possible_scopes

_MIN_WIDTH = 760
_FIRST_SIZE = QSize(900, 780)
_ARROW_SIZE = 20

# All offsets from UTC that are in use somewhere, in hours. The first choice leaves the zone to the file.
_PARTIAL_HOURS = (-9.5, -3.5, -2.5, 3.5, 4.5, 5.5, 5.75, 6.5, 8.75, 9.5, 10.5, 12.75, 13.75)
_ZONES = (None, *(timedelta(hours=hours) for hours in sorted((*range(-12, 15), *_PARTIAL_HOURS))))


class ChangeKind(IntEnum):
    """The ways to correct times, in the order of the tabs."""

    SET = 0
    SHIFT = 1
    REFERENCE = 2


class TimeCorrectionDialog(QDialog):
    """Lets the user choose new times; ``corrected`` holds the changed analyses afterwards."""

    def __init__(
        self,
        parent: QWidget | None,
        lead: AnalysisResult,
        selected: list[AnalysisResult],
        everything: list[AnalysisResult],
        settings: AppSettings,
    ) -> None:
        """``lead`` is the file the user clicked; it stands for its camera and gets the time that is entered."""
        super().__init__(parent)
        self.setWindowTitle(tr("Aufnahmezeit korrigieren"))
        self.setMinimumWidth(_MIN_WIDTH)
        self.resize(_FIRST_SIZE)
        self.corrected: list[AnalysisResult] = []
        self._tolerance = settings.metadata.sanity_tolerance_seconds
        selected_paths = {result.item.path for result in selected}
        candidates = [
            result for result in everything if has_capture_time(result) and result.item.path not in selected_paths
        ]
        self._reference_page = ReferencePage(lead, candidates, settings)
        # Unlike QTabWidget, the two parts allow to put the files below a page or beside it.
        self._tabs, self._pages = QTabBar(), QStackedWidget()
        self._tabs.setExpanding(False)
        for title, page in (
            (tr("Zeit setzen"), SetPage(lead)),
            (tr("Zeit verschieben"), ShiftPage()),
            (tr("An Referenzbild ausrichten"), self._reference_page),
        ):
            self._tabs.addTab(title)
            self._pages.addWidget(page)
            page.changed.connect(self._show_result)
        self._moved_files = MovedFiles(lead, possible_scopes(selected, everything, lead), settings)
        self._arrow = QLabel()
        self._body = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self._zone_combo = _zone_combo()
        self._note = QLabel()
        self._note.setObjectName("hint")
        self._note.setWordWrap(True)
        self._apply_button = QPushButton()
        self._build_ui()
        restore_relative_geometry(self, settings.time_window_geometry)

        self._reference_page.referenceChosen.connect(self._suggest_zone)
        self._tabs.currentChanged.connect(self._open_page)
        self._moved_files.scopeChanged.connect(self._show_result)
        self._zone_combo.currentIndexChanged.connect(self._show_result)
        self._open_page(ChangeKind.SET)

    def start_with(self, kind: ChangeKind, reference: AnalysisResult | None = None) -> None:
        """Open the page for a kind of change, with a reference if there is one already."""
        self._tabs.setCurrentIndex(kind)
        if reference is not None:
            self._reference_page.choose(reference)

    def result_geometry(self) -> str:
        """Return size and place for the next time."""
        return relative_geometry(self)

    def done(self, result: int) -> None:
        """Let go of all files before the dialog closes."""
        self._reference_page.stop_previews()
        self._moved_files.stop_previews()
        super().done(result)

    # -- layout -------------------------------------------------------------- #

    def _build_ui(self) -> None:
        """Arrange the page and the files it changes above the options they share."""
        self._arrow.setPixmap(icon_pixmap(Icon.ARROW, Color.ACCENT, _ARROW_SIZE, self.devicePixelRatioF()))
        self._arrow.setFixedHeight(TITLE_HEIGHT)
        self._body.setSpacing(14)
        self._body.addWidget(self._pages)
        self._body.addWidget(self._arrow, alignment=Qt.AlignmentFlag.AlignTop)
        self._body.addWidget(self._moved_files, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(12)
        layout.addWidget(self._tabs)
        layout.addLayout(self._body, 1)
        layout.addLayout(self._shared_options())
        layout.addLayout(self._footer())

    def _shared_options(self) -> QLayout:
        """Put the time zone next to what is worth knowing about the result."""
        zone_info = tr(
            "„Unverändert“ behält die Zeitzone, die in der Datei steht. "
            "Ein Referenzbild bringt seine Zeitzone mit, wenn sie bekannt ist."
        )
        options = QHBoxLayout()
        options.addWidget(self._note, 1)
        options.addWidget(option_row(tr("Zeitzone am Aufnahmeort"), self._zone_combo, zone_info))
        return options

    def _footer(self) -> QLayout:
        """Build the final buttons."""
        cancel_button = QPushButton(tr("Abbrechen"))
        cancel_button.clicked.connect(self.reject)
        self._apply_button.setObjectName("primaryButton")
        self._apply_button.setDefault(True)
        self._apply_button.clicked.connect(self.accept)
        hint = QLabel(tr("Die Dateien ändern sich erst beim Verarbeiten."))
        hint.setObjectName("hint")
        footer = QHBoxLayout()
        footer.addWidget(hint, 1)
        footer.addWidget(cancel_button)
        footer.addWidget(self._apply_button)
        return footer

    # -- result -------------------------------------------------------------- #

    def _page(self) -> ChangePage:
        """Return the page that is open."""
        return self._pages.currentWidget()

    def _open_page(self, position: int) -> None:
        """Show a page above the files it changes, or a reference beside them."""
        policy, direction = QSizePolicy.Policy, QBoxLayout.Direction
        for index in range(self._pages.count()):
            # Otherwise the largest page decides how much room all of them take.
            size_policy = policy.Preferred if index == position else policy.Ignored
            self._pages.widget(index).setSizePolicy(size_policy, size_policy)
        self._pages.setCurrentIndex(position)
        is_reference = position == ChangeKind.REFERENCE
        self._body.setDirection(direction.RightToLeft if is_reference else direction.TopToBottom)
        self._body.setStretchFactor(self._pages, int(is_reference))
        self._arrow.setVisible(is_reference)
        self._moved_files.show_lead(is_reference)
        self._suggest_zone()

    def _suggest_zone(self) -> None:
        """Take over the time zone of the reference, or leave it to the files."""
        offset = self._page().suggested_offset()
        self._zone_combo.blockSignals(True)
        self._zone_combo.setCurrentIndex(_ZONES.index(offset) if offset in _ZONES else 0)
        self._zone_combo.blockSignals(False)
        self._show_result()

    def _show_result(self) -> None:
        """Calculate all new times and show them."""
        results = self._moved_files.results
        page, offset = self._page(), _ZONES[self._zone_combo.currentIndex()]
        new_times = [page.new_time(result) for result in results]
        self.corrected = [
            correct_capture_time(result, new_time, offset, self._tolerance)
            for result, new_time in zip(results, new_times, strict=True)
            if new_time is not None
        ]
        self._moved_files.show_new_times(new_times)
        self._note.setText("\n".join(self._notes(results)))
        self._apply_button.setText(tr("Für {count} Datei(en) übernehmen").format(count=len(self.corrected)))
        self._apply_button.setEnabled(bool(self.corrected))

    def _notes(self, results: list[AnalysisResult]) -> list[str]:
        """Point out what is easily overlooked."""
        notes = []
        if not self.corrected:
            return notes
        if unchanged := len(results) - len(self.corrected):
            notes.append(tr("{count} Datei(en) bleiben unverändert.").format(count=unchanged))
        if any(result.item.kind == MediaKind.VIDEO and result.resolved.offset is None for result in self.corrected):
            notes.append(
                tr(
                    "Bei Videos ohne Zeitzone zeigen andere Programme die Uhrzeit oft falsch an. Wähle sie am besten aus."
                )
            )
        return notes


def _zone_combo() -> QComboBox:
    """Offer to keep the time zone of the files or to choose another one."""
    combo = QComboBox()
    combo.setFixedWidth(COMBO_WIDTH)
    combo.addItems([f"UTC{format_offset(offset)}" if offset is not None else tr("Unverändert") for offset in _ZONES])
    return combo
