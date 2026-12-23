"""How a video is encoded: resolution class, quality and the optional limits."""

from __future__ import annotations

from enum import StrEnum

from .core.models import AnalysisResult, AppSettings, MediaKind

_FHD_LONG_EDGE = 1920
_FHD_SHORT_EDGE = 1080
_FPS_LIMIT = 30
# Probed frame rates of a real 30-fps clip can be off by rounding.
_FPS_TOLERANCE = 0.01


class VideoBucket(StrEnum):
    """Resolution class that selects the CRF of a transcode."""

    FHD = "FHD"
    QHD = "QHD"
    UHD = "4K"


def video_bucket(result: AnalysisResult, settings: AppSettings) -> VideoBucket:
    """Return the source video resolution bucket."""
    long_edge = max(result.width or 0, result.height or 0)
    if long_edge >= settings.videos.uhd_long_edge_threshold:
        return VideoBucket.UHD
    if long_edge >= settings.videos.qhd_long_edge_threshold:
        return VideoBucket.QHD
    return VideoBucket.FHD


def effective_video_bucket(result: AnalysisResult, settings: AppSettings) -> VideoBucket:
    """Return the bucket used for encoding settings after optional downscaling."""
    if video_downscale_target(result, settings) is not None:
        return VideoBucket.FHD
    return video_bucket(result, settings)


def video_bucket_label(result: AnalysisResult, settings: AppSettings) -> str:
    """Return a visible source/effective bucket label."""
    source_bucket = video_bucket(result, settings)
    effective_bucket = effective_video_bucket(result, settings)
    if source_bucket == effective_bucket:
        return source_bucket
    return f"{source_bucket} -> {effective_bucket}"


def crf_for_video(result: AnalysisResult, settings: AppSettings) -> int:
    """Return the configured CRF for a video analysis result."""
    crf_by_bucket = {
        VideoBucket.FHD: settings.videos.fhd_crf,
        VideoBucket.QHD: settings.videos.qhd_crf,
        VideoBucket.UHD: settings.videos.uhd_crf,
    }
    return crf_by_bucket[effective_video_bucket(result, settings)]


def video_downscale_target(result: AnalysisResult, settings: AppSettings) -> tuple[int, int] | None:
    """Return the maximum output size when Full HD limiting is enabled."""
    if not settings.videos.limit_to_fhd:
        return None
    if result.item.kind != MediaKind.VIDEO:
        return None
    width = result.width or 0
    height = result.height or 0
    if width <= 0 or height <= 0:
        return None
    if max(width, height) <= _FHD_LONG_EDGE and min(width, height) <= _FHD_SHORT_EDGE:
        return None
    return (_FHD_LONG_EDGE, _FHD_SHORT_EDGE) if width >= height else (_FHD_SHORT_EDGE, _FHD_LONG_EDGE)


def video_fps_limit(result: AnalysisResult, settings: AppSettings) -> int | None:
    """Return a 30-fps output cap only for source videos above that rate."""
    if not settings.videos.limit_to_30_fps:
        return None
    if result.item.kind != MediaKind.VIDEO or result.fps is None:
        return None
    return _FPS_LIMIT if result.fps > _FPS_LIMIT + _FPS_TOLERANCE else None
