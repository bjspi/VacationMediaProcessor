"""Cards above the table that count the files; a click shows only those files."""

from __future__ import annotations

from collections import Counter
from functools import partial

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ...core.i18n import tr
from ...core.models import MediaPlan
from ..common.colors import Color
from ..common.icons import Icon, icon_pixmap
from ..common.plan_display import human_size
from ..common.widgets import CardButton
from .file_groups import FileGroup, groups_of

_ICON_SIZE = 19


class OverviewCard(CardButton):
    """A number with an icon and a text."""

    def __init__(self, icon: Icon, color: Color, text: str) -> None:
        super().__init__()
        self.setObjectName("overviewCard")
        self.setCheckable(True)
        self.setAccessibleName(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        picture = QLabel()
        picture.setPixmap(icon_pixmap(icon, color, _ICON_SIZE, self.devicePixelRatioF()))
        self._number = QLabel("0")
        self._number.setObjectName("overviewNumber")
        self._text = QLabel(text)
        self._text.setObjectName("overviewText")
        texts = QVBoxLayout()
        texts.setSpacing(0)
        texts.addWidget(self._number)
        texts.addWidget(self._text)
        row = QHBoxLayout(self)
        row.setContentsMargins(11, 6, 8, 7)
        row.setSpacing(9)
        row.addWidget(picture)
        row.addLayout(texts, 1)

    def show_number(self, number: str) -> None:
        """Show another number."""
        self._number.setText(number)


class Overview(QWidget):
    """One card per group of files, of which at most one is chosen."""

    groupChosen = pyqtSignal(FileGroup)

    def __init__(self) -> None:
        super().__init__()
        self.chosen = FileGroup.ALL
        self._cards = {
            FileGroup.IMAGES: OverviewCard(Icon.IMAGE, Color.ACCENT, tr("Bilder")),
            FileGroup.VIDEOS: OverviewCard(Icon.VIDEO, Color.ACCENT, "Videos"),
            FileGroup.READY: OverviewCard(Icon.READY, Color.SUCCESS, tr("bereit")),
            FileGroup.REVIEW: OverviewCard(Icon.REVIEW, Color.WARNING, tr("bitte prüfen")),
            FileGroup.DONE: OverviewCard(Icon.DONE, Color.SUCCESS, tr("fertig")),
            FileGroup.WITHOUT_GPS: OverviewCard(Icon.GPS_MISSING, Color.ERROR, tr("ohne GPS")),
            FileGroup.ALL: OverviewCard(Icon.SIZE, Color.TEXT_MUTED, tr("gesamt")),
        }
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        for group, card in self._cards.items():
            card.setToolTip(tr("Klick: nur diese Dateien anzeigen, noch ein Klick: wieder alle"))
            card.clicked.connect(partial(self._toggle, group))
            row.addWidget(card, 1)
        self._cards[FileGroup.ALL].setToolTip(tr("Klick: alle Dateien anzeigen"))
        self.count([])

    def count(self, plans: list[MediaPlan]) -> None:
        """Count the files of every group and add up their sizes."""
        counts = Counter(group for plan in plans for group in groups_of(plan))
        for group, card in self._cards.items():
            card.show_number(f"{counts[group]}")
        self._cards[FileGroup.ALL].show_number(human_size(sum(plan.analysis.item.size for plan in plans)))
        has_finished_files = counts[FileGroup.DONE] > 0
        self._cards[FileGroup.DONE].setVisible(has_finished_files)
        if self.chosen == FileGroup.DONE and not has_finished_files:
            # Nobody could see or undo a choice whose card is hidden.
            self.choose(FileGroup.ALL)

    def choose(self, group: FileGroup) -> None:
        """Choose a group."""
        self.chosen = group
        for other, card in self._cards.items():
            card.setChecked(other == group and other != FileGroup.ALL)
        self.groupChosen.emit(group)

    def _toggle(self, group: FileGroup) -> None:
        """Choose the group of a clicked card; clicking it again shows all files."""
        self.choose(FileGroup.ALL if group == self.chosen else group)
