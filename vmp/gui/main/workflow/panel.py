"""The workflow settings in the sidebar."""

from __future__ import annotations

from functools import partial

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QFrame, QVBoxLayout

from ....core.i18n import tr
from ....core.models import AppSettings
from ...common.icons import Icon
from .image_options import ImageOptions
from .metadata_options import MetadataOptions
from .run_options import RunOptions
from .section import Section
from .video_options import VideoOptions


class WorkflowPanel(QFrame):
    """Shows the workflow settings and reports when plans or analyses are out of date.

    At most one section is open, so that the preview of the selected file stays in sight.
    """

    plans_outdated = pyqtSignal()
    analysis_outdated = pyqtSignal()

    def __init__(self, settings: AppSettings) -> None:
        super().__init__()
        self.setObjectName("sideSection")
        self.run = RunOptions(settings)
        self.images = ImageOptions(settings)
        self.videos = VideoOptions(settings)
        self.metadata = MetadataOptions(settings)
        self.metadata.analysis_changed.connect(self.analysis_outdated)
        self._sections = {
            self.run: Section(Icon.RUN, tr("Ablauf"), self.run),
            self.images: Section(Icon.IMAGE, tr("Bilder"), self.images),
            self.videos: Section(Icon.VIDEO, "Videos", self.videos),
            self.metadata: Section(Icon.TAG, tr("Metadaten und Namen"), self.metadata),
        }
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(0)
        for group, section in self._sections.items():
            section.header.clicked.connect(partial(self._close_others, section))
            layout.addWidget(section)
            group.changed.connect(self.plans_outdated)
            group.changed.connect(self._show_summaries)
        self._show_summaries()

    def _close_others(self, opened: Section) -> None:
        """Leave only the section open that was just clicked."""
        for section in self._sections.values():
            if section is not opened:
                section.header.setChecked(False)

    def take_over_view(self, previous: WorkflowPanel) -> None:
        """Open the section that is open in another panel."""
        for section, other in zip(self._sections.values(), previous._sections.values(), strict=True):
            section.header.setChecked(other.header.isChecked())

    def _show_summaries(self) -> None:
        """Show in every header what is set below it."""
        for group, section in self._sections.items():
            is_skipped = group in (self.images, self.videos) and not self.run.converts_media()
            section.header.show_summary(tr("In diesem Modus unverändert") if is_skipped else group.summary())

    def store(self, settings: AppSettings) -> None:
        """Write everything shown here into the settings."""
        for group in self._sections:
            group.store(settings)
