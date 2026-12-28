"""Options for the course of a run."""

from __future__ import annotations

from PyQt6.QtWidgets import QPushButton

from ....core.i18n import tr
from ....core.models import ApplyMode, AppSettings
from ...common.form_rows import choice_combo
from ...common.icons import Icon, set_label_icon
from .options import OptionGroup


class RunOptions(OptionGroup):
    """What a run may do at all, which files it covers and how it protects them."""

    def __init__(self, settings: AppSettings) -> None:
        super().__init__()
        self._add_mode_row(settings)
        self.recursive_check = self.add_switch(tr("Unterordner einbeziehen"), settings.recursive)
        self.backup_check = self.add_switch(
            tr("Originale vorher sichern"),
            not settings.skip_backup,
            tr("Kopiert jedes Original in den Backup-Ordner, bevor es ersetzt, verschoben oder gelöscht wird."),
        )
        self.stop_on_conflict_check = self.add_switch(
            tr("Bei ungelösten Dateien stoppen"),
            settings.metadata.stop_on_conflict,
            tr("Blockiert Apply, wenn Dateien mit ungelöster Zeitstempel-Situation gefunden werden."),
        )
        self.readback_check = self.add_switch(
            tr("EXIF vorher/nachher speichern"),
            settings.read_after_exif,
            tr(
                "Die finalen Dateien nach Apply erneut per ExifTool lesen und zwei gleich strukturierte JSONs "
                "für Links/Rechts-Diff schreiben."
            ),
        )
        self.readback_diff_button = QPushButton(tr("EXIF-Vergleich öffnen"))
        set_label_icon(self.readback_diff_button, Icon.TEXT_DIFF)
        self.readback_diff_button.setToolTip(tr("Before/After-JSON mit Textdiff öffnen"))
        self.readback_diff_button.setEnabled(False)
        self._layout.addWidget(self.readback_diff_button)

    def _add_mode_row(self, settings: AppSettings) -> None:
        """Add the choice of what a run may do at all."""
        self.apply_mode_combo = choice_combo(
            settings.metadata.apply_mode.value,
            (
                (tr("Komplett"), ApplyMode.FULL_NORMALIZE.value),
                (tr("Nur umbenennen"), ApplyMode.RENAME_ONLY.value),
                (tr("Nur Samsung aufräumen"), ApplyMode.SAMSUNG_CLEANUP.value),
                (tr("Samsung + GPS aufräumen"), ApplyMode.GPS_CLEANUP.value),
            ),
        )
        info = tr(
            "<p>Legt fest, was ein Lauf überhaupt tun darf:</p>"
            "<ul><li><b>Komplett:</b> Bilder und Videos konvertieren, Metadaten schreiben, umbenennen</li>"
            "<li><b>Nur umbenennen:</b> Der Inhalt der Dateien bleibt unverändert</li>"
            "<li><b>Nur Samsung aufräumen:</b> Samsung-Tags entfernen, nichts konvertieren</li>"
            "<li><b>Samsung + GPS aufräumen:</b> Samsung- und GPS-Tags bereinigen, nichts konvertieren</li></ul>"
        )
        self.add_choice(tr("Modus"), self.apply_mode_combo, info)

    def converts_media(self) -> bool:
        """Return whether the chosen mode creates new pictures and videos."""
        return self.apply_mode_combo.currentData() == ApplyMode.FULL_NORMALIZE.value

    def summary(self) -> str:
        """Name the mode and whether originals are safe."""
        backup = tr("mit Backup") if self.backup_check.isChecked() else tr("ohne Backup")
        return f"{self.apply_mode_combo.currentText()} · {backup}"

    def store(self, settings: AppSettings) -> None:
        """Store all options."""
        settings.recursive = self.recursive_check.isChecked()
        settings.skip_backup = not self.backup_check.isChecked()
        settings.read_after_exif = self.readback_check.isChecked()
        settings.metadata.apply_mode = ApplyMode(str(self.apply_mode_combo.currentData()))
        settings.metadata.stop_on_conflict = self.stop_on_conflict_check.isChecked()
