"""Small builders for input fields, shared by the sidebar and the settings dialog."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QWidget,
)

from ...core.i18n import tr
from ...core.models import allowed_range
from .tooltips import rich_tooltip
from .widgets import ClickableLabel

_STEP_BUTTON_WIDTH = 26
_STEPPER_HEIGHT = 30
_INFO_SIZE = 17


def setting_spinbox(settings: object, name: str, suffix: str = "") -> QSpinBox:
    """Create the input field of a number setting; :func:`stepper` adds the buttons."""
    spinbox = QSpinBox()
    spinbox.setRange(*allowed_range(type(settings), name))
    spinbox.setValue(getattr(settings, name))
    spinbox.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
    spinbox.setAlignment(Qt.AlignmentFlag.AlignCenter)
    spinbox.setSuffix(suffix)
    return spinbox


def choice_combo(selected: str, choices: Iterable[tuple[str, str]]) -> QComboBox:
    """Build a combo box from (label, value) pairs; an unknown value selects the first."""
    combo = QComboBox()
    for label, value in choices:
        combo.addItem(label, value)
    combo.setCurrentIndex(max(combo.findData(selected), 0))
    return combo


def stepper(spinbox: QAbstractSpinBox) -> QWidget:
    """Put a number between a minus and a plus button, all in one frame."""
    frame = QFrame()
    frame.setObjectName("stepper")
    frame.setFixedHeight(_STEPPER_HEIGHT)
    layout = QHBoxLayout(frame)
    layout.setContentsMargins(1, 1, 1, 1)
    layout.setSpacing(0)
    layout.addWidget(_step_button("−", tr("Wert verringern"), spinbox.stepDown))
    layout.addWidget(spinbox, 1)
    layout.addWidget(_step_button("+", tr("Wert erhöhen"), spinbox.stepUp))
    return frame


def _step_button(sign: str, tooltip: str, clicked: Callable[[], None]) -> QPushButton:
    """Return a button that changes a number and repeats while it is held down."""
    button = QPushButton(sign)
    button.setObjectName("stepperButton")
    button.setFixedWidth(_STEP_BUTTON_WIDTH)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    button.setAutoRepeat(True)
    button.setToolTip(tooltip)
    button.clicked.connect(clicked)
    return button


def option_row(text: str, control: QWidget, info: str = "") -> QWidget:
    """Put a name at the left and its control at the right; the name explains itself on hover.

    The explanation may be formatted, see :func:`~vmp.gui.common.tooltips.rich_tooltip`.
    """
    name = ClickableLabel(text)
    name.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
    control.setAccessibleName(text)
    if isinstance(control, QCheckBox):
        name.clicked.connect(control.click)
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    layout.addWidget(name, 1)
    if info:
        tooltip = rich_tooltip(text, info)
        name.setToolTip(tooltip)
        layout.addWidget(_info_icon(tooltip))
    layout.addStretch(0)
    layout.addWidget(control)
    return row


def _info_icon(tooltip: str) -> QLabel:
    """Return the small "i" that explains an option on hover."""
    info = QLabel("i")
    info.setObjectName("infoButton")
    info.setAlignment(Qt.AlignmentFlag.AlignCenter)
    info.setFixedSize(_INFO_SIZE, _INFO_SIZE)
    info.setToolTip(tooltip)
    return info
