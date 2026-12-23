"""The collapsible workflow section of the sidebar."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QCheckBox, QVBoxLayout, QWidget

from ....core.i18n import tr
from ....core.models import AppSettings
from ...common.form_rows import collapsible_section
from .image_options import ImageOptions
from .run_options import RunOptions
from .video_options import VideoOptions


class WorkflowPanel(QWidget):
    """Shows the workflow settings and reports when plans or analyses are out of date."""

    plans_outdated = pyqtSignal()
    analysis_outdated = pyqtSignal()

    def __init__(self, settings: AppSettings) -> None:
        super().__init__()
        section, form = collapsible_section("Workflow")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(section)

        self.recursive_check = QCheckBox(tr("Unterordner einbeziehen"))
        self.recursive_check.setChecked(settings.recursive)
        form.addRow("", self.recursive_check)
        self.images = ImageOptions(form, settings)
        self.videos = VideoOptions(form, settings)
        self.run = RunOptions(form, settings)
        for group in (self.images, self.videos, self.run):
            group.changed.connect(self.plans_outdated)
        self.run.analysis_changed.connect(self.analysis_outdated)

    def store(self, settings: AppSettings) -> None:
        """Write everything shown here into the settings."""
        settings.recursive = self.recursive_check.isChecked()
        for group in (self.images, self.videos, self.run):
            group.store(settings)
