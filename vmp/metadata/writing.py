"""ExifTool write/cleanup tag plans built from a resolved analysis."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ..core.models import (
    AnalysisResult,
    ApplyMode,
    MediaKind,
    MetadataSettings,
    ResolvedTimestamp,
)
from ..timestamps.parsing import (
    format_exif_datetime,
    format_iso_with_offset,
    format_iso_z,
    format_offset,
)
from .gps import has_gps

_IPTC_DATE_TAG = "IPTC:DateCreated"
_IPTC_TIME_TAG = "IPTC:TimeCreated"

# Identifies files VMP already normalized. Released versions wrote it, so it must stay.
_NORMALIZER_MARKER = "VacationMediaProcessor"

# These announce what is stored behind the main picture: HDR gain map, motion video, depth
# map. Without that trailer they are wrong, and viewers search for it.
_TRAILER_INDEX_TAGS = (
    "MPF:All",
    "XMP-GContainer:All",
    "XMP-hdrgm:All",
    "XMP-Device:All",
    "XMP-GCamera:MotionPhoto",
    "XMP-GCamera:MicroVideo",
)

# A converted picture has neither a trailer nor the auxiliary pictures of an iPhone HEIC.
LOST_BY_CONVERSION_TAGS = (*_TRAILER_INDEX_TAGS, "XMP-HDRGainMap:All", "XMP-apdi:All")

# Deleted without looking for them in the scan, which lists no groups.
_UNLISTED_CLEANUP_TAGS = frozenset({"Trailer:All", "XMP-GDepth:All", "XMP-GImage:All", *_TRAILER_INDEX_TAGS})

_EDITOR_DATE_TAGS = ("XMP-xmp:CreateDate", "XMP-xmp:ModifyDate", "XMP-photoshop:DateCreated")
_GPS_STAMP_TAGS = ("GPS:GPSDateStamp", "GPS:GPSTimeStamp")
_IMAGE_CLEANUP_TAGS = (*_EDITOR_DATE_TAGS, *_GPS_STAMP_TAGS)
_VIDEO_CLEANUP_TAGS = (*_IMAGE_CLEANUP_TAGS, "Trailer:All")
_SAMSUNG_CLEANUP_TAGS = (
    "Trailer:All",
    "Samsung:EmbeddedVideoType",
    "Samsung:EmbeddedVideoFile",
    "Samsung:EmbeddedVideoSize",
    "Samsung:DepthMapData",
    "Samsung:DepthMapVersion",
    "Samsung:DepthMapNear",
    "Samsung:DepthMapFar",
    "Samsung:DepthMapBlurLevel",
    "XMP-GDepth:All",
    "XMP-GImage:All",
    *_TRAILER_INDEX_TAGS,
)


def build_normalizer_note(resolved: ResolvedTimestamp) -> str:
    """Build a small audit comment describing normalized timestamp evidence."""
    local = resolved.local_dt.isoformat(sep=" ") if resolved.local_dt else "-"
    utc = resolved.utc_dt.isoformat(sep=" ") if resolved.utc_dt else "-"
    offset = format_offset(resolved.offset) if resolved.offset is not None else "-"
    return (
        f"{_NORMALIZER_MARKER} normalized timestamps; local={local}; utc={utc}; "
        f"offset={offset}; confidence={resolved.confidence.value}"
    )


def has_existing_normalizer_comment(tags: dict[str, Any], kind: MediaKind) -> bool:
    """Return True when a normalizer comment already exists."""
    # Scans use -G1: EXIF comments are grouped under ExifIFD and the
    # QuickTime comment written to MP4 normally comes back under ItemList.
    keys = (
        ("EXIF:UserComment", "ExifIFD:UserComment", "File:Comment")
        if kind == MediaKind.IMAGE
        else ("QuickTime:Comment", "Keys:Comment", "ItemList:Comment", "UserData:Comment")
    )
    return any(_NORMALIZER_MARKER in str(tags.get(key, "")) for key in keys)


def _present_cleanup_tags(tags: dict[str, Any], candidates: Iterable[str]) -> list[str]:
    """Keep the cleanup tags that exist on the file, plus those a scan does not list."""
    return [tag for tag in candidates if tag in _UNLISTED_CLEANUP_TAGS or tag in tags]


def _full_cleanup_tags(result: AnalysisResult) -> list[str]:
    """Return the leftovers Full normalize removes from this file."""
    tags = result.metadata.tags
    candidates = _IMAGE_CLEANUP_TAGS if result.item.kind == MediaKind.IMAGE else _VIDEO_CLEANUP_TAGS
    cleanup_tags = _present_cleanup_tags(tags, candidates)
    if "GPS:GPSLatitude" in tags and not has_gps(tags):
        # Without a GPS fix, phones store an empty position or 0/0, which maps show off Africa.
        cleanup_tags.append("GPS:All")
    return cleanup_tags


def metadata_write_tags(result: AnalysisResult, settings: MetadataSettings) -> tuple[dict[str, str], list[str]]:
    """Build ExifTool set/delete tags for one analyzed file."""
    mode = settings.apply_mode
    if mode == ApplyMode.RENAME_ONLY:
        return {}, []
    if mode == ApplyMode.SAMSUNG_CLEANUP:
        return {}, _present_cleanup_tags(result.metadata.tags, _SAMSUNG_CLEANUP_TAGS)
    if mode == ApplyMode.GPS_CLEANUP:
        return {}, [*_present_cleanup_tags(result.metadata.tags, _SAMSUNG_CLEANUP_TAGS), *_GPS_STAMP_TAGS]
    delete_tags = _full_cleanup_tags(result) if settings.cleanup_enabled else []
    if result.resolved.local_dt is None or result.resolved.local_date_only:
        return {}, delete_tags
    is_image = result.item.kind == MediaKind.IMAGE
    set_tags = _image_date_tags(result.resolved) if is_image else _video_date_tags(result.resolved)
    if not is_image and result.resolved.utc_dt is None:
        # FFmpeg repeats the header date here and calls it UTC, although nobody knows its zone.
        delete_tags.append("Keys:CreationTime")
    if is_image and _IPTC_TIME_TAG in result.metadata.tags:
        set_tags.update(_iptc_date_tags(result.resolved))
        if result.resolved.offset is None:
            delete_tags.append(_IPTC_TIME_TAG)
    if settings.write_comment and not has_existing_normalizer_comment(result.metadata.tags, result.item.kind):
        note = build_normalizer_note(result.resolved)
        if is_image:
            # The comment may hold something worth keeping: iPhones mark a "Screenshot" here.
            comment = _single_line(str(result.metadata.tags.get("ExifIFD:UserComment", "")))
            set_tags["EXIF:UserComment"] = f"{comment}; {note}" if comment else note
        else:
            set_tags["QuickTime:Comment"] = note
    return set_tags, delete_tags


def _single_line(text: str) -> str:
    """Return printable text in one line; ExifTool would read a further line as another argument."""
    return " ".join("".join(char if char.isprintable() else " " for char in text).split())


def _image_date_tags(resolved: ResolvedTimestamp) -> dict[str, str]:
    """Return EXIF capture dates, with their UTC offset when it is known."""
    assert resolved.local_dt is not None
    local = format_exif_datetime(resolved.local_dt)
    tags = dict.fromkeys(("EXIF:DateTimeOriginal", "EXIF:CreateDate", "IFD0:ModifyDate"), local)
    if resolved.offset is not None:
        offset_keys = ("EXIF:OffsetTimeOriginal", "EXIF:OffsetTime", "EXIF:OffsetTimeDigitized")
        tags.update(dict.fromkeys(offset_keys, format_offset(resolved.offset)))
    return tags


def _iptc_date_tags(resolved: ResolvedTimestamp) -> dict[str, str]:
    """Return the IPTC capture date; the time only with its zone, or ExifTool adds the one of this computer."""
    assert resolved.local_dt is not None
    tags = {_IPTC_DATE_TAG: f"{resolved.local_dt:%Y:%m:%d}"}
    if resolved.offset is not None:
        tags[_IPTC_TIME_TAG] = f"{resolved.local_dt:%H:%M:%S}{format_offset(resolved.offset)}"
    return tags


def _video_date_tags(resolved: ResolvedTimestamp) -> dict[str, str]:
    """Return container dates in UTC plus the one field that keeps local time and offset."""
    assert resolved.local_dt is not None
    tags: dict[str, str] = {}
    if resolved.utc_dt is not None:
        header_keys = (
            "QuickTime:CreateDate",
            "QuickTime:ModifyDate",
            "QuickTime:TrackCreateDate",
            "QuickTime:TrackModifyDate",
            "QuickTime:MediaCreateDate",
            "QuickTime:MediaModifyDate",
        )
        tags.update(dict.fromkeys(header_keys, format_exif_datetime(resolved.utc_dt)))
        tags["Keys:CreationTime"] = format_iso_z(resolved.utc_dt)
    if resolved.offset is not None:
        # Also for Samsung clips: ExifTool reads SamsungAndroidUtcOffset but cannot write it.
        tags["Keys:CreationDate"] = format_iso_with_offset(resolved.local_dt, resolved.offset)
    return tags
