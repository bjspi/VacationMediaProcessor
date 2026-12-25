"""Bottom row of the lasso dialog: where the selection goes."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QWidget

from ...core.i18n import tr
from ...naming import sanitize_name
from ..common.file_transfer import parent_directory

_SMALL_BUTTON_WIDTH = 34


class DestinationBar(QWidget):
    """Chooses folder and name; a name typed by the user is never replaced by a suggestion."""

    transferRequested = pyqtSignal()
    cancelRequested = pyqtSignal()

    def __init__(self, default_root: Path | None, load_target_after_move: bool) -> None:
        super().__init__()
        self._is_name_typed = False
        self._folder_edit = QLineEdit(str(default_root) if default_root is not None else "")
        browse_button = QPushButton("…")
        browse_button.setFixedWidth(_SMALL_BUTTON_WIDTH)
        browse_button.clicked.connect(self._browse)
        up_button = QPushButton("↑")
        up_button.setFixedWidth(_SMALL_BUTTON_WIDTH)
        up_button.setToolTip(tr("Zielverzeichnis eine Ebene höher setzen"))
        up_button.clicked.connect(self._go_up)
        self._name_edit = QLineEdit()
        self._name_edit.setPlaceholderText(tr("z. B. Mallorca 2024"))
        self._name_edit.textEdited.connect(self._name_typed)
        self.copy_check = QCheckBox(tr("Kopieren statt verschieben"))
        self.load_target_check = QCheckBox(tr("Nach Verschieben Zielordner laden"))
        self.load_target_check.setChecked(load_target_after_move)
        self._transfer_button = QPushButton(tr("Verschieben"))
        self._transfer_button.setObjectName("primaryButton")
        self._transfer_button.clicked.connect(self.transferRequested)
        self._cancel_button = QPushButton(tr("Abbrechen"))
        self._cancel_button.clicked.connect(self.cancelRequested)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(QLabel(tr("Ziel:")))
        layout.addWidget(self._folder_edit, 2)
        layout.addWidget(browse_button)
        layout.addWidget(up_button)
        layout.addWidget(QLabel(tr("Ordner:")))
        layout.addWidget(self._name_edit, 1)
        layout.addWidget(self.copy_check)
        layout.addWidget(self.load_target_check)
        layout.addStretch(1)
        layout.addWidget(self._transfer_button)
        layout.addWidget(self._cancel_button)

    def target_folder(self) -> Path | None:
        """Return the complete destination, or None while folder or name is missing."""
        folder = self._folder_edit.text().strip()
        name = sanitize_name(self._name_edit.text().strip())
        return Path(folder) / name if folder and name else None

    def suggest_name(self, name: str) -> None:
        """Fill in a name unless the user typed one."""
        if not self._is_name_typed:
            self._name_edit.setText(name)

    def reset_name(self) -> None:
        """Start over with an empty name for the next trip."""
        self._is_name_typed = False
        self._name_edit.clear()

    def set_busy(self, busy: bool) -> None:
        """Block the buttons during a transfer."""
        self._transfer_button.setEnabled(not busy)
        self._cancel_button.setEnabled(not busy)

    def _name_typed(self) -> None:
        """Remember that the name is the user's own."""
        self._is_name_typed = True

    def _browse(self) -> None:
        """Pick the destination folder."""
        chosen = QFileDialog.getExistingDirectory(self, tr("Zielverzeichnis wählen"), self._folder_edit.text())
        if chosen:
            self._folder_edit.setText(chosen)

    def _go_up(self) -> None:
        """Move the destination one level up."""
        folder = self._folder_edit.text().strip()
        if folder:
            self._folder_edit.setText(str(parent_directory(Path(folder))))
