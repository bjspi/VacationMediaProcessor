"""Dialog that corrects the capture times of one or many files and shows the result beforehand."""

from __future__ import annotations

from datetime import datetime, timedelta
from enum import IntEnum

from PyQt6.QtCore import QSize
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTabBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core.i18n import tr
from ...core.models import AnalysisResult, AppSettings, MediaKind
from ...timestamps.correction import correct_capture_time, has_capture_time
from ...timestamps.parsing import format_offset
from ..common.dialog_geometry import relative_geometry, restore_relative_geometry
from ..common.form_rows import option_row
from .pages import ChangePage, ReferencePage, SetPage, ShiftPage
from .scope import possible_scopes

_MIN_WIDTH = 760
_FIRST_SIZE = QSize(860, 780)
_COMBO_WIDTH = 210
_MIN_RESULT_HEIGHT = 110
# Enough to check the result; thousands of rows would only slow down every keystroke.
_MAX_PREVIEW_ROWS = 200
_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"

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
        self._scopes = possible_scopes(selected, everything, lead)
        selected_paths = {result.item.path for result in selected}
        candidates = [
            result for result in everything if has_capture_time(result) and result.item.path not in selected_paths
        ]
        self._reference_page = ReferencePage(lead, candidates, settings)
        # Unlike QTabWidget, the two parts can give room to the result while a page needs little.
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
        self._scope_combo = QComboBox()
        self._scope_combo.addItems([scope.label for scope in self._scopes])
        self._scope_combo.setFixedWidth(_COMBO_WIDTH)
        self._zone_combo = _zone_combo()
        self._result_tree = _result_tree()
        self._note = QLabel()
        self._note.setObjectName("hint")
        self._note.setWordWrap(True)
        self._apply_button = QPushButton()
        self._layout = QVBoxLayout(self)
        self._build_ui()
        restore_relative_geometry(self, settings.time_window_geometry)

        self._reference_page.referenceChosen.connect(self._suggest_zone)
        self._tabs.currentChanged.connect(self._open_page)
        self._scope_combo.currentIndexChanged.connect(self._show_result)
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
        super().done(result)

    # -- layout -------------------------------------------------------------- #

    def _build_ui(self) -> None:
        """Arrange the pages above the options they share and the result."""
        layout = self._layout
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)
        layout.addWidget(self._tabs)
        layout.addWidget(self._pages)
        layout.addLayout(self._shared_options())
        layout.addWidget(self._result_tree)
        layout.addWidget(self._note)
        layout.addLayout(self._footer())

    def _shared_options(self) -> QLayout:
        """Put the options that all pages share next to each other."""
        zone_info = tr(
            "„Unverändert“ behält die Zeitzone, die in der Datei steht. "
            "Ein Referenzbild bringt seine Zeitzone mit, wenn sie bekannt ist."
        )
        options = QHBoxLayout()
        options.addWidget(option_row(tr("Gilt für"), self._scope_combo))
        options.addStretch(1)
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
        """Show a page and give the height to its pictures, or else to the result."""
        policy = QSizePolicy.Policy
        for index in range(self._pages.count()):
            # Otherwise the highest page decides how much room all of them take.
            height_policy = policy.Preferred if index == position else policy.Ignored
            self._pages.widget(index).setSizePolicy(policy.Preferred, height_policy)
        self._pages.setCurrentIndex(position)
        shows_pictures = position == ChangeKind.REFERENCE
        self._layout.setStretchFactor(self._pages, int(shows_pictures))
        self._layout.setStretchFactor(self._result_tree, int(not shows_pictures))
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
        results = self._scopes[self._scope_combo.currentIndex()].results
        page, offset = self._page(), _ZONES[self._zone_combo.currentIndex()]
        changes = [(result, new_time) for result in results if (new_time := page.new_time(result)) is not None]
        self.corrected = [
            correct_capture_time(result, new_time, offset, self._tolerance) for result, new_time in changes
        ]
        self._result_tree.clear()
        self._result_tree.addTopLevelItems([_result_row(*change) for change in changes[:_MAX_PREVIEW_ROWS]])
        self._note.setText("\n".join(self._notes(results)))
        self._note.setVisible(bool(self._note.text()))
        self._apply_button.setText(tr("Für {count} Datei(en) übernehmen").format(count=len(changes)))
        self._apply_button.setEnabled(bool(changes))

    def _notes(self, results: list[AnalysisResult]) -> list[str]:
        """Point out what the list does not show."""
        notes = []
        if not self.corrected:
            return notes
        if (hidden := len(self.corrected) - _MAX_PREVIEW_ROWS) > 0:
            notes.append(tr("… und {count} weitere Datei(en).").format(count=hidden))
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
    combo.setFixedWidth(_COMBO_WIDTH)
    combo.addItems([f"UTC{format_offset(offset)}" if offset is not None else tr("Unverändert") for offset in _ZONES])
    return combo


def _result_tree() -> QTreeWidget:
    """Return the empty list of old and new times."""
    tree = QTreeWidget()
    tree.setObjectName("timeList")
    tree.setHeaderLabels([tr("Datei"), tr("Bisher"), tr("Neu")])
    tree.setRootIsDecorated(False)
    tree.setUniformRowHeights(True)
    tree.setMinimumHeight(_MIN_RESULT_HEIGHT)
    tree.header().setStretchLastSection(False)
    tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    for column in (1, 2):
        tree.header().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
    return tree


def _result_row(result: AnalysisResult, new_time: datetime) -> QTreeWidgetItem:
    """Return one file with its old and its new time."""
    old_time = f"{result.resolved.local_dt:{_TIME_FORMAT}}" if has_capture_time(result) else "—"
    return QTreeWidgetItem([str(result.item.relative_path), old_time, f"{new_time:{_TIME_FORMAT}}"])
