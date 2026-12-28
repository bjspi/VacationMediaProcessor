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
                "<p>Entfernt beim Schreiben typische Metadaten-Reste:</p>"
                "<ul><li><code>XMP-xmp:CreateDate</code></li>"
                "<li><code>XMP-xmp:ModifyDate</code></li>"
                "<li><code>XMP-xmp:MetadataDate</code></li>"
                "<li><code>XMP-photoshop:DateCreated</code></li>"
                "<li><code>GPS:GPSDateStamp</code></li>"
                "<li><code>GPS:GPSTimeStamp</code></li>"
                "<li>GPS-Daten ohne gültige Position</li>"
                "<li>bei Videos zusätzlich Trailer</li></ul>"
            ),
        )
        self.filesystem_dates_check = self.add_switch(
            tr("Dateidatum = Aufnahmezeit"),
            metadata.set_filesystem_dates,
            tr(
                "<p>Setzt das Dateidatum auf die lokale Aufnahmezeit, also dieselbe Uhrzeit wie im neuen Dateinamen:</p>"
                "<ul><li><code>FileCreateDate</code> und <code>FileModifyDate</code></li>"
                "<li><b>Windows:</b> Erstellt, Geändert und Letzter Zugriff</li>"
                "<li><b>macOS und Linux:</b> mindestens Änderung und Zugriff</li></ul>"
            ),
        )
        self.place_check = self.add_switch(
            tr("Ort und Land eintragen"),
            metadata.write_place,
            tr(
                "<p>Schreibt zu jeder GPS-Position auch den Namen des Ortes in die Datei, "
                "zum Beispiel für die Suche in Lightroom oder digiKam:</p>"
                "<ul><li><code>XMP-photoshop:City</code></li>"
                "<li><code>XMP-photoshop:State</code></li>"
                "<li><code>XMP-photoshop:Country</code></li>"
                "<li><code>XMP-iptcCore:CountryCode</code></li></ul>"
                "<p>Die Spalte „Ort“ zeigt vorher, was eingetragen wird. "
                "Ein Ort, der schon in der Datei steht, bleibt.</p>"
                "<p>Die Namen kommen von OpenStreetMap. Dafür wird die Position auf etwa 100 m gerundet "
                "und dorthin geschickt. Das dauert etwa eine Sekunde für jeden Ort, aber nur beim ersten Mal.</p>"
            ),
        )
        self.name_pattern = NamePatternField(metadata.rename_format)
        self.name_pattern.changed.connect(self.changed)
        self.add_widget(self.name_pattern)
        self.collision_subsec_check = self.add_switch(
            tr("Gleicher Name: Millisekunden"),
            metadata.rename_collision_use_subsec,
            tr(
                "<p>Ist der neue Name schon vergeben, behält die Datei ihren alten, "
                "wenn dessen Uhrzeit höchstens 5 Sekunden abweicht. Sonst wird der neue ergänzt:</p>"
                "<ul><li>um die Millisekunden, wenn das Bild sie enthält:<br><code>20260505_155603.450ms.jpg</code></li>"
                "<li>sonst um eine Nummer:<br><code>20260505_155603-2.jpg</code></li></ul>"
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
        if self.place_check.isChecked():
            parts.append(tr("Orte"))
        return " · ".join([*parts, f"±{self.tolerance_spin.text()}"])

    def store(self, settings: AppSettings) -> None:
        """Store all options."""
        metadata = settings.metadata
        metadata.cleanup_enabled = self.cleanup_check.isChecked()
        metadata.set_filesystem_dates = self.filesystem_dates_check.isChecked()
        metadata.write_place = self.place_check.isChecked()
        metadata.rename_format = self.name_pattern.pattern()
        metadata.rename_collision_use_subsec = self.collision_subsec_check.isChecked()
        metadata.sanity_tolerance_seconds = self.tolerance_spin.value()
        metadata.vacation_span_weeks = self.vacation_span_spin.value()
