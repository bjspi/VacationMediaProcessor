"""FFmpeg/FFprobe wrappers: probing, audio strategy, and HEVC transcoding."""

from __future__ import annotations

import json
import re
import subprocess
import threading
from collections import deque
from collections.abc import Callable, Iterable
from math import isfinite
from pathlib import Path
from threading import Lock

from ..core.logging_config import get_logger
from ..core.models import AppSettings
from ..core.processes import (
    NO_WINDOW_CREATIONFLAGS,
    ExternalToolError,
    register_process,
    run_process,
    unregister_process,
)

LOGGER = get_logger(__name__)

# (seconds encoded so far, total seconds, speed such as "1.8x")
TranscodeProgress = Callable[[float, float, str], None]


# Per-file FFprobe cache. A single video is probed several times across a run
# (scan enrichment, apply duration precompute, audio-codec check, transcode
# progress); each probe spawns ffprobe and costs real time. Cache the parsed
# result keyed by (resolved path, mtime, size) so repeated probes of the same
# unchanged file are free, while any rewrite of the file (new mtime/size) misses
# the cache and re-probes automatically.
_PROBE_CACHE: dict[tuple[str, int, int], dict[str, object]] = {}

_PROBE_CACHE_LOCK = Lock()

# A long-lived GUI session keeps scanning new trees; bound the cache so stale
# entries (old mtimes, moved files) cannot accumulate ffprobe payloads forever.
_PROBE_CACHE_MAX_ENTRIES = 4096


def _probe_cache_key(path: Path) -> tuple[str, int, int] | None:
    """Return a cache key that changes whenever the file content changes."""
    try:
        stat = path.stat()
    except OSError:
        return None
    return (str(path), stat.st_mtime_ns, stat.st_size)


# Audio codecs that play back reliably inside an MP4 container, so a stream copy
# is safe. Anything else (PCM, FLAC, Vorbis, ...) muxes into MP4 without ffmpeg
# erroring but plays back broken/silently in QuickTime/browsers, so it must be
# re-encoded instead of copied.
MP4_COPY_SAFE_AUDIO_CODECS: frozenset[str] = frozenset({"aac", "ac3", "eac3", "mp3", "alac"})

_TRANSCODED_STREAM_TYPES: frozenset[str] = frozenset({"video", "audio", "subtitle"})

# The GPS track and motion sensors of a GoPro: the only data track FFmpeg can write to MP4.
_GOPRO_TELEMETRY_TAG = "gpmd"

_PIXEL_FORMAT_8_BIT = "yuv420p"
_PIXEL_FORMAT_10_BIT = "yuv420p10le"
_HIGH_BIT_DEPTH_SUFFIXES = ("10le", "12le")

_PROGRESS_TIME_RE = re.compile(r"out_time_us=(\d+)")
_PROGRESS_SPEED_RE = re.compile(r"speed=\s*([\d.]+x)")

# Keep only recent diagnostics, even for hours of FFmpeg status output.
_STDERR_TAIL_LINES = 100
_STDERR_TAIL_CHARS = 4000


def is_cover_art(stream: dict) -> bool:
    """Return True for an embedded still image, as DJI drones store next to the video."""
    disposition = stream.get("disposition")
    return isinstance(disposition, dict) and bool(disposition.get("attached_pic"))


def _is_carried_over(stream: dict) -> bool:
    """Return True for the kinds of tracks that belong into the encoded file."""
    return (
        stream.get("codec_type") in _TRANSCODED_STREAM_TYPES or stream.get("codec_tag_string") == _GOPRO_TELEMETRY_TAG
    )


def transcodable_streams(probe: dict[str, object]) -> list[dict]:
    """Return the video, audio, subtitle and GoPro telemetry streams a transcode carries over.

    Leaves out cover art and audio that FFmpeg has no decoder for (reported without a
    codec name), such as the extra spatial-audio track of recent iPhones. Both would
    abort the encode; the regular video and audio tracks are always kept.
    """
    streams = probe.get("streams")
    if not isinstance(streams, list):
        return []
    return [
        stream
        for stream in streams
        if isinstance(stream, dict)
        and _is_carried_over(stream)
        and not is_cover_art(stream)
        and (stream["codec_type"] != "audio" or stream.get("codec_name"))
    ]


def _audio_transcode_args(streams: list[dict], settings: AppSettings) -> list[str]:
    """Copy compatible tracks and encode only incompatible tracks as AAC."""
    bitrate = settings.videos.audio_bitrate
    if settings.videos.audio_codec != "copy":
        return ["-c:a", settings.videos.audio_codec, "-b:a", bitrate]
    codecs = [str(stream["codec_name"]).lower() for stream in streams if stream["codec_type"] == "audio"]
    if all(codec in MP4_COPY_SAFE_AUDIO_CODECS for codec in codecs):
        return ["-c:a", "copy"]
    args: list[str] = []
    for index, codec in enumerate(codecs):
        track = f"a:{index}" if len(codecs) > 1 else "a"
        if codec in MP4_COPY_SAFE_AUDIO_CODECS:
            args.extend([f"-c:{track}", "copy"])
        else:
            LOGGER.info("Encoding %s track %s as AAC", codec, index)
            args.extend([f"-c:{track}", "aac", f"-b:{track}", bitrate])
    return args


def video_duration(path: Path, settings: AppSettings) -> float:
    """Return a finite duration for progress, or zero when unavailable."""
    try:
        fmt = probe_video(path, settings).get("format")
        duration = float(fmt.get("duration", 0)) if isinstance(fmt, dict) else 0
    except (OSError, ExternalToolError, ValueError, TypeError):
        LOGGER.warning("Could not probe duration for progress: %s", path)
        return 0.0
    return duration if isfinite(duration) and duration > 0 else 0.0


def probe_video(path: Path, settings: AppSettings) -> dict[str, object]:
    """Read FFprobe stream metadata for a video file (cached per file state).

    The returned dict is treated as read-only by callers; it may be a shared
    cached instance, so do not mutate it in place.
    """
    key = _probe_cache_key(path)
    if key is not None:
        with _PROBE_CACHE_LOCK:
            cached = _PROBE_CACHE.get(key)
        if cached is not None:
            LOGGER.info("Using cached FFprobe metadata path=%s", path)
            return cached
    LOGGER.info("Probing video metadata path=%s", path)
    args = [
        settings.tools.ffprobe,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_streams",
        "-show_format",
        str(path),
    ]
    result = run_process(args)
    payload = dict(json.loads(result.stdout))
    if key is not None:
        with _PROBE_CACHE_LOCK:
            while len(_PROBE_CACHE) >= _PROBE_CACHE_MAX_ENTRIES:
                _PROBE_CACHE.pop(next(iter(_PROBE_CACHE)))
            _PROBE_CACHE[key] = payload
    return payload


def _pixel_format(streams: list[dict]) -> str:
    """Keep 10-bit (HDR) footage at 10 bit; everything else becomes plain 8-bit 4:2:0.

    An explicit format is always needed because x265 rejects sources with alpha.
    """
    high_bit_depth = any(
        str(stream.get("pix_fmt", "")).endswith(_HIGH_BIT_DEPTH_SUFFIXES)
        for stream in streams
        if stream["codec_type"] == "video"
    )
    return _PIXEL_FORMAT_10_BIT if high_bit_depth else _PIXEL_FORMAT_8_BIT


def _video_filter_graph(streams: list[dict], max_dimensions: tuple[int, int] | None, max_fps: int | None) -> str:
    """Combine scaling, frame-rate cap and pixel format so one encode does it all."""
    filters: list[str] = []
    if max_dimensions is not None:
        # FFmpeg auto-rotates phone video before filtering. Use the actual
        # displayed orientation, even when the stream dimensions are landscape.
        long_edge, short_edge = sorted(max_dimensions, reverse=True)
        filters.append(
            f"scale='min(iw,if(gte(iw,ih),{long_edge},{short_edge}))':"
            f"'min(ih,if(gte(iw,ih),{short_edge},{long_edge}))':"
            "force_original_aspect_ratio=decrease:force_divisible_by=2",
        )
    if max_fps is not None:
        filters.append(f"fps={max_fps}")
    filters.append(f"format={_pixel_format(streams)}")
    return ",".join(filters)


def transcode_video(
    source: Path,
    target: Path,
    crf: int,
    settings: AppSettings,
    max_dimensions: tuple[int, int] | None = None,
    progress_fn: TranscodeProgress | None = None,
    max_fps: int | None = None,
) -> None:
    """Transcode a video to HEVC/x265 MP4, reporting progress when a callback is given."""
    streams = transcodable_streams(probe_video(source, settings))
    if not any(stream["codec_type"] == "video" for stream in streams):
        raise ExternalToolError(f"FFprobe found no video stream in {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    args = [settings.tools.ffmpeg, "-hide_banner", "-nostdin", "-y", "-i", str(source)]
    for stream in streams:
        args.extend(["-map", f"0:{stream['index']}"])
    args.extend(["-c:v", settings.videos.encoder, "-preset", settings.videos.preset, "-crf", str(crf)])
    args.extend(["-tag:v", "hvc1"])
    args.extend(_audio_transcode_args(streams, settings))
    # FFmpeg has no codec name for telemetry and refuses to copy it unless told so.
    args.extend(["-c:s", "copy", "-c:d", "copy", "-copy_unknown"])
    # ExifTool copies the keys of phones afterwards. If FFmpeg wrote them too (use_metadata_tags), the
    # file would have two tables of keys, and players would mix up their values.
    args.extend(["-map_metadata", "0", "-movflags", "faststart"])
    args.extend(["-vf", _video_filter_graph(streams, max_dimensions, max_fps)])
    if progress_fn is None:
        run_process([*args, str(target)])
        return
    _run_with_progress([*args, "-progress", "pipe:1", str(target)], video_duration(source, settings), progress_fn)


def _run_with_progress(args: list[str], total_seconds: float, progress_fn: TranscodeProgress) -> None:
    """Run FFmpeg and translate its ``-progress`` output into callbacks."""
    command = subprocess.list2cmdline(args)
    LOGGER.info("FFmpeg command: %s", command)
    try:
        proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except OSError:
        LOGGER.exception("External process could not be started: %s", command)
        raise
    register_process(proc)
    assert proc.stdout is not None and proc.stderr is not None
    # A full stderr pipe would block FFmpeg, so drain it next to the progress output.
    stderr_lines: deque[str] = deque(maxlen=_STDERR_TAIL_LINES)
    stderr_thread = threading.Thread(target=stderr_lines.extend, args=(proc.stderr,), daemon=True)
    stderr_thread.start()
    try:
        _report_progress(proc.stdout, total_seconds, progress_fn)
        proc.wait()
    finally:
        # If the progress callback or the pipe read raised, ffmpeg would keep
        # encoding invisibly after unregistering — kill it before letting go.
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        unregister_process(proc)
    stderr_thread.join(timeout=5.0)
    stderr_tail = "".join(stderr_lines).strip()[-_STDERR_TAIL_CHARS:]
    LOGGER.info("External process finished with return code %s", proc.returncode)
    if stderr_tail:
        LOGGER.info("External process stderr: %s", stderr_tail)
    if proc.returncode != 0:
        LOGGER.error("External process failed (%s): %s", proc.returncode, command)
        raise ExternalToolError(f"Command failed ({proc.returncode}): {command}\n{stderr_tail}")


def _report_progress(lines: Iterable[str], total_seconds: float, progress_fn: TranscodeProgress) -> None:
    """Call ``progress_fn`` once per ``progress=`` block of FFmpeg's key=value output."""
    current_seconds = 0.0
    speed = ""
    for line in map(str.strip, lines):
        if match := _PROGRESS_TIME_RE.match(line):
            current_seconds = int(match.group(1)) / 1_000_000
        elif match := _PROGRESS_SPEED_RE.match(line):
            speed = match.group(1)
        elif line == "progress=end":
            progress_fn(total_seconds or current_seconds, total_seconds, speed)
        elif line == "progress=continue":
            progress_fn(current_seconds, total_seconds, speed)
