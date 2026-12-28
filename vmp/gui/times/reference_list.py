"""List of pictures to choose the one with the right time from."""

from __future__ import annotations

from datetime import datetime

from PyQt6.QtCore import QAbstractListModel, QModelIndex, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QLineEdit, QListView, QVBoxLayout, QWidget

from ...core.i18n import tr
from ...core.models import AnalysisResult, AppSettings
from ...metadata.camera import camera_model
from ..common.row_previews import RowPreviews

_PREVIEW_SIZE = QSize(108, 76)
_CELL_SIZE = QSize(124, 122)
_ROOT = QModelIndex()


class _ReferenceModel(QAbstractListModel):
    """Shows one file per item. Qt only asks for the previews it paints."""

    def __init__(self, previews: RowPreviews, parent: QWidget) -> None:
        super().__init__(parent)
        self._previews = previews
        self.results: list[AnalysisResult] = []

    def show_results(self, results: list[AnalysisResult]) -> None:
        """Show other files."""
        self.beginResetModel()
        self.results = results
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = _ROOT) -> int:
        """Return the number of files."""
        return 0 if parent.isValid() else len(self.results)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        """Return name and time, preview, or the full path."""
        result = self.results[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return f"{result.item.path.name}\n{result.resolved.local_dt:%Y-%m-%d %H:%M:%S}"
        if role == Qt.ItemDataRole.DecorationRole:
            picture = self._previews.picture(result.item)
            icon = QIcon(picture)
            # Otherwise Qt tints the chosen picture, which should stand out and not look faded.
            icon.addPixmap(picture, QIcon.Mode.Selected)
            return icon
        if role == Qt.ItemDataRole.ToolTipRole:
            return "\n".join(filter(None, (str(result.item.relative_path), camera_model(result.metadata.tags))))
        return None


class ReferenceList(QWidget):
    """Searchable pictures in the order they were taken."""

    chosen = pyqtSignal(object)  # AnalysisResult

    def __init__(self, candidates: list[AnalysisResult], settings: AppSettings) -> None:
        super().__init__()
        self._candidates = sorted(candidates, key=lambda result: result.resolved.local_dt)
        self._previews = RowPreviews(settings, self)
        self._previews.set_look(_PREVIEW_SIZE)
        self._model = _ReferenceModel(self._previews, self)
        self._view = QListView()
        self._view.setObjectName("referenceList")
        self._view.setModel(self._model)
        self._view.setViewMode(QListView.ViewMode.IconMode)
        self._view.setMovement(QListView.Movement.Static)
        self._view.setResizeMode(QListView.ResizeMode.Adjust)
        self._view.setUniformItemSizes(True)
        self._view.setIconSize(_PREVIEW_SIZE)
        self._view.setGridSize(_CELL_SIZE)
        self._view.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self._view.setMinimumHeight(_CELL_SIZE.height() + 12)
        self._view.verticalScrollBar().valueChanged.connect(self._previews.skip_waiting)
        self._view.selectionModel().currentChanged.connect(self._report_choice)
        self._previews.changed.connect(self._view.viewport().update)
        self._search = QLineEdit()
        self._search.setPlaceholderText(tr("Nach Name, Kamera oder Datum suchen …"))
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._filter)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._search)
        layout.addWidget(self._view, 1)
        self._model.show_results(self._candidates)

    def select(self, reference: AnalysisResult) -> None:
        """Choose a file."""
        row = next(
            (row for row, result in enumerate(self._model.results) if result.item.path == reference.item.path), None
        )
        if row is not None:
            self._view.setCurrentIndex(self._model.index(row))
            self._view.scrollTo(self._model.index(row), QListView.ScrollHint.PositionAtCenter)

    def scroll_to(self, moment: datetime) -> None:
        """Show the files taken around a time."""
        if self._model.results:
            distances = [abs(result.resolved.local_dt - moment) for result in self._model.results]
            nearest = self._model.index(distances.index(min(distances)))
            self._view.scrollTo(nearest, QListView.ScrollHint.PositionAtCenter)

    def stop_previews(self) -> None:
        """Close all files, as the dialog is about to go."""
        self._previews.stop()

    def _filter(self, text: str) -> None:
        """Show only files that contain all words."""
        words = text.casefold().split()
        self._model.show_results(
            [result for result in self._candidates if all(word in _searched_text(result) for word in words)]
        )

    def _report_choice(self, current: QModelIndex, _previous: QModelIndex) -> None:
        """Report the file the user clicked."""
        if current.isValid():
            self.chosen.emit(self._model.results[current.row()])


def _searched_text(result: AnalysisResult) -> str:
    """Return everything a search looks at."""
    moment = f"{result.resolved.local_dt:%Y-%m-%d %H:%M:%S}"
    return f"{result.item.relative_path} {camera_model(result.metadata.tags)} {moment}".casefold()
