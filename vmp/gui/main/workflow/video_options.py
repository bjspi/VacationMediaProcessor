"""Video transcoding options of the workflow sidebar."""

from __future__ import annotations

from PyQt6.QtWidgets import QComboBox, QFormLayout, QSpinBox

from ....core.i18n import tr
from ....core.models import AppSettings, VideoSettings
from ...common.form_rows import choice_combo, label_info_row, labeled_field, setting_spinbox, side_by_side, stepper_row
from .options import OptionGroup

_THRESHOLD_STEP = 100
_AUDIO_BITRATES = ("96k", "128k", "160k", "192k", "256k", "320k")


class VideoOptions(OptionGroup):
    """Quality per resolution class, size/frame rate limits and audio."""

    def __init__(self, form: QFormLayout, settings: AppSettings) -> None:
        super().__init__(form)
        videos = settings.videos
        self._add_quality_rows(videos)
        self.limit_fhd_check = self._add_checkbox(
            tr("Video auf Full HD begrenzen"),
            videos.limit_to_fhd,
            tr(
                "Videos über Full HD werden beim Apply zusätzlich heruntergerechnet, "
                "ohne das Seitenverhältnis zu verändern."
            ),
        )
        self.limit_fps_check = self._add_checkbox(
            tr("Video auf maximal 30 FPS begrenzen"),
            videos.limit_to_30_fps,
            tr(
                "Videos über 30 fps werden im selben FFmpeg-Lauf auf 30 fps reduziert; "
                "niedrigere Frameraten werden nicht hochgerechnet."
            ),
        )
        self._add_audio_row(videos)

    def _add_quality_rows(self, videos: VideoSettings) -> None:
        """Add the CRF values and the resolutions from which they apply."""
        self.fhd_spin = self._stepper(videos, "fhd_crf", " CRF")
        self.qhd_spin = self._stepper(videos, "qhd_crf", " CRF")
        self.uhd_spin = self._stepper(videos, "uhd_crf", " CRF")
        self.qhd_threshold_spin = self._stepper(videos, "qhd_long_edge_threshold", " px")
        self.uhd_threshold_spin = self._stepper(videos, "uhd_long_edge_threshold", " px")
        self.qhd_threshold_spin.setToolTip(tr("Ab dieser längsten Kante nutzt der Plan den QHD-CRF."))
        self.uhd_threshold_spin.setToolTip(tr("Ab dieser längsten Kante nutzt der Plan den 4K-CRF."))
        for spinbox in (self.qhd_threshold_spin, self.uhd_threshold_spin):
            spinbox.setSingleStep(_THRESHOLD_STEP)
        self.qhd_threshold_spin.valueChanged.connect(self._keep_uhd_above_qhd)
        self._keep_uhd_above_qhd(self.qhd_threshold_spin.value())

        info = tr(
            "Die CRF-Werte und Bucket-Grenzen steuern, welche Video-Kompression bei welcher Auflösung verwendet wird."
        )
        self._form.addRow(
            label_info_row(tr("Video CRF und Resolution Buckets"), info),
            side_by_side(
                labeled_field("FHD", stepper_row(self.fhd_spin)),
                labeled_field("QHD", stepper_row(self.qhd_spin)),
                labeled_field("4K", stepper_row(self.uhd_spin)),
            ),
        )
        self._form.addRow(
            "",
            side_by_side(
                labeled_field(tr("QHD ab"), stepper_row(self.qhd_threshold_spin)),
                labeled_field(tr("4K ab"), stepper_row(self.uhd_threshold_spin)),
            ),
        )

    def _keep_uhd_above_qhd(self, qhd_threshold: int) -> None:
        """Let 4K start above QHD; Qt raises the 4K value along with its minimum."""
        self.uhd_threshold_spin.setMinimum(qhd_threshold + 1)

    def _stepper(self, videos: VideoSettings, name: str, suffix: str) -> QSpinBox:
        """Create a number field that reports its changes."""
        spinbox = setting_spinbox(videos, name, suffix)
        spinbox.valueChanged.connect(self.changed)
        return spinbox

    def _add_audio_row(self, videos: VideoSettings) -> None:
        """Add codec and bitrate; a copied track has no bitrate to choose."""
        self.audio_codec_combo = choice_combo(
            videos.audio_codec, (("AAC", "aac"), ("AC3", "ac3"), (tr("Original behalten"), "copy"))
        )
        self.audio_codec_combo.setToolTip(
            tr(
                "Audio-Codec der Tonspur beim Transcode. AAC ist effizient und sehr breit kompatibel; "
                "AC3 ist v. a. für 5.1/TV interessant; 'Original behalten' kopiert die Tonspur unverändert."
            )
        )
        self.audio_bitrate_combo: QComboBox = choice_combo(
            videos.audio_bitrate, tuple((bitrate, bitrate) for bitrate in _AUDIO_BITRATES)
        )
        self.audio_bitrate_combo.setToolTip(tr("Audio-Bitrate, wenn die Tonspur neu kodiert wird."))
        for combo in (self.audio_codec_combo, self.audio_bitrate_combo):
            combo.currentIndexChanged.connect(self.changed)
        self.audio_codec_combo.currentIndexChanged.connect(self._update_bitrate_state)
        self._update_bitrate_state()
        self._form.addRow(
            "",
            side_by_side(
                labeled_field(tr("Audio-Codec"), self.audio_codec_combo),
                labeled_field("Bitrate", self.audio_bitrate_combo),
            ),
        )

    def _update_bitrate_state(self) -> None:
        """Disable the bitrate while the audio track is kept as-is."""
        self.audio_bitrate_combo.setEnabled(self.audio_codec_combo.currentData() != "copy")

    def store(self, settings: AppSettings) -> None:
        """Store all video options."""
        videos = settings.videos
        videos.fhd_crf = self.fhd_spin.value()
        videos.qhd_crf = self.qhd_spin.value()
        videos.uhd_crf = self.uhd_spin.value()
        videos.qhd_long_edge_threshold = self.qhd_threshold_spin.value()
        videos.uhd_long_edge_threshold = self.uhd_threshold_spin.value()
        videos.limit_to_fhd = self.limit_fhd_check.isChecked()
        videos.limit_to_30_fps = self.limit_fps_check.isChecked()
        videos.audio_codec = str(self.audio_codec_combo.currentData())
        videos.audio_bitrate = str(self.audio_bitrate_combo.currentData())
