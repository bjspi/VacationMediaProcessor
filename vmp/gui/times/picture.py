"""A large picture with its name, camera and capture time below it."""

from __future__ import annotations

from PyQt6.QtWidgets import QVBoxLayout, QWidget

from ...core.i18n import tr
from ...core.models import AnalysisResult, AppSettings
from ...metadata.camera import camera_model
from ...timestamps.correction import has_capture_time
from ..common.preview_pane import PreviewController, PreviewLabel
from ..common.widgets import ElidedLabel

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
_MIN_PREVIEW_HEIGHT = 90


class CapturedPicture(QWidget):
    """Shows one file, so that two of them side by side can be compared."""

    def __init__(self, settings: AppSettings) -> None:
        super().__init__()
        self._preview = PreviewLabel()
        self._preview.setMinimumHeight(_MIN_PREVIEW_HEIGHT)
        self._preview.setWordWrap(True)
        self._controller = PreviewController(self._preview, settings)
        self._name, self._details = ElidedLabel(), ElidedLabel()
        self._name.setObjectName("result")
        self._details.setObjectName("hint")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(self._preview, 1)
        layout.addSpacing(4)
        layout.addWidget(self._name)
        layout.addWidget(self._details)

    def show_file(self, result: AnalysisResult) -> None:
        """Show a file."""
        self._name.setText(result.item.path.name)
        self._details.setText(" · ".join(filter(None, (camera_model(result.metadata.tags), time_text(result)))))
        self._controller.request(result.item.path)

    def show_text(self, text: str) -> None:
        """Say something while there is no picture."""
        self._preview.show_text(text)

    def stop(self) -> None:
        """Close the file, as the dialog is about to go."""
        self._controller.wait_until_idle()


def time_text(result: AnalysisResult) -> str:
    """Return when a file was taken."""
    return f"{result.resolved.local_dt:{TIME_FORMAT}}" if has_capture_time(result) else tr("ohne Uhrzeit")
