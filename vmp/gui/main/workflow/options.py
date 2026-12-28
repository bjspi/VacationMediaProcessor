"""Shared base of the option groups in the workflow sidebar."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QComboBox, QLabel, QSpinBox, QVBoxLayout, QWidget

from ....core.models import AppSettings
from ...common.form_rows import option_row, setting_spinbox, stepper
from ...common.switch import Switch

STEPPER_WIDTH = 116
_COMBO_WIDTH = 150
_GROUP_INDENT = 14
_GROUP_GAP = 6


class OptionBlock(QWidget):
    """Options below each other: names at the left, controls at the right."""

    changed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(9)

    def add_switch(self, text: str, is_on: bool, info: str = "") -> Switch:
        """Add a switch."""
        switch = Switch(is_on)
        switch.toggled.connect(self.changed)
        self._layout.addWidget(option_row(text, switch, info))
        return switch

    def add_number(self, text: str, settings: object, name: str, suffix: str, info: str = "") -> QSpinBox:
        """Add the field of a number setting."""
        spinbox = setting_spinbox(settings, name, suffix)
        spinbox.valueChanged.connect(self.changed)
        field = stepper(spinbox)
        field.setFixedWidth(STEPPER_WIDTH)
        self._layout.addWidget(option_row(text, field, info))
        return spinbox

    def add_choice(self, text: str, combo: QComboBox, info: str = "") -> None:
        """Add a combo box."""
        combo.currentIndexChanged.connect(self.changed)
        combo.setFixedWidth(_COMBO_WIDTH)
        self._layout.addWidget(option_row(text, combo, info))

    def add_widget(self, widget: QWidget) -> None:
        """Add something that needs the full width."""
        self._layout.addWidget(widget)

    def add_group(self, title: str) -> OptionBlock:
        """Add options with a title, indented so that they visibly belong to it."""
        if self._layout.count():
            self._layout.addSpacing(_GROUP_GAP)
        title_label = QLabel(title)
        title_label.setObjectName("groupTitle")
        self._layout.addWidget(title_label)
        group = self.add_block()
        group.setContentsMargins(_GROUP_INDENT, 0, 0, 0)
        return group

    def add_block(self) -> OptionBlock:
        """Add options that can be disabled together."""
        block = OptionBlock()
        block.changed.connect(self.changed)
        self._layout.addWidget(block)
        return block


class OptionGroup(OptionBlock):
    """All options of a section, which show and store their part of the settings."""

    def summary(self) -> str:
        """Return the current input in a few words, shown even while the section is closed."""
        raise NotImplementedError

    def store(self, settings: AppSettings) -> None:
        """Write the current input into the settings."""
        raise NotImplementedError
