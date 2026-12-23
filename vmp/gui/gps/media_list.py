"""List of the files without a GPS position."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from pathlib import Path

from PyQt6.QtCore import QSignalBlocker, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QIcon, QImage, QPixmap
from PyQt6.QtWidgets import QAbstractItemView, QTreeWidget, QTreeWidgetItem

from ...core.i18n import tr
from ...gps.records import GpsSuggestion, GpsSuggestionStatus
from .review import GpsReview

_FILE_COLUMN, _TIME_COLUMN, _RATING_COLUMN = range(3)
_PATH_ROLE = Qt.ItemDataRole.UserRole


class MissingGpsList(QTreeWidget):
    """Shows a :class:`GpsReview` and reports what the user activates and checks."""

    activeChanged = pyqtSignal()
    checkToggled = pyqtSignal(object, bool)  # path, checked

    def __init__(self) -> None:
        super().__init__()
        self._items: dict[Path, QTreeWidgetItem] = {}
        self.setHeaderLabels([tr("Datei"), tr("Zeit"), tr("Bewertung")])
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setIconSize(QSize(72, 54))
        self.setAlternatingRowColors(True)
        self.setColumnWidth(_FILE_COLUMN, 240)
        self.setColumnWidth(_TIME_COLUMN, 125)
        self.itemSelectionChanged.connect(self.activeChanged)
        self.itemChanged.connect(self._report_check)

    def show_review(self, review: GpsReview) -> None:
        """List all suggestions again and keep the active file if it is still there."""
        active = self.active_path()
        with QSignalBlocker(self):
            self.clear()
            self._items = {path: self._add_item(suggestion) for path, suggestion in review.suggestions.items()}
            self.refresh_marks(review)
        current = self._items.get(active) if active is not None else None
        self.setCurrentItem(current or self.topLevelItem(0))

    def _add_item(self, suggestion: GpsSuggestion) -> QTreeWidgetItem:
        """Add the row of one file."""
        target = suggestion.target
        time_text = target.local_dt.strftime("%Y-%m-%d %H:%M:%S") if target.local_dt else tr("ohne Zeit")
        item = QTreeWidgetItem([target.path.name, time_text])
        item.setData(_FILE_COLUMN, _PATH_ROLE, str(target.path))
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setToolTip(_RATING_COLUMN, suggestion.summary)
        self.addTopLevelItem(item)
        return item

    def refresh_marks(self, review: GpsReview) -> None:
        """Show which files are chosen and how their position was found."""
        ratings = {
            GpsSuggestionStatus.SAFE: tr("Sicher"),
            GpsSuggestionStatus.REVIEW: tr("Prüfen"),
            GpsSuggestionStatus.MANUAL: tr("Manuell"),
        }
        with QSignalBlocker(self):
            for path, item in self._items.items():
                is_chosen = path in review.chosen
                item.setCheckState(_FILE_COLUMN, Qt.CheckState.Checked if is_chosen else Qt.CheckState.Unchecked)
                rating = tr("Manuell gesetzt") if path in review.manual else ratings[review.suggestions[path].status]
                item.setText(_RATING_COLUMN, rating)

    def set_thumbnail(self, path: Path, image: QImage) -> None:
        """Show the preview of a file."""
        item = self._items.get(path)
        if item is not None:
            with QSignalBlocker(self):
                item.setIcon(_FILE_COLUMN, QIcon(QPixmap.fromImage(image)))

    def show_only(self, paths: Collection[Path]) -> None:
        """Hide every file that is not in ``paths``."""
        for path, item in self._items.items():
            item.setHidden(path not in paths)

    def active_path(self) -> Path | None:
        """Return the file whose details are shown."""
        item = self.currentItem()
        return _path_of(item) if item is not None else None

    def selected_paths(self) -> list[Path]:
        """Return all highlighted files, at least the active one."""
        items = self.selectedItems() or ([self.currentItem()] if self.currentItem() is not None else [])
        return [_path_of(item) for item in items]

    def activate_next(self, edited: Iterable[Path], finished: Collection[Path]) -> None:
        """Move on to the first visible file after ``edited`` that is not finished."""
        first_row = max((self.indexOfTopLevelItem(self._items[path]) for path in edited), default=-1) + 1
        following = (self.topLevelItem(row) for row in range(first_row, self.topLevelItemCount()))
        next_item = next((item for item in following if not item.isHidden() and _path_of(item) not in finished), None)
        if next_item is None:
            return
        with QSignalBlocker(self):
            self.clearSelection()
            self.setCurrentItem(next_item)
            next_item.setSelected(True)
            self.scrollToItem(next_item)
        self.activeChanged.emit()

    def _report_check(self, item: QTreeWidgetItem, column: int) -> None:
        """Report a checkbox the user clicked."""
        if column == _FILE_COLUMN:
            self.checkToggled.emit(_path_of(item), item.checkState(_FILE_COLUMN) == Qt.CheckState.Checked)


def _path_of(item: QTreeWidgetItem) -> Path:
    """Return the file a row stands for."""
    return Path(item.data(_FILE_COLUMN, _PATH_ROLE))
