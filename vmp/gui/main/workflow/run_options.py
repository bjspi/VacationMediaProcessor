"""Options of the run itself: mode, checks, backups, metadata and names."""

from __future__ import annotations

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import QCheckBox, QFormLayout, QPushButton, QStyle

from ....core.i18n import tr
from ....core.models import ApplyMode, AppSettings
from ...common.form_rows import (
    checkbox_with_info,
    choice_combo,
    label_info_row,
    labeled_field,
    setting_spinbox,
    side_by_side,
    stepper_row,
)
from .options import OptionGroup


class RunOptions(OptionGroup):
    """What a run may do and how it treats backups, timestamps and names."""

    # The tolerance changes how timestamps are interpreted, not just what is planned.
    analysis_changed = pyqtSignal()

    def __init__(self, form: QFormLayout, settings: AppSettings) -> None:
        super().__init__(form)
        self._add_mode_row(settings)
        self._add_check_row(settings)
        self.skip_backup_check = self._add_checkbox(
            tr("Backup überspringen"),
            settings.skip_backup,
            tr("Keine Sicherungskopie vor dem Ersetzen, Verschieben oder Löschen erstellen."),
        )
        self._add_readback_row(settings)
        self._add_metadata_rows(settings)

    def _add_mode_row(self, settings: AppSettings) -> None:
        """Add the choice of what a run may do at all."""
        self.apply_mode_combo = choice_combo(
            settings.metadata.apply_mode.value,
            (
                ("Full normalize", ApplyMode.FULL_NORMALIZE.value),
                ("Rename only", ApplyMode.RENAME_ONLY.value),
                ("Samsung cleanup only", ApplyMode.SAMSUNG_CLEANUP.value),
                ("Samsung + GPS cleanup", ApplyMode.GPS_CLEANUP.value),
            ),
        )
        self.apply_mode_combo.currentIndexChanged.connect(self.changed)
        info = tr(
            "Steuert, welche Arbeitsschritte der Lauf überhaupt ausführen darf:\n"
            "• Full normalize: Bild-/Video-Konvertierung, Metadaten-Schreiben und Rename\n"
            "• Rename only: nur Umbenennen, der Dateiinhalt bleibt unverändert\n"
            "• Samsung cleanup only: nur Samsung-spezifische Aufräumtags und keine Umwandlung\n"
            "• Samsung + GPS cleanup: Samsung- und GPS-Bereinigung, ebenfalls ohne Medien-Konvertierung"
        )
        self._form.addRow(label_info_row("Apply Mode", info), self.apply_mode_combo)

    def _add_check_row(self, settings: AppSettings) -> None:
        """Add the limits for deviating timestamps and unlikely capture dates."""
        metadata = settings.metadata
        self.tolerance_spin = setting_spinbox(metadata, "sanity_tolerance_seconds", " s")
        self.vacation_span_spin = setting_spinbox(metadata, "vacation_span_weeks", tr(" Wochen"))
        self.tolerance_spin.valueChanged.connect(self.analysis_changed)
        self.vacation_span_spin.valueChanged.connect(self.changed)
        info = tr("Steuert die Toleranz für Zeitstempel-Abweichungen und den Prüfzeitraum für geplante Aufnahmen.")
        self._form.addRow(
            label_info_row(tr("Metadaten-Checks"), info),
            side_by_side(
                labeled_field(tr("Toleranz"), stepper_row(self.tolerance_spin)),
                labeled_field(tr("Zeitraum"), stepper_row(self.vacation_span_spin)),
            ),
        )

    def _add_readback_row(self, settings: AppSettings) -> None:
        """Add the before/after export with a button that opens the last comparison."""
        self.readback_check = QCheckBox(tr("Before/After-EXIF JSON schreiben"))
        self.readback_check.setChecked(settings.read_after_exif)
        self.readback_diff_button = QPushButton()
        self.readback_diff_button.setObjectName("miniButton")
        style = self.readback_diff_button.style()
        self.readback_diff_button.setIcon(style.standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView))
        self.readback_diff_button.setIconSize(QSize(13, 13))
        self.readback_diff_button.setFixedSize(24, 20)
        self.readback_diff_button.setToolTip(tr("Before/After-JSON mit Textdiff öffnen"))
        self.readback_diff_button.setEnabled(False)
        info = tr(
            "Die finalen Dateien nach Apply erneut per ExifTool lesen und zwei gleich strukturierte JSONs "
            "für Links/Rechts-Diff schreiben."
        )
        row = checkbox_with_info(self.readback_check, info)
        row.layout().addWidget(self.readback_diff_button, 0, Qt.AlignmentFlag.AlignTop)
        self._form.addRow("", row)

    def _add_metadata_rows(self, settings: AppSettings) -> None:
        """Add cleanup, file dates, conflict handling and collision names."""
        metadata = settings.metadata
        self.cleanup_check = self._add_checkbox(
            tr("Junk-Tags entfernen"),
            metadata.cleanup_enabled,
            tr(
                "Entfernt beim Schreiben typische Metadaten-Reste: XMP-xmp:CreateDate, XMP-xmp:ModifyDate, "
                "XMP-photoshop:DateCreated, GPS:GPSDateStamp, GPS:GPSTimeStamp und GPS-Daten ohne gültige Position; "
                "bei Videos zusätzlich Trailer."
            ),
        )
        self.filesystem_dates_check = self._add_checkbox(
            tr("File Creation / Modify Dates auf Zieldatum setzen"),
            metadata.set_filesystem_dates,
            tr(
                "Setzt FileCreateDate/FileModifyDate und die echten Dateisystem-Zeitstempel auf die lokale "
                "Aufnahmezeit. Die Uhrzeit entspricht der Local-Zeit, die auch für den Ziel-Dateinamen verwendet "
                "wird; unter Windows wird zusätzlich die Creation Time gesetzt, auf Unix-Systemen mindestens "
                "Modify/Access Time."
            ),
        )
        self.stop_on_conflict_check = self._add_checkbox(
            tr("Apply bei ungelösten Dateien blockieren"),
            metadata.stop_on_conflict,
            tr("Blockiert Apply, wenn Dateien mit ungelöster Zeitstempel-Situation gefunden werden."),
        )
        self.collision_subsec_check = self._add_checkbox(
            tr("Namenskollision: Millisekunden statt -Zähler"),
            metadata.rename_collision_use_subsec,
            tr(
                "Bei gleichem Zeitstempel-Dateinamen wird – sofern das Bild Millisekunden (Sub-Sekunden) enthält – "
                "ein Suffix wie .450ms verwendet (z.B. 20260505_155603.450ms.jpg) statt -2, -3 … "
                "Ohne Millisekunden bleibt der numerische Zähler."
            ),
        )

    def store(self, settings: AppSettings) -> None:
        """Store all run options."""
        settings.skip_backup = self.skip_backup_check.isChecked()
        settings.read_after_exif = self.readback_check.isChecked()
        metadata = settings.metadata
        metadata.apply_mode = ApplyMode(str(self.apply_mode_combo.currentData()))
        metadata.sanity_tolerance_seconds = self.tolerance_spin.value()
        metadata.vacation_span_weeks = self.vacation_span_spin.value()
        metadata.cleanup_enabled = self.cleanup_check.isChecked()
        metadata.set_filesystem_dates = self.filesystem_dates_check.isChecked()
        metadata.stop_on_conflict = self.stop_on_conflict_check.isChecked()
        metadata.rename_collision_use_subsec = self.collision_subsec_check.isChecked()
