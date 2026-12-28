"""Video options of the workflow sidebar."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QComboBox, QGridLayout, QLabel, QSpinBox

from ....core.i18n import tr
from ....core.models import AppSettings, VideoSettings
from ...common.form_rows import choice_combo, setting_spinbox, stepper
from .options import OptionGroup

_THRESHOLD_STEP = 100
_AUDIO_BITRATES = ("96k", "128k", "160k", "192k", "256k", "320k")


class VideoOptions(OptionGroup):
    """Quality per resolution class, size/frame rate limits and audio."""

    def __init__(self, settings: AppSettings) -> None:
        super().__init__()
        videos = settings.videos
        self._add_quality_table(videos)
        self.limit_fhd_check = self.add_switch(
            tr("Auf Full HD verkleinern"),
            videos.limit_to_fhd,
            tr(
                "Videos über Full HD werden beim Apply zusätzlich heruntergerechnet, "
                "ohne das Seitenverhältnis zu verändern."
            ),
        )
        self.limit_fps_check = self.add_switch(
            tr("Auf 30 Bilder/s begrenzen"),
            videos.limit_to_30_fps,
            tr(
                "Videos über 30 fps werden im selben FFmpeg-Lauf auf 30 fps reduziert; "
                "niedrigere Frameraten werden nicht hochgerechnet."
            ),
        )
        self._add_audio_rows(videos)

    def _add_quality_table(self, videos: VideoSettings) -> None:
        """Add a row per resolution class: from which size it applies, and its quality."""
        self.fhd_spin = self._number(videos, "fhd_crf")
        self.qhd_spin = self._number(videos, "qhd_crf")
        self.uhd_spin = self._number(videos, "uhd_crf")
        self.qhd_threshold_spin = self._number(videos, "qhd_long_edge_threshold", " px")
        self.uhd_threshold_spin = self._number(videos, "uhd_long_edge_threshold", " px")
        for spinbox in (self.qhd_threshold_spin, self.uhd_threshold_spin):
            spinbox.setSingleStep(_THRESHOLD_STEP)
        self.qhd_threshold_spin.valueChanged.connect(self._keep_uhd_above_qhd)
        self._keep_uhd_above_qhd(self.qhd_threshold_spin.value())

        table = QGridLayout()
        table.setHorizontalSpacing(8)
        table.setVerticalSpacing(6)
        table.setColumnStretch(1, 1)
        table.setColumnStretch(2, 1)
        table.addWidget(_title(tr("ab längster Kante")), 0, 1)
        table.addWidget(_title(tr("CRF (kleiner = besser)")), 0, 2)
        rows = (
            ("Full HD", None, self.fhd_spin),
            ("QHD", self.qhd_threshold_spin, self.qhd_spin),
            ("4K", self.uhd_threshold_spin, self.uhd_spin),
        )
        for row, (name, threshold, quality) in enumerate(rows, start=1):
            table.addWidget(QLabel(name), row, 0)
            if threshold is not None:
                table.addWidget(stepper(threshold), row, 1)
            table.addWidget(stepper(quality), row, 2)
        self._layout.addLayout(table)

    def _keep_uhd_above_qhd(self, qhd_threshold: int) -> None:
        """Let 4K start above QHD; Qt raises the 4K value along with its minimum."""
        self.uhd_threshold_spin.setMinimum(qhd_threshold + 1)

    def _number(self, videos: VideoSettings, name: str, suffix: str = "") -> QSpinBox:
        """Create a number field that reports its changes."""
        spinbox = setting_spinbox(videos, name, suffix)
        spinbox.valueChanged.connect(self.changed)
        return spinbox

    def _add_audio_rows(self, videos: VideoSettings) -> None:
        """Add codec and bitrate; a copied track has no bitrate to choose."""
        self.audio_codec_combo = choice_combo(
            videos.audio_codec, (("AAC", "aac"), ("AC3", "ac3"), (tr("Original behalten"), "copy"))
        )
        self.audio_bitrate_combo: QComboBox = choice_combo(
            videos.audio_bitrate, tuple((bitrate, bitrate) for bitrate in _AUDIO_BITRATES)
        )
        self.add_choice(
            "Audio",
            self.audio_codec_combo,
            tr(
                "<p>Format der Tonspur beim Konvertieren:</p>"
                "<ul><li><b>AAC:</b> effizient und sehr breit kompatibel</li>"
                "<li><b>AC3:</b> vor allem für 5.1-Ton am Fernseher</li>"
                "<li><b>Original behalten:</b> kopiert die Tonspur unverändert</li></ul>"
            ),
        )
        bitrate_block = self.add_block()
        bitrate_block.add_choice(tr("Audio-Bitrate"), self.audio_bitrate_combo)
        bitrate_block.setEnabled(self._encodes_audio())
        self.audio_codec_combo.currentIndexChanged.connect(lambda: bitrate_block.setEnabled(self._encodes_audio()))

    def _encodes_audio(self) -> bool:
        """Return whether the audio track gets a new codec."""
        return self.audio_codec_combo.currentData() != "copy"

    def summary(self) -> str:
        """Name codec, quality per resolution class, and audio."""
        qualities = "/".join(str(spinbox.value()) for spinbox in (self.fhd_spin, self.qhd_spin, self.uhd_spin))
        audio = tr("Audio original")
        if self._encodes_audio():
            audio = f"{self.audio_codec_combo.currentText()} {self.audio_bitrate_combo.currentText()}"
        return f"x265 · CRF {qualities} · {audio}"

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


def _title(text: str) -> QLabel:
    """Return a column title of the quality table."""
    label = QLabel(text)
    label.setObjectName("fieldLabel")
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return label
