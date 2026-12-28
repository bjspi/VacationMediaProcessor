"""List of the files without a GPS position."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from pathlib import Path

from PyQt6.QtCore import QModelIndex, QSignalBlocker, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QIcon, QImage, QPalette, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTreeWidget,
    QTreeWidgetItem,
)

from ...core.i18n import tr
from ...gps.records import GpsSuggestion, GpsSuggestionStatus
from ..common.colors import Color
from ..common.row_previews import preview_placeholder, rounded_preview
from .review import GpsReview

_FILE_COLUMN, _TIME_COLUMN, _RATING_COLUMN = range(3)
_PATH_ROLE = Qt.ItemDataRole.UserRole
_PREVIEW_SIZE = QSize(72, 54)
# Room for a preview, a usual file name, the time and the rating.
_MIN_SIZE = QSize(520, 150)


class _RatingDelegate(QStyledItemDelegate):
    """Keeps the color of a rating in selected rows, where Qt would use the same one for all texts."""

    def initStyleOption(self, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        """Use the color of the rating for both states of the row."""
        super().initStyleOption(option, index)
        palette = option.palette
        palette.setBrush(QPalette.ColorRole.HighlightedText, palette.brush(QPalette.ColorRole.Text))
        option.palette = palette


class MissingGpsList(QTreeWidget):
    """Shows a :class:`GpsReview` and reports what the user activates and checks."""

    activeChanged = pyqtSignal()
    checkToggled = pyqtSignal(object, bool)  # path, checked

    def __init__(self) -> None:
        super().__init__()
        self._items: dict[Path, QTreeWidgetItem] = {}
        self.setObjectName("gpsList")
        self.setHeaderLabels([tr("Datei"), tr("Zeit"), tr("Bewertung")])
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setIconSize(_PREVIEW_SIZE)
        self.setRootIsDecorated(False)
        self.setItemDelegateForColumn(_RATING_COLUMN, _RatingDelegate(self))
        self.setMinimumSize(_MIN_SIZE)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.header().setSectionResizeMode(_FILE_COLUMN, QHeaderView.ResizeMode.Stretch)
        self.itemSelectionChanged.connect(self.activeChanged)
        self.itemChanged.connect(self._report_check)

    def show_review(self, review: GpsReview) -> None:
        """List all suggestions again and keep the active file, or begin with the first undecided one."""
        active = self.active_path()
        with QSignalBlocker(self):
            self.clear()
            self._items = {path: self._add_item(suggestion) for path, suggestion in review.suggestions.items()}
            self.refresh_marks(review)
        undecided = next((item for path, item in self._items.items() if path not in review.decided), None)
        self.setCurrentItem(self._items.get(active) or undecided or self.topLevelItem(0))

    def _add_item(self, suggestion: GpsSuggestion) -> QTreeWidgetItem:
        """Add the row of one file."""
        target = suggestion.target
        time_text = target.local_dt.strftime("%Y-%m-%d %H:%M:%S") if target.local_dt else tr("ohne Zeit")
        item = QTreeWidgetItem([target.path.name, time_text])
        item.setData(_FILE_COLUMN, _PATH_ROLE, str(target.path))
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setToolTip(_RATING_COLUMN, suggestion.summary)
        item.setIcon(_FILE_COLUMN, _preview_icon(preview_placeholder(target.kind, _PREVIEW_SIZE)))
        self.addTopLevelItem(item)
        return item

    def refresh_marks(self, review: GpsReview) -> None:
        """Show which files are chosen, and the rating or what the user made of it."""
        with QSignalBlocker(self):
            for path, item in self._items.items():
                is_chosen = path in review.chosen
                item.setCheckState(_FILE_COLUMN, Qt.CheckState.Checked if is_chosen else Qt.CheckState.Unchecked)
                rating, color = _rating(review, path)
                item.setText(_RATING_COLUMN, rating)
                item.setForeground(_RATING_COLUMN, QBrush(QColor(color.css)))

    def set_thumbnail(self, path: Path, image: QImage) -> None:
        """Show the preview of a file."""
        item = self._items.get(path)
        if item is not None:
            with QSignalBlocker(self):
                item.setIcon(_FILE_COLUMN, _preview_icon(rounded_preview(image, _PREVIEW_SIZE)))

    def show_only(self, paths: Collection[Path]) -> None:
        """Hide every file that is not in ``paths``."""
        for path, item in self._items.items():
            item.setHidden(path not in paths)

    def is_filtered_out(self, path: Path) -> bool:
        """Return whether :meth:`show_only` hides a file."""
        return self._items[path].isHidden()

    def activate(self, path: Path) -> None:
        """Highlight one file and nothing else."""
        self._activate_item(self._items[path])

    def active_path(self) -> Path | None:
        """Return the file whose details are shown."""
        item = self.currentItem()
        return _path_of(item) if item is not None else None

    def selected_paths(self) -> list[Path]:
        """Return all highlighted files, at least the active one."""
        items = self.selectedItems() or ([self.currentItem()] if self.currentItem() is not None else [])
        return [_path_of(item) for item in items]

    def activate_next(self, edited: Iterable[Path], finished: Collection[Path]) -> None:
        """Move on to the next visible file after ``edited`` that is not finished, and start over at the end.

        Once everything is finished, it is simply the next file.
        """
        first_row = max((self.indexOfTopLevelItem(self._items[path]) for path in edited), default=-1) + 1
        below, above = range(first_row, self.topLevelItemCount()), range(first_row)
        visible = [item for item in map(self.topLevelItem, (*below, *above)) if not item.isHidden()]
        unfinished = [item for item in visible if _path_of(item) not in finished]
        still_below = [item for item in visible if self.indexOfTopLevelItem(item) in below]
        next_item = next(iter(unfinished or still_below), None)
        if next_item is not None:
            self._activate_item(next_item)

    def _activate_item(self, item: QTreeWidgetItem) -> None:
        """Highlight one row and report it once."""
        with QSignalBlocker(self):
            self.clearSelection()
            self.setCurrentItem(item)
            item.setSelected(True)
            self.scrollToItem(item)
        self.activeChanged.emit()

    def _report_check(self, item: QTreeWidgetItem, column: int) -> None:
        """Report a checkbox the user clicked."""
        if column == _FILE_COLUMN:
            self.checkToggled.emit(_path_of(item), item.checkState(_FILE_COLUMN) == Qt.CheckState.Checked)


def status_name(status: GpsSuggestionStatus) -> tuple[str, Color]:
    """Return what the user reads for a rating, and in which color."""
    match status:
        case GpsSuggestionStatus.SAFE:
            return tr("Sicher"), Color.SUCCESS
        case GpsSuggestionStatus.REVIEW:
            return tr("Prüfen"), Color.WARNING
        case GpsSuggestionStatus.MANUAL:
            return tr("Manuell"), Color.ERROR


def _rating(review: GpsReview, path: Path) -> tuple[str, Color]:
    """Return what the user decided about a file, or how good its suggestion is."""
    status = review.suggestions[path].status
    if path in review.declined:
        return tr("Weggelassen"), Color.TEXT_FAINT
    if path in review.manual:
        return tr("Manuell gesetzt"), Color.SUCCESS
    if path in review.chosen and status == GpsSuggestionStatus.REVIEW:
        return tr("Bestätigt"), Color.SUCCESS
    return status_name(status)


def _path_of(item: QTreeWidgetItem) -> Path:
    """Return the file a row stands for."""
    return Path(item.data(_FILE_COLUMN, _PATH_ROLE))


def _preview_icon(preview: QPixmap) -> QIcon:
    """Return a preview that keeps its colors when its row is selected; Qt would tint it."""
    icon = QIcon(preview)
    icon.addPixmap(preview, QIcon.Mode.Selected)
    return icon
