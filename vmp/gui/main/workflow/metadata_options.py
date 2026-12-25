"""Options for metadata, dates and names."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal

from ....core.i18n import tr
from ....core.models import AppSettings
from .name_pattern import NamePatternField
from .options import OptionGroup


class MetadataOptions(OptionGroup):
    """How timestamps are checked and what is written into the files and their names."""

    # The tolerance changes how timestamps are interpreted, not just what is planned.
    analysis_changed = pyqtSignal()

    def __init__(self, settings: AppSettings) -> None:
        super().__init__()
        metadata = settings.metadata
        self.cleanup_check = self.add_switch(
            tr("Überflüssige Tags entfernen"),
            metadata.cleanup_enabled,
            tr(
                "Entfernt beim Schreiben typische Metadaten-Reste: XMP-xmp:CreateDate, XMP-xmp:ModifyDate, "
                "XMP-xmp:MetadataDate, XMP-photoshop:DateCreated, GPS:GPSDateStamp, GPS:GPSTimeStamp und GPS-Daten "
                "ohne gültige Position; bei Videos zusätzlich Trailer."
            ),
        )
        self.filesystem_dates_check = self.add_switch(
            tr("Dateidatum = Aufnahmezeit"),
            metadata.set_filesystem_dates,
            tr(
                "Setzt FileCreateDate/FileModifyDate und die echten Dateisystem-Zeitstempel auf die lokale "
                "Aufnahmezeit. Die Uhrzeit entspricht der Local-Zeit, die auch für den Ziel-Dateinamen verwendet "
                "wird; unter Windows wird zusätzlich die Creation Time gesetzt, auf Unix-Systemen mindestens "
                "Modify/Access Time."
            ),
        )
        self.name_pattern = NamePatternField(metadata.rename_format)
        self.name_pattern.changed.connect(self.changed)
        self.add_widget(self.name_pattern)
        self.collision_subsec_check = self.add_switch(
            tr("Gleicher Name: Millisekunden"),
            metadata.rename_collision_use_subsec,
            tr(
                "Bei gleichem Zeitstempel-Dateinamen wird – sofern das Bild Millisekunden (Sub-Sekunden) enthält – "
                "ein Suffix wie .450ms verwendet (z.B. 20260505_155603.450ms.jpg) statt -2, -3 … "
                "Ohne Millisekunden bleibt der numerische Zähler."
            ),
        )
        self.tolerance_spin = self.add_number(
            tr("Zeit-Toleranz"),
            metadata,
            "sanity_tolerance_seconds",
            " s",
            tr("So weit dürfen die Zeitstempel einer Datei voneinander abweichen, bevor sie geprüft werden muss."),
        )
        self.tolerance_spin.valueChanged.connect(self.analysis_changed)
        self.vacation_span_spin = self.add_number(
            tr("Urlaub höchstens"),
            metadata,
            "vacation_span_weeks",
            tr(" Wochen"),
            tr("Nach dem Scan kommt ein Hinweis, wenn die Aufnahmen über einen längeren Zeitraum verteilt sind."),
        )

    def summary(self) -> str:
        """Name what is written and how strictly timestamps are checked."""
        parts = [tr("Tags aufräumen")] if self.cleanup_check.isChecked() else []
        if self.filesystem_dates_check.isChecked():
            parts.append(tr("Dateidatum"))
        return " · ".join([*parts, f"±{self.tolerance_spin.text()}"])

    def store(self, settings: AppSettings) -> None:
        """Store all options."""
        metadata = settings.metadata
        metadata.cleanup_enabled = self.cleanup_check.isChecked()
        metadata.set_filesystem_dates = self.filesystem_dates_check.isChecked()
        metadata.rename_format = self.name_pattern.pattern()
        metadata.rename_collision_use_subsec = self.collision_subsec_check.isChecked()
        metadata.sanity_tolerance_seconds = self.tolerance_spin.value()
        metadata.vacation_span_weeks = self.vacation_span_spin.value()
