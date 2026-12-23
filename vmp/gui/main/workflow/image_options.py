"""Image conversion options of the workflow sidebar."""

from __future__ import annotations

from PyQt6.QtWidgets import QFormLayout

from ....core.i18n import tr
from ....core.models import AppSettings
from ...common.form_rows import checkbox_pair_row, labeled_field, setting_spinbox, side_by_side, stepper_row
from .options import OptionGroup


class ImageOptions(OptionGroup):
    """HEIC/PNG conversion, JPEG quality and the JPG Fix options."""

    def __init__(self, form: QFormLayout, settings: AppSettings) -> None:
        super().__init__(form)
        images = settings.images
        self.convert_heif_check = self._add_checkbox(
            tr("HEIC/HEIF zu JPG konvertieren"),
            images.heic_heif_to_jpg,
            tr("Nur wenn aktiv, werden HEIC- und HEIF-Quellen beim Full-Normalize-Lauf nach JPG konvertiert."),
        )
        self.keep_depth_heic_check = self._add_checkbox(
            tr("HEIC mit Tiefendaten (Depthmap) behalten"),
            images.skip_depth_heic_conversion,
            tr(
                "HEIC/HEIF mit editierbarer Tiefen-/Portrait-Map (Depthmap) werden NICHT nach JPG geflattet, "
                "sondern bleiben HEIC (weiterhin umbenannt/normalisiert), damit die Tiefendaten erhalten bleiben."
            ),
        )
        self.embed_depth_check = self._add_checkbox(
            tr("Tiefe beim Konvertieren als GDepth ins JPG einbetten"),
            images.preserve_depth_as_gdepth,
            tr(
                "Wird eine Tiefen-HEIC doch nach JPG konvertiert, wird die Tiefen-Map als Google-GDepth (XMP) "
                "ins JPG eingebettet und bleibt so weiterverwendbar."
            ),
        )
        self.convert_png_check = self._add_checkbox(
            tr("PNGs auch zu JPG konvertieren"),
            images.png_to_jpg,
            tr(
                "Nur wenn aktiv, werden PNG-Quellen beim Full-Normalize-Lauf nach JPG konvertiert. "
                "Sonst bleiben PNGs im PNG-Format (werden aber ggf. weiter normalisiert/umbenannt)."
            ),
        )
        self.quality_spin = setting_spinbox(images, "jpeg_quality", "%")
        self.heif_quality_spin = setting_spinbox(images, "heic_heif_jpeg_quality", "%")
        heif_quality_field = labeled_field("HEIC/HEIF -> JPGli", stepper_row(self.heif_quality_spin))
        form.addRow("", side_by_side(labeled_field("JPEGli", stepper_row(self.quality_spin)), heif_quality_field))
        for spinbox in (self.quality_spin, self.heif_quality_spin):
            spinbox.valueChanged.connect(self.changed)
        heif_quality_field.setEnabled(images.heic_heif_to_jpg)
        self.convert_heif_check.toggled.connect(heif_quality_field.setEnabled)

        self.rotate_check = self._checkbox(tr("JPG: nach EXIF drehen"), images.jpeg_rotate_by_exif)
        self.thumbnail_check = self._checkbox(tr("JPG: EXIF-Thumbnail rebuild"), images.jpeg_rebuild_exif_thumbnail)
        form.addRow("JPEG", checkbox_pair_row(self.rotate_check, self.thumbnail_check))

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
