"""ExifTool metadata reading and per-file analysis.

:mod:`vmp.metadata.gps` reads coordinates and :mod:`vmp.metadata.writing` builds the
write/cleanup tag plans; timestamps are resolved in :mod:`vmp.timestamps`.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.i18n import tr
from ..core.logging_config import get_logger
from ..core.models import (
    FILENAME_SOURCE,
    AnalysisResult,
    MediaItem,
    MediaKind,
    MetadataSettings,
    PlanStatus,
    RawMetadata,
    ResolvedTimestamp,
)
from ..core.processes import run_exiftool
from ..timestamps.evidence import gather_evidence
from ..timestamps.note import has_note
from ..timestamps.parsing import format_exif_datetime, format_offset, has_any_tag, parse_filename_datetime
from ..timestamps.resolution import resolve_timestamp
from ..timestamps.sanity import evaluate_sanity, filename_matches_resolved_utc
from .gps import gps_coordinates, has_gps
from .place import OLD_PLACE_TAGS
from .writing import metadata_write_tags

__all__ = [
    "analyze_item",
    "carry_over_probe_fields",
    "gps_coordinates",
    "has_exif_datetime_values",
    "has_gps",
    "metadata_write_tags",
    "missing_exif_suggestion",
    "read_metadata_batch",
]

LOGGER = get_logger(__name__)


READ_ARGS: tuple[str, ...] = (
    "-j",
    "-a",
    "-G1",
    "-s",
    "-time:all",
    "-File:all",
    "-EXIF:all",
    "-Composite:all",
    "-QuickTime:all",
    "-Keys:all",
    "-ItemList:all",
    "-XMP:all",
    "-MakerNotes:all",
    "-GPS:all",
    "-Samsung:all",
    *(f"-{tag}" for tag in OLD_PLACE_TAGS),
)

_LOGGED_STDERR_CHARS = 2000

# Only the picture track has a frame rate; its track number differs between devices.
_VIDEO_TRACK_RE = re.compile(r"^Track(\d+):VideoFrameRate$")


def read_metadata_batch(items: list[MediaItem], exiftool: str) -> dict[Path, RawMetadata]:
    """Read ExifTool JSON metadata for a batch of media items.

    A single unreadable/corrupt file in a batch must not abort the whole scan, so a
    failing exit code is only logged and whatever JSON arrived is used. Files missing
    from it degrade to a SKIP result upstream.
    """
    if not items:
        return {}
    result = run_exiftool([exiftool, *READ_ARGS, *(str(item.path) for item in items)], check=False)
    if result.returncode != 0:
        LOGGER.warning(
            "ExifTool batch of %s file(s) exited with code %s; parsing partial output. stderr=%s",
            len(items),
            result.returncode,
            result.stderr.strip()[:_LOGGED_STDERR_CHARS],
        )
    records: dict[Path, RawMetadata] = {}
    for entry in _parse_exiftool_json(result.stdout):
        source = str(entry.get("SourceFile", ""))
        if source:
            records[Path(source)] = RawMetadata(source_file=source, tags=entry)
    return records


def _parse_exiftool_json(stdout: str) -> list[dict[str, Any]]:
    """Return ExifTool's per-file objects, or nothing when it crashed before writing JSON."""
    if not stdout.strip():
        return []
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError:
        LOGGER.warning("ExifTool produced unparseable JSON; treating the batch as no-metadata.")
        return []
    return [entry for entry in payload if isinstance(entry, dict)] if isinstance(payload, list) else []


def analyze_item(item: MediaItem, raw: RawMetadata, settings: MetadataSettings) -> AnalysisResult:
    """Build an analysis result from raw metadata and user settings."""
    tolerance = settings.sanity_tolerance_seconds
    evidence = gather_evidence(raw, item.kind, tolerance)
    resolved = resolve_timestamp(item, raw, tolerance, evidence)
    status, sanity_warnings = evaluate_sanity(resolved, raw, item.kind, tolerance, evidence)
    warnings = [*resolved.warnings, *sanity_warnings]
    was_processed = has_note(raw.tags, item.kind)
    if was_processed:
        status = PlanStatus.DONE
    result = AnalysisResult(
        item=item,
        metadata=raw,
        resolved=resolved,
        status=status,
        warnings=warnings,
        notices=_notices(resolved, raw, tolerance),
        has_depth=_detect_depth(raw.tags),
        was_processed=was_processed,
    )
    _read_picture_format(result)
    return result


def _notices(resolved: ResolvedTimestamp, raw: RawMetadata, tolerance_seconds: int) -> list[str]:
    """Explain dates that are right but may surprise the user."""
    notices: list[str] = []
    if resolved.offset is not None and filename_matches_resolved_utc(resolved, raw, tolerance_seconds):
        notices.append(
            tr("Dateiname entspricht UTC; für die lokale Zielzeit wird der Offset {offset} angewendet.").format(
                offset=format_offset(resolved.offset)
            )
        )
    if resolved.recording_end is not None:
        notices.append(_recording_end_notice(resolved, resolved.recording_end))
    return notices


def _recording_end_notice(resolved: ResolvedTimestamp, end: datetime) -> str:
    """Explain to a layperson why the date in a video is not its capture time."""
    if FILENAME_SOURCE in resolved.local_sources:
        origin = tr("Der Beginn steht im Dateinamen, und die Videolänge bestätigt ihn.")
    else:
        origin = tr("Der Beginn ist aus dem Ende und der Videolänge berechnet.")
    explanation = tr(
        "In diesem Video ist nur gespeichert, wann die Aufnahme endete ({end}), nicht wann sie begann ({start}). "
        "Manche Handys, zum Beispiel von Samsung, machen das so. {origin} "
        "Als Aufnahmezeit zählt der Beginn, wie bei Fotos der Moment des Auslösens."
    )
    return explanation.format(end=f"{end:%H:%M:%S}", start=f"{resolved.local_dt:%H:%M:%S}", origin=origin)


def _read_picture_format(result: AnalysisResult) -> None:
    """Take size, codec and frame rate from the tags; FFprobe fills in what is missing."""
    tags = result.metadata.tags
    if result.item.kind == MediaKind.IMAGE:
        result.width = _positive_int(tags, "File:ImageWidth")
        result.height = _positive_int(tags, "File:ImageHeight")
        return
    track_numbers = [int(match.group(1)) for match in map(_VIDEO_TRACK_RE.match, tags) if match]
    if not track_numbers:
        return
    track = f"Track{min(track_numbers)}"
    result.width = _positive_int(tags, f"{track}:SourceImageWidth")
    result.height = _positive_int(tags, f"{track}:SourceImageHeight")
    result.fps = _positive_number(tags, f"{track}:VideoFrameRate")
    result.codec = str(tags.get(f"{track}:CompressorID", "")).strip() or None


def _positive_number(tags: dict[str, Any], key: str) -> float | None:
    """Return a tag as a positive number, or None when it is missing or unusable."""
    try:
        number = float(tags[key])
    except (KeyError, TypeError, ValueError):
        return None
    return number if number > 0 else None


def _positive_int(tags: dict[str, Any], key: str) -> int | None:
    """Return a tag as a positive integer, or None when it is missing or unusable."""
    number = _positive_number(tags, key)
    return int(number) if number is not None else None


def carry_over_probe_fields(refreshed: AnalysisResult, previous: AnalysisResult) -> AnalysisResult:
    """Preserve FFprobe-derived fields across a pure ExifTool re-analysis.

    :func:`analyze_item` only ever sees ExifTool tags. Where those lack the size, codec
    or frame rate, the scan asked FFprobe. Re-analysing an item (after a settings change
    or a standalone metadata write) without carrying them over would silently reset the
    resolution bucket to FHD, apply the wrong CRF, and drop both the Full-HD downscale
    and the 30-FPS cap for that video.
    """
    refreshed.width = refreshed.width if refreshed.width is not None else previous.width
    refreshed.height = refreshed.height if refreshed.height is not None else previous.height
    refreshed.codec = refreshed.codec if refreshed.codec is not None else previous.codec
    refreshed.fps = refreshed.fps if refreshed.fps is not None else previous.fps
    refreshed.has_depth = refreshed.has_depth or previous.has_depth
    refreshed.place = refreshed.place if refreshed.place is not None else previous.place
    return refreshed


def _detect_depth(tags: dict[str, Any]) -> bool:
    """Return True when the file carries an editable depth map / portrait blur.

    Detected cheaply from the ExifTool tags already read during the scan (no
    extra file decode). iPhone portrait shots expose ``XMP-depthData``/
    ``XMP-depthBlurEffect`` groups; Samsung portrait JPEGs expose
    ``Samsung:DepthMapData``.
    """
    for key in tags:
        if key.startswith(("XMP-depthData:", "XMP-depthBlurEffect:")):
            return True
        if key == "Samsung:DepthMapData" or key.endswith(":DepthMapData"):
            return True
    return False


def has_exif_datetime_values(metadata: RawMetadata) -> bool:
    """Return True if raw metadata contains core EXIF capture dates."""
    return has_any_tag(
        metadata.tags,
        "Composite:SubSecDateTimeOriginal",
        "ExifIFD:DateTimeOriginal",
        "EXIF:DateTimeOriginal",
        "ExifIFD:CreateDate",
        "EXIF:CreateDate",
    )


def missing_exif_suggestion(result: AnalysisResult) -> str:
    """Return a human-readable suggestion for a file without EXIF dates."""
    filename_dt = parse_filename_datetime(result.item.path)
    if filename_dt is None:
        return tr("Kein Datum im Dateinamen. Rechtsklick auf die Datei > Aufnahmezeit setzt eines.")
    value = format_exif_datetime(filename_dt)
    if result.item.kind == MediaKind.IMAGE:
        return f"Could write EXIF:DateTimeOriginal/EXIF:CreateDate/IFD0:ModifyDate={value}."
    return f"Could write container/file timestamps from filename datetime {value}."
