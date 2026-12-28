"""Input field for the pattern of file names, with an example of the result."""

from __future__ import annotations

from PyQt6.QtCore import QLocale, pyqtSignal
from PyQt6.QtWidgets import QComboBox, QLabel, QStyledItemDelegate, QVBoxLayout, QWidget

from ....core.i18n import tr
from ....naming import NAME_PATTERNS, NamePatternError, sample_stem
from ...common.colors import Color
from ...common.form_rows import option_row


class _SampleDelegate(QStyledItemDelegate):
    """Lists patterns as the names they produce."""

    def displayText(self, value: object, _locale: QLocale) -> str:
        """Return an example for a pattern."""
        return sample_stem(str(value))


class NamePatternField(QWidget):
    """Offers common patterns and accepts any other one that names files uniquely."""

    changed = pyqtSignal()

    def __init__(self, pattern: str) -> None:
        super().__init__()
        self._valid_pattern = pattern
        self._combo = QComboBox()
        self._combo.setAccessibleName(tr("Dateiname"))
        self._combo.setEditable(True)
        self._combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._combo.addItems(NAME_PATTERNS)
        self._combo.setItemDelegate(_SampleDelegate(self))
        self._combo.setCurrentText(pattern)
        self._combo.setMinimumContentsLength(1)
        self._combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._example = QLabel()
        self._example.setWordWrap(True)
        self._show_example(pattern)
        # Planning thousands of files again has to wait until the pattern is complete.
        self._combo.editTextChanged.connect(self._show_example)
        self._combo.activated.connect(self._commit)
        self._combo.lineEdit().editingFinished.connect(self._commit)
        info = tr(
            "<ul><li><code>%Y</code> Jahr, <code>%m</code> Monat, <code>%d</code> Tag</li>"
            "<li><code>%H</code> Stunde, <code>%M</code> Minute, <code>%S</code> Sekunde</li>"
            "<li><code>{camera}</code> Kameramodell, <code>{place}</code> Ort</li></ul>"
            "<p>Was eine Datei nicht hat, fällt samt Trennzeichen weg.</p>"
            "<p>Für <code>{place}</code> fragt die App die Koordinaten, auf etwa 100 m gerundet, bei OpenStreetMap ab.</p>"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        layout.addWidget(option_row(tr("Dateiname"), QWidget(), info))
        layout.addWidget(self._combo)
        layout.addWidget(self._example)

    def pattern(self) -> str:
        """Return the last usable pattern."""
        return self._valid_pattern

    def _show_example(self, pattern: str) -> None:
        """Show a name, or why there is none."""
        try:
            text, color = tr("Beispiel: {name}").format(name=f"{sample_stem(pattern)}.jpg"), Color.TEXT_MUTED
        except NamePatternError as exc:
            text, color = str(exc), Color.ERROR
        self._example.setText(text)
        self._example.setStyleSheet(f"color: {color.css}; font-size: 12px;")

    def _commit(self) -> None:
        """Use the pattern if it is another one that works."""
        pattern = self._combo.currentText().strip()
        try:
            sample_stem(pattern)
        except NamePatternError:
            return
        if pattern != self._valid_pattern:
            self._valid_pattern = pattern
            self.changed.emit()
