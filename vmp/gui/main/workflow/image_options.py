"""Image options of the workflow sidebar."""

from __future__ import annotations

from ....core.i18n import tr
from ....core.models import AppSettings
from .options import OptionGroup


class ImageOptions(OptionGroup):
    """HEIC/PNG conversion, JPEG quality and the JPG Fix options."""

    def __init__(self, settings: AppSettings) -> None:
        super().__init__()
        images = settings.images
        self.quality_spin = self.add_number(tr("JPG-Qualität"), images, "jpeg_quality", " %")
        self.convert_png_check = self.add_switch(
            tr("PNG zu JPG konvertieren"),
            images.png_to_jpg,
            tr(
                "Nur wenn aktiv, werden PNG-Quellen beim Full-Normalize-Lauf nach JPG konvertiert. "
                "Sonst bleiben PNGs im PNG-Format (werden aber ggf. weiter normalisiert/umbenannt)."
            ),
        )
        self._add_heif_rows(settings)
        self.add_heading(tr("Für den Knopf „JPG Fix“"))
        self.rotate_check = self.add_switch(tr("Nach EXIF drehen"), images.jpeg_rotate_by_exif)
        self.thumbnail_check = self.add_switch(tr("EXIF-Thumbnail neu bauen"), images.jpeg_rebuild_exif_thumbnail)

    def _add_heif_rows(self, settings: AppSettings) -> None:
        """Add the conversion of iPhone photos; the details only matter while it is on."""
        images = settings.images
        self.add_heading("HEIC / HEIF")
        self.convert_heif_check = self.add_switch(
            tr("Zu JPG konvertieren"),
            images.heic_heif_to_jpg,
            tr("Nur wenn aktiv, werden HEIC- und HEIF-Quellen beim Full-Normalize-Lauf nach JPG konvertiert."),
        )
        details = self.add_block()
        self.heif_quality_spin = details.add_number(tr("JPG-Qualität"), images, "heic_heif_jpeg_quality", " %")
        self.keep_depth_heic_check = details.add_switch(
            tr("Mit Tiefendaten: HEIC behalten"),
            images.skip_depth_heic_conversion,
            tr(
                "HEIC/HEIF mit editierbarer Tiefen-/Portrait-Map (Depthmap) werden NICHT nach JPG geflattet, "
                "sondern bleiben HEIC (weiterhin umbenannt/normalisiert), damit die Tiefendaten erhalten bleiben."
            ),
        )
        self.embed_depth_check = details.add_switch(
            tr("Tiefendaten ins JPG übernehmen"),
            images.preserve_depth_as_gdepth,
            tr(
                "Wird eine Tiefen-HEIC doch nach JPG konvertiert, wird die Tiefen-Map als Google-GDepth (XMP) "
                "ins JPG eingebettet und bleibt so weiterverwendbar."
            ),
        )
        details.setEnabled(images.heic_heif_to_jpg)
        self.convert_heif_check.toggled.connect(details.setEnabled)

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
