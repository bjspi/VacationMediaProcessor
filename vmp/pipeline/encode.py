"""Image conversion and video transcoding of one planned item."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from pathlib import Path

from ..core.logging_config import get_logger
from ..core.models import ActionKind, AppSettings, MediaPlan, Phase
from ..tools import convert_image, transcode_video
from ..tools.video import TranscodeProgress
from ..video_rules import crf_for_video, effective_video_bucket, video_downscale_target, video_fps_limit
from .shared import PipelineError, ProgressCallback, VideoNotSmallerError, emit

LOGGER = get_logger(__name__)

_BYTES_PER_MB = 1024 * 1024


def encode_media(
    plan: MediaPlan,
    target: Path,
    settings: AppSettings,
    progress: TranscodeProgress | None = None,
) -> bool:
    """Write a converted copy to ``target``; returns False when the plan needs no conversion."""
    source = plan.analysis.item.path
    actions = {action.kind for action in plan.actions if action.enabled}
    if ActionKind.IMAGE_CONVERT in actions:
        convert_image(source, target, settings)
    elif ActionKind.VIDEO_TRANSCODE in actions:
        _transcode(plan, target, settings, progress)
    else:
        LOGGER.info("No conversion needed: %s", source)
        return False
    if not target.exists():
        raise PipelineError(f"The converter did not create the expected file: {target}")
    if ActionKind.VIDEO_TRANSCODE in actions:
        _require_worthwhile_size(source, target, settings)
    LOGGER.info("Output created target=%s size=%s", target, target.stat().st_size)
    return True


def _transcode(plan: MediaPlan, target: Path, settings: AppSettings, progress: TranscodeProgress | None) -> None:
    """Encode a video with the quality settings of its resolution bucket."""
    source = plan.analysis.item.path
    crf = crf_for_video(plan.analysis, settings)
    max_dimensions = video_downscale_target(plan.analysis, settings)
    max_fps = video_fps_limit(plan.analysis, settings)
    LOGGER.info(
        "Transcoding video=%s bucket=%s max_dimensions=%s max_fps=%s crf=%s preset=%s audio=%s %s",
        source.name,
        effective_video_bucket(plan.analysis, settings),
        max_dimensions,
        max_fps,
        crf,
        settings.videos.preset,
        settings.videos.audio_codec,
        settings.videos.audio_bitrate,
    )
    transcode_video(source, target, crf, settings, max_dimensions, progress, max_fps=max_fps)


def _require_worthwhile_size(source: Path, target: Path, settings: AppSettings) -> None:
    """Reject an encode that got larger, unless the settings accept that."""
    source_size = source.stat().st_size
    accepts_any_size = (
        settings.videos.replace_if_larger or source_size < settings.videos.always_replace_below_mb * _BYTES_PER_MB
    )
    if not accepts_any_size and target.stat().st_size > source_size:
        raise VideoNotSmallerError("Encoded video is larger than the source; original kept.")


@dataclass(slots=True)
class VideoRunProgress:
    """Overall progress and ETA of serial transcodes, with constant memory per update."""

    callback: ProgressCallback
    durations: list[float]
    _speed_sum: float = 0.0
    _speed_samples: int = 0

    def reporter(self, index: int, name: str) -> TranscodeProgress:
        """Return the progress callback for the clip at ``index`` (zero-based)."""
        total = sum(self.durations)
        completed = sum(self.durations[:index])

        def report(current_seconds: float, clip_seconds: float, speed: str) -> None:
            fraction = min(1.0, max(0.0, current_seconds / clip_seconds)) if clip_seconds > 0 else 0.0
            self._add_speed(speed)
            if total > 0:
                elapsed = completed + fraction * clip_seconds
                overall = min(1.0, elapsed / total)
                eta = self._eta(total - elapsed)
            else:
                overall = (index + fraction) / len(self.durations)
                eta = ""
            speed_text = f" @ {speed}" if speed else ""
            message = f"Video {index + 1}/{len(self.durations)}: {name} {int(fraction * 100)}%{speed_text}{eta}"
            emit(self.callback, Phase.VIDEO_TRANSCODE, int(overall * 100), 100, message)

        return report

    def _add_speed(self, speed: str) -> None:
        """Record FFmpeg's encode speed such as "1.7x"; it reports "N/A" at the start."""
        try:
            rate = float(speed.removesuffix("x"))
        except ValueError:
            return
        if isfinite(rate) and rate > 0:
            self._speed_sum += rate
            self._speed_samples += 1

    def _eta(self, remaining_seconds: float) -> str:
        """Return the remaining time at the average speed so far."""
        if not self._speed_samples:
            return ""
        average_speed = self._speed_sum / self._speed_samples
        minutes, seconds = divmod(int(max(0.0, remaining_seconds) / average_speed), 60)
        hours, minutes = divmod(minutes, 60)
        prefix = f"{hours}h " if hours else ""
        return f" — ETA {prefix}{minutes}m {seconds}s"
