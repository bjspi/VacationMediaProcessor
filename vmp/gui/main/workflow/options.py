"""Shared base of the option groups in the workflow sidebar."""

from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QCheckBox, QFormLayout

from ....core.models import AppSettings
from ...common.form_rows import checkbox_with_info


class OptionGroup(QObject):
    """A few related controls that show and store their part of the settings."""

    changed = pyqtSignal()

    def __init__(self, form: QFormLayout) -> None:
        super().__init__(form)
        self._form = form

    def store(self, settings: AppSettings) -> None:
        """Write the current input into the settings."""
        raise NotImplementedError

    def _add_checkbox(self, text: str, checked: bool, info: str) -> QCheckBox:
        """Add a checkbox row with an info icon."""
        checkbox = self._checkbox(text, checked)
        self._form.addRow("", checkbox_with_info(checkbox, info))
        return checkbox

    def _checkbox(self, text: str, checked: bool) -> QCheckBox:
        """Create a checkbox that reports its changes."""
        checkbox = QCheckBox(text)
        checkbox.setChecked(checked)
        checkbox.toggled.connect(self.changed)
        return checkbox
