"""Small form-row builders shared by the sidebar and the settings dialog."""

from __future__ import annotations

from collections.abc import Iterable
from html import escape

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...core.i18n import tr
from ...core.models import allowed_range

# Total width of a styled QCheckBox indicator (14px box + 1px border each side).
CHECKBOX_INDICATOR_WIDTH = 16


def rich_tooltip(title: str, lines: list[str]) -> str:
    """Build a richer HTML tooltip for cleaner hover presentation."""
    parts: list[str] = []
    for line in lines:
        for chunk in str(line).splitlines():
            parts.append(f"<div style='margin-top:4px;'>{escape(chunk)}</div>")
    body = "".join(parts)
    return (
        "<div style='font-family:Segoe UI; font-size:10pt; '>"
        f"<div style='font-weight:700; margin-bottom:4px;'>{escape(title)}</div>"
        f"{body}"
        "</div>"
    )


def setting_spinbox(settings: object, name: str, suffix: str = "") -> QSpinBox:
    """Create the input field of a number setting; :func:`stepper_row` adds the buttons."""
    spinbox = QSpinBox()
    spinbox.setRange(*allowed_range(type(settings), name))
    spinbox.setValue(getattr(settings, name))
    spinbox.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
    spinbox.setSuffix(suffix)
    spinbox.setMinimumHeight(26)
    return spinbox


def choice_combo(selected: str, choices: Iterable[tuple[str, str]]) -> QComboBox:
    """Build a combo box from (label, value) pairs; an unknown value selects the first."""
    combo = QComboBox()
    for label, value in choices:
        combo.addItem(label, value)
    combo.setCurrentIndex(max(combo.findData(selected), 0))
    return combo


def collapsible_section(title: str) -> tuple[QFrame, QFormLayout]:
    """Create a titled, collapsible sidebar section."""
    section = QFrame()
    section.setObjectName("sideSection")
    layout = QVBoxLayout(section)
    layout.setContentsMargins(10, 9, 10, 10)
    layout.setSpacing(6)
    toggle = QPushButton(f"▾  {title}")
    toggle.setObjectName("sectionToggle")
    toggle.setCheckable(True)
    toggle.setChecked(True)
    toggle.setCursor(Qt.CursorShape.PointingHandCursor)
    form_container = QWidget()
    form = QFormLayout(form_container)
    form.setContentsMargins(0, 0, 0, 0)
    form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
    form.setFormAlignment(Qt.AlignmentFlag.AlignTop)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
    form.setHorizontalSpacing(12)
    form.setVerticalSpacing(6)

    def _on_toggled(checked: bool) -> None:
        form_container.setVisible(checked)
        toggle.setText(("▾  " if checked else "▸  ") + title)

    toggle.toggled.connect(_on_toggled)
    layout.addWidget(toggle)
    layout.addWidget(form_container)
    return section, form


def stepper_row(spinbox: QSpinBox) -> QWidget:
    """Build a compact spinbox row with explicit minus/plus buttons."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    minus_button = QPushButton("-")
    plus_button = QPushButton("+")
    for button in (minus_button, plus_button):
        button.setObjectName("stepperButton")
        button.setFixedSize(26, 28)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    minus_button.setToolTip(tr("Wert verringern"))
    plus_button.setToolTip(tr("Wert erhöhen"))
    minus_button.clicked.connect(spinbox.stepDown)
    plus_button.clicked.connect(spinbox.stepUp)
    layout.addWidget(spinbox, 1)
    layout.addWidget(minus_button)
    layout.addWidget(plus_button)
    return row


def labeled_field(label: str, field: QWidget) -> QWidget:
    """Put a small label above a field."""
    container = QWidget()
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(2)
    label_widget = QLabel(label)
    label_widget.setObjectName("fieldLabel")
    layout.addWidget(label_widget)
    layout.addWidget(field, 1)
    return container


def side_by_side(*fields: QWidget) -> QWidget:
    """Lay out fields in one row with equal widths."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    for field in fields:
        layout.addWidget(field, 1)
    return row


def checkbox_pair_row(check_a: QCheckBox, check_b: QCheckBox) -> QWidget:
    """Build a row with two checkboxes side by side."""
    return side_by_side(wrapping_checkbox(check_a), wrapping_checkbox(check_b))


def _info_icon(title: str, tooltip: str) -> QLabel:
    """Return the small "i" that explains an option on hover."""
    info = QLabel("i")
    info.setObjectName("infoButton")
    info.setAlignment(Qt.AlignmentFlag.AlignCenter)
    info.setFixedSize(18, 18)
    info.setToolTip(rich_tooltip(title, [tooltip]))
    return info


class _CheckLabel(QLabel):
    """Text of a checkbox that is a widget of its own but still toggles it."""

    def __init__(self, checkbox: QCheckBox) -> None:
        super().__init__(checkbox.text())
        self.setObjectName("checkLabel")
        self._checkbox = checkbox

    def mousePressEvent(self, _event: QMouseEvent) -> None:
        """Behave like a click on the box; a disabled one ignores it."""
        self._checkbox.click()


def _detach_label(checkbox: QCheckBox) -> QLabel:
    """Move the text of a checkbox into a label of its own that still toggles it.

    A textless QCheckBox keeps its indicator-to-text spacing (6px) as trailing width, so
    it is pinned to the indicator width; the gap then matches a plain QCheckBox exactly.
    """
    label = _CheckLabel(checkbox)
    checkbox.setText("")
    checkbox.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    checkbox.setFixedWidth(CHECKBOX_INDICATOR_WIDTH)
    return label


def label_info_row(label_text: str, tooltip: str) -> QWidget:
    """Build a compact label with an inline info icon."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    label = QLabel(label_text)
    label.setObjectName("fieldLabel")
    layout.addWidget(label)
    layout.addWidget(_info_icon(label_text, tooltip))
    layout.addStretch(1)
    return row


def wrapping_checkbox(checkbox: QCheckBox) -> QWidget:
    """Wrap a checkbox so its label can break onto multiple lines.

    A plain ``QCheckBox`` reports its full one-line text width as its minimum size,
    which would force the whole sidebar wider than needed.
    """
    label = _detach_label(checkbox)
    label.setWordWrap(True)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    container = QWidget()
    layout = QHBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    layout.addWidget(checkbox, 0, Qt.AlignmentFlag.AlignTop)
    layout.addWidget(label, 1)
    return container


def checkbox_with_info(checkbox: QCheckBox, tooltip: str) -> QWidget:
    """Build a checkbox row whose info icon sits directly after the label text."""
    title = checkbox.text()
    label = _detach_label(checkbox)
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    layout.addWidget(checkbox, 0, Qt.AlignmentFlag.AlignTop)
    layout.addWidget(label, 0, Qt.AlignmentFlag.AlignVCenter)
    layout.addWidget(_info_icon(title, tooltip), 0, Qt.AlignmentFlag.AlignVCenter)
    layout.addStretch(1)
    return row
