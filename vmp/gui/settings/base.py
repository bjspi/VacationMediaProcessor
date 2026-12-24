"""What all tabs of the settings dialog have in common."""

from __future__ import annotations

from typing import NamedTuple

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from ...core.i18n import tr
from ...core.models import AppSettings

SMALL_BUTTON_WIDTH = 34
_SMALL_ICON_SIZE = QSize(16, 16)


class Problem(NamedTuple):
    """Why a tab cannot be saved, as message box title and text."""

    title: str
    message: str


class SettingsTab(QWidget):
    """A titled form with a short explanation at the top."""

    def __init__(self, title: str, hint: str) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        section = QFrame()
        section.setObjectName("sideSection")
        section_layout = QVBoxLayout(section)
        section_layout.setContentsMargins(14, 12, 14, 14)
        section_layout.setSpacing(10)
        title_label = QLabel(title)
        title_label.setObjectName("sectionTitle")
        self.form = QFormLayout()
        self.form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        self.form.setFormAlignment(Qt.AlignmentFlag.AlignTop)
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        self.form.setHorizontalSpacing(12)
        self.form.setVerticalSpacing(9)
        section_layout.addWidget(title_label)
        section_layout.addLayout(self.form)
        layout.addWidget(section)
        layout.addStretch(1)

        hint_label = QLabel(hint)
        hint_label.setObjectName("sectionHint")
        hint_label.setWordWrap(True)
        self.form.addRow("", hint_label)

    def problem(self) -> Problem | None:
        """Return why the current input cannot be saved, if anything is wrong."""
        return None

    def store(self, settings: AppSettings) -> None:
        """Write the current input into the settings."""
        raise NotImplementedError

    def _add_path_row(self, label: str, value: str, *extra_buttons: QPushButton) -> QLineEdit:
        """Add a field for an executable with a browse button."""
        edit = QLineEdit(value)
        browse_button = QPushButton()
        browse_button.setObjectName("miniButton")
        browse_button.setFixedWidth(SMALL_BUTTON_WIDTH)
        browse_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon))
        browse_button.setIconSize(_SMALL_ICON_SIZE)
        browse_button.clicked.connect(lambda: self._browse(edit, label))
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(edit, 1)
        for button in (browse_button, *extra_buttons):
            layout.addWidget(button)
        self.form.addRow(label, row)
        return edit

    def _browse(self, edit: QLineEdit, display_name: str) -> None:
        """Let the user pick a tool executable."""
        selected, _ = QFileDialog.getOpenFileName(
            self,
            tr("{name} wählen").format(name=display_name),
            edit.text(),
            tr("Executables (*.exe);;Alle Dateien (*)"),
        )
        if selected:
            edit.setText(selected)
