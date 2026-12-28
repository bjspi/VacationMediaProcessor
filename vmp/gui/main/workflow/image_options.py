"""Image options of the workflow sidebar."""

from __future__ import annotations

from ....core.i18n import tr
from ....core.models import AppSettings
from .options import OptionGroup


class ImageOptions(OptionGroup):
    """HEIC/PNG conversion, JPEG quality and the JPG Fix options."""

    def __init__(self, settings: AppSettings) -> None:
        super().__init__()
        self._add_general_group(settings)
        self._add_heif_group(settings)
        self._add_jpg_fix_group(settings)

    def _add_general_group(self, settings: AppSettings) -> None:
        """Add the quality of all pictures and the conversion of PNG files."""
        images = settings.images
        group = self.add_group(tr("Allgemein"))
        self.quality_spin = group.add_number(tr("JPG-Qualität"), images, "jpeg_quality", " %")
        self.convert_png_check = group.add_switch(
            tr("PNG zu JPG konvertieren"),
            images.png_to_jpg,
            tr(
                "<p><b>An:</b> Im Modus „Komplett“ werden PNG-Dateien zu JPG.</p>"
                "<p><b>Aus:</b> Sie bleiben PNG, werden aber bei Bedarf umbenannt und normalisiert.</p>"
            ),
        )

    def _add_heif_group(self, settings: AppSettings) -> None:
        """Add the conversion of iPhone photos; the details only matter while it is on."""
        images = settings.images
        group = self.add_group("HEIC / HEIF")
        self.convert_heif_check = group.add_switch(
            tr("Zu JPG konvertieren"),
            images.heic_heif_to_jpg,
            tr("Im Modus „Komplett“ werden HEIC- und HEIF-Dateien zu JPG."),
        )
        details = group.add_block()
        self.heif_quality_spin = details.add_number(tr("JPG-Qualität"), images, "heic_heif_jpeg_quality", " %")
        self.keep_depth_heic_check = details.add_switch(
            tr("Mit Tiefendaten: HEIC behalten"),
            images.skip_depth_heic_conversion,
            tr(
                "<p>HEIC-Dateien mit bearbeitbarer Tiefenkarte (Porträtmodus) werden <b>nicht</b> zu JPG, "
                "damit die Tiefendaten erhalten bleiben.</p>"
                "<p>Umbenannt und normalisiert werden sie trotzdem.</p>"
            ),
        )
        self.embed_depth_check = details.add_switch(
            tr("Tiefendaten ins JPG übernehmen"),
            images.preserve_depth_as_gdepth,
            tr(
                "Wird eine HEIC-Datei mit Tiefenkarte doch zu JPG, kommt die Karte als Google-Tiefenkarte "
                "(<code>XMP-GDepth</code>) ins JPG und bleibt so nutzbar."
            ),
        )
        details.setEnabled(images.heic_heif_to_jpg)
        self.convert_heif_check.toggled.connect(details.setEnabled)

    def _add_jpg_fix_group(self, settings: AppSettings) -> None:
        """Add what the button "JPG Fix" does."""
        images = settings.images
        group = self.add_group(tr("Für den Knopf „JPG Fix“"))
        self.rotate_check = group.add_switch(tr("Nach EXIF drehen"), images.jpeg_rotate_by_exif)
        self.thumbnail_check = group.add_switch(tr("EXIF-Thumbnail neu bauen"), images.jpeg_rebuild_exif_thumbnail)

    def summary(self) -> str:
        """Name the conversions and their quality."""
        sources = ["JPG"]
        if self.convert_heif_check.isChecked():
            sources.insert(0, "HEIC")
        if self.convert_png_check.isChecked():
            sources.append("PNG")
        return f"{', '.join(sources)} → JPG · {self.quality_spin.value()} %"

    def store(self, settings: AppSettings) -> None:
        """Store all image options."""
        images = settings.images
        images.heic_heif_to_jpg = self.convert_heif_check.isChecked()
        images.skip_depth_heic_conversion = self.keep_depth_heic_check.isChecked()
        images.preserve_depth_as_gdepth = self.embed_depth_check.isChecked()
        images.png_to_jpg = self.convert_png_check.isChecked()
        images.jpeg_quality = self.quality_spin.value()
        images.heic_heif_jpeg_quality = self.heif_quality_spin.value()
        images.jpeg_rotate_by_exif = self.rotate_check.isChecked()
        images.jpeg_rebuild_exif_thumbnail = self.thumbnail_check.isChecked()
