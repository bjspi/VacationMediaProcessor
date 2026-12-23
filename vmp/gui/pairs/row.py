"""One pair in the cleanup dialog: both previews, what kind of edit it is, and what to delete."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QImage, QMouseEvent
from PyQt6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QLayout, QVBoxLayout, QWidget

from ...core.i18n import tr
from ...core.models import AnalysisResult, MediaItem
from ...pair_cleanup import PairCandidate
from ..common.colors import Color
from ..common.plan_display import human_size
from ..common.tool_launcher import open_in_default_app
from .comparison import comparison_box, draw_bigger, draw_smaller, upright_size
from .worker import THUMB_SIZE

_MAX_BOX = QSize(THUMB_SIZE, THUMB_SIZE)


class _ClickableLabel(QLabel):
    """Label that reports a click."""

    clicked = pyqtSignal()

    def __init__(self, text: str, tooltip: str, style_name: str) -> None:
        super().__init__(text)
        self.setObjectName(style_name)
        self.setToolTip(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """Report the click of the left button."""
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()


class PairRow(QFrame):
    """Shows a pair and remembers which of its files should be deleted.

    A crop is redundant, so only that file can be deleted. Two different looks are both
    worth keeping; there the user unchecks what is not needed.
    """

    comparisonRequested = pyqtSignal()

    def __init__(self, pair: PairCandidate) -> None:
        super().__init__()
        self.pair = pair
        self._bigger_image: QImage | None = None
        self._smaller_image: QImage | None = None
        self.setObjectName("pairRow")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self._bigger_thumb = self._thumbnail()
        self._smaller_thumb = self._thumbnail()
        self._resize_thumbnails(upright_size(pair.bigger, None) or _MAX_BOX)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(12)
        layout.addLayout(self._image_column(tr("Original: {name}"), pair.bigger_path, self._bigger_thumb))
        layout.addLayout(self._image_column(tr("Bearbeitet: {name}"), pair.smaller_path, self._smaller_thumb))
        layout.addLayout(self._decision_column(), 1)

    # -- layout -------------------------------------------------------------- #

    def _thumbnail(self) -> _ClickableLabel:
        """Build an empty preview; a click compares both images in full size."""
        thumbnail = _ClickableLabel("…", tr("Klick: beide Bilder groß nebeneinander vergleichen"), "photo")
        thumbnail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        thumbnail.clicked.connect(self.comparisonRequested)
        return thumbnail

    def _image_column(self, title: str, path: Path, thumbnail: QWidget) -> QLayout:
        """Put a preview below the name, which opens the file."""
        link = _ClickableLabel(
            title.format(name=path.name),
            tr("Klick: im Standardprogramm öffnen\n{name}").format(name=path.name),
            "link",
        )
        link.clicked.connect(lambda: open_in_default_app(self, path))
        column = QVBoxLayout()
        column.addWidget(link)
        column.addWidget(thumbnail)
        return column

    def _decision_column(self) -> QLayout:
        """Build the badge, the facts and the checkboxes."""
        is_crop = self.pair.is_crop
        badge = QLabel(tr("CROP (Ausschnitt)") if is_crop else "PORTRAIT / BLUR")
        badge.setObjectName("cropBadge" if is_crop else "lookBadge")
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status_label = QLabel(tr("prüfe…") if is_crop else tr("anderer Look – kein Ausschnitt"))
        self._status_label.setWordWrap(True)
        self._delete_crop = QCheckBox(tr("kleinere Version löschen"))
        self._keep_bigger = QCheckBox(tr("Original behalten"))
        self._keep_smaller = QCheckBox(tr("Bearbeitetes (Blur) behalten"))
        self.keep_all()
        column = QVBoxLayout()
        column.addWidget(badge)
        column.addWidget(QLabel(_facts(self.pair)))
        column.addWidget(self._status_label)
        column.addStretch(1)
        for checkbox in (self._delete_crop,) if is_crop else (self._keep_bigger, self._keep_smaller):
            column.addWidget(checkbox)
        return column

    # -- previews ------------------------------------------------------------ #

    def show_bigger(self, image: QImage | None) -> None:
        """Show the preview of the bigger image; its shape applies to both boxes."""
        self._bigger_image = image
        if image is None:
            self._bigger_thumb.setText(tr("kein Vorschaubild"))
        else:
            self._resize_thumbnails(image.size())
            self._bigger_thumb.setPixmap(draw_bigger(image, self._bigger_thumb.size()))
        self._draw_smaller()

    def show_smaller(self, image: QImage | None) -> None:
        """Show the preview of the smaller image."""
        self._smaller_image = image
        if image is None:
            self._smaller_thumb.setText(tr("kein Vorschaubild"))
        self._draw_smaller()

    def _resize_thumbnails(self, bigger: QSize) -> None:
        """Give both previews the shape of the bigger image."""
        box = comparison_box(bigger, _MAX_BOX)
        self._bigger_thumb.setFixedSize(box)
        self._smaller_thumb.setFixedSize(box)

    def _draw_smaller(self) -> None:
        """Draw the smaller image in the scale of the bigger one."""
        if self._smaller_image is not None:
            box = self._smaller_thumb.size()
            self._smaller_thumb.setPixmap(draw_smaller(self._smaller_image, self._bigger_image, self.pair, box))

    # -- decision ------------------------------------------------------------ #

    def show_containment(self, is_contained: bool, score: float) -> None:
        """Show whether the crop is proven to be part of the original, and preselect it if so."""
        if is_contained:
            text, color = tr("✓ vollständig im Original enthalten (NCC {ncc:.2f})"), Color.SUCCESS
        else:
            text, color = tr("⚠ nicht sicher enthalten (NCC {ncc:.2f}) – manuell prüfen"), Color.WARNING
        self._status_label.setText(text.format(ncc=score))
        self._status_label.setStyleSheet(f"color: {color};")
        self._delete_crop.setChecked(is_contained)

    def select_crop(self) -> None:
        """Choose a crop for deletion; other pairs stay as they are."""
        self._delete_crop.setChecked(self.pair.is_crop)

    def keep_all(self) -> None:
        """Delete nothing."""
        self._delete_crop.setChecked(False)
        self._keep_bigger.setChecked(True)
        self._keep_smaller.setChecked(True)

    def keep_only(self, path: Path) -> None:
        """Keep one of two different looks and choose the other for deletion."""
        self._keep_bigger.setChecked(path == self.pair.bigger_path)
        self._keep_smaller.setChecked(path == self.pair.smaller_path)

    def items_to_delete(self) -> list[MediaItem]:
        """Return the files the user does not want to keep."""
        items = []
        if not self._keep_bigger.isChecked():
            items.append(self.pair.bigger.item)
        if self._delete_crop.isChecked() or not self._keep_smaller.isChecked():
            items.append(self.pair.smaller.item)
        return items

    def finish(self) -> None:
        """Lock the row after a file was moved away."""
        self.keep_all()
        self.setEnabled(False)
        self._status_label.setText(tr("→ in Backup verschoben"))


def _facts(pair: PairCandidate) -> str:
    """Describe the sizes of both images and what deleting would free."""
    return "  ·  ".join(
        [
            *_dimensions("Orig", pair.bigger),
            *_dimensions("Edit", pair.smaller),
            tr("→ {size} löschbar").format(size=human_size(pair.smaller.item.size)),
        ]
    )


def _dimensions(name: str, result: AnalysisResult) -> list[str]:
    """Return width and height, or nothing when they are unknown."""
    return [f"{name} {result.width}×{result.height}"] if result.width and result.height else []
