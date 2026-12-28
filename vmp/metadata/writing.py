"""ExifTool write/cleanup tag plans built from a resolved analysis."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from ..core.models import (
    AnalysisResult,
    ApplyMode,
    MediaKind,
    MetadataSettings,
    ResolvedTimestamp,
)
from ..timestamps.candidates import OFFSET_KEYS
from ..timestamps.note import build_note, has_note, without_note
from ..timestamps.parsing import (
    format_exif_datetime,
    format_iso_with_offset,
    format_iso_z,
    format_offset,
    has_any_tag,
)
from .camera import is_from_samsung
from .gps import contradicts_itself, gps_coordinates, placeholder_tags, position_edits
from .place import place_tags, place_to_write

# Creation and digitization; a digital camera does both at once.
_IPTC_DATE_AND_TIME_TAGS = (
    ("IPTC:DateCreated", "IPTC:TimeCreated"),
    ("IPTC:DigitalCreationDate", "IPTC:DigitalCreationTime"),
)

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

_EDITOR_DATE_TAGS = (
    "XMP-xmp:CreateDate",
    "XMP-xmp:ModifyDate",
    "XMP-xmp:MetadataDate",
    "XMP-photoshop:DateCreated",
)
_GPS_STAMP_TAGS = ("GPS:GPSDateStamp", "GPS:GPSTimeStamp")
_IMAGE_CLEANUP_TAGS = (*_EDITOR_DATE_TAGS, *_GPS_STAMP_TAGS)
_VIDEO_CLEANUP_TAGS = (*_IMAGE_CLEANUP_TAGS, "Trailer:All")
# Further places for the capture time, which would contradict a time the user corrected.
_OTHER_CAPTURE_TIME_TAGS = (
    *_EDITOR_DATE_TAGS,
    "XMP-exif:DateTimeOriginal",
    "XMP-exif:DateTimeDigitized",
    "PNG:CreationTime",
    "IFD1:ModifyDate",
    "Keys:CreationDate",
    "ItemList:ContentCreateDate",
    "UserData:ContentCreateDate",
    "UserData:DateTimeOriginal",
)
_SUBSECOND_TAGS = ("ExifIFD:SubSecTime", "ExifIFD:SubSecTimeOriginal", "ExifIFD:SubSecTimeDigitized")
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


def _present_cleanup_tags(tags: dict[str, Any], candidates: Iterable[str]) -> list[str]:
    """Keep the cleanup tags that exist on the file, plus those a scan does not list."""
    return [tag for tag in candidates if tag in _UNLISTED_CLEANUP_TAGS or tag in tags]


def _samsung_cleanup_tags(result: AnalysisResult) -> list[str]:
    """Return the leftovers of a Samsung phone; other brands keep their HDR and depth data in the same places."""
    tags = result.metadata.tags
    return _present_cleanup_tags(tags, _SAMSUNG_CLEANUP_TAGS) if is_from_samsung(tags) else []


def _zone_known_from_gps(result: AnalysisResult) -> dict[str, str]:
    """Return the time zone as tags when it is about to disappear together with the GPS time stamps."""
    resolved = result.resolved
    is_from_gps = set(resolved.utc_sources) == set(_GPS_STAMP_TAGS) and not has_any_tag(
        result.metadata.tags, *OFFSET_KEYS
    )
    return _offset_tags(resolved.offset) if resolved.offset is not None and is_from_gps else {}


def _full_cleanup_tags(result: AnalysisResult) -> list[str]:
    """Return the leftovers Full normalize removes from this file."""
    tags = result.metadata.tags
    candidates = _IMAGE_CLEANUP_TAGS if result.item.kind == MediaKind.IMAGE else _VIDEO_CLEANUP_TAGS
    return _present_cleanup_tags(tags, candidates)


def _placeholder_edits(result: AnalysisResult, settings: MetadataSettings) -> tuple[dict[str, str], list[str]]:
    """Return the edits that put the real position in the place of a placeholder, or clean it up if there is none."""
    tags = result.metadata.tags
    if contradicts_itself(tags):
        return position_edits(result.item.kind, tags, gps_coordinates(tags))
    if not settings.cleanup_enabled or not placeholder_tags(tags):
        return {}, []
    set_tags, delete_tags = position_edits(result.item.kind, tags, None)
    if "GPS:GPSLatitude" in delete_tags:
        # Whatever else the phone noted about the missing fix is worth nothing either.
        delete_tags.append("GPS:All")
    return set_tags, delete_tags


def metadata_write_tags(result: AnalysisResult, settings: MetadataSettings) -> tuple[dict[str, str], list[str]]:
    """Build ExifTool set/delete tags for one analyzed file."""
    mode = settings.apply_mode
    if mode == ApplyMode.RENAME_ONLY:
        return {}, []
    if mode == ApplyMode.SAMSUNG_CLEANUP:
        return {}, _samsung_cleanup_tags(result)
    if mode == ApplyMode.GPS_CLEANUP:
        return _zone_known_from_gps(result), [*_samsung_cleanup_tags(result), *_GPS_STAMP_TAGS]
    set_tags, delete_tags = _placeholder_edits(result, settings)
    if settings.cleanup_enabled:
        delete_tags.extend(_full_cleanup_tags(result))
    if place := place_to_write(result, settings):
        set_tags.update({tag: _single_line(text) for tag, text in place_tags(place).items()})
    if result.resolved.local_dt is None or result.resolved.local_date_only:
        return set_tags, delete_tags
    tags = result.metadata.tags
    is_image = result.item.kind == MediaKind.IMAGE
    set_tags.update(_image_date_tags(result.resolved) if is_image else _video_date_tags(result))
    if not is_image and result.resolved.utc_dt is None:
        # FFmpeg repeats the header date here and calls it UTC, although nobody knows its zone.
        delete_tags.append("Keys:CreationTime")
    if is_image:
        iptc_set_tags, iptc_delete_tags = _iptc_date_tags(result)
        set_tags.update(iptc_set_tags)
        delete_tags.extend(iptc_delete_tags)
    if result.has_corrected_time:
        if is_image:
            set_tags.update(_subsecond_tags(result.resolved.local_dt))
        other_tags = _present_cleanup_tags(tags, (*_OTHER_CAPTURE_TIME_TAGS, *_SUBSECOND_TAGS))
        delete_tags.extend(tag for tag in other_tags if tag not in (*set_tags, *delete_tags))
    if settings.write_comment and (result.has_corrected_time or not has_note(tags, result.item.kind)):
        note = build_note(result.resolved)
        if is_image:
            # The comment may hold something worth keeping: iPhones mark a "Screenshot" here.
            comment = without_note(_single_line(str(tags.get("ExifIFD:UserComment", ""))))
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
        tags.update(_offset_tags(resolved.offset))
    return tags


def _offset_tags(offset: timedelta) -> dict[str, str]:
    """Return the EXIF tags for the time zone of a picture."""
    return dict.fromkeys(
        ("EXIF:OffsetTimeOriginal", "EXIF:OffsetTime", "EXIF:OffsetTimeDigitized"), format_offset(offset)
    )


def _subsecond_tags(local_dt: datetime) -> dict[str, str]:
    """Return the fraction of a corrected second; the old one would put the pictures of a burst out of order."""
    fraction = f"{local_dt.microsecond:06d}".rstrip("0")
    return dict.fromkeys(_SUBSECOND_TAGS, fraction) if fraction else {}


def _iptc_date_tags(result: AnalysisResult) -> tuple[dict[str, str], list[str]]:
    """Return the IPTC capture dates to set and to delete, for a picture that has any.

    A time is only written with its zone, or ExifTool adds the one of this computer.
    """
    resolved = result.resolved
    assert resolved.local_dt is not None
    set_tags: dict[str, str] = {}
    delete_tags: list[str] = []
    for date_tag, time_tag in _IPTC_DATE_AND_TIME_TAGS:
        has_time = time_tag in result.metadata.tags
        if not has_time and not (result.has_corrected_time and date_tag in result.metadata.tags):
            continue
        set_tags[date_tag] = f"{resolved.local_dt:%Y:%m:%d}"
        if resolved.offset is not None:
            set_tags[time_tag] = f"{resolved.local_dt:%H:%M:%S}{format_offset(resolved.offset)}"
        elif has_time:
            delete_tags.append(time_tag)
    return set_tags, delete_tags


def _video_date_tags(result: AnalysisResult) -> dict[str, str]:
    """Return container dates in UTC plus the one field that keeps local time and offset."""
    resolved = result.resolved
    assert resolved.local_dt is not None
    tags: dict[str, str] = {}
    header_dt = resolved.utc_dt
    if header_dt is None and result.has_corrected_time:
        # The old date is wrong. Without a time zone, action cameras store local time here too.
        header_dt = resolved.local_dt
    if header_dt is not None:
        header_keys = (
            "QuickTime:CreateDate",
            "QuickTime:ModifyDate",
            "QuickTime:TrackCreateDate",
            "QuickTime:TrackModifyDate",
            "QuickTime:MediaCreateDate",
            "QuickTime:MediaModifyDate",
        )
        tags.update(dict.fromkeys(header_keys, format_exif_datetime(header_dt)))
    if resolved.utc_dt is not None:
        tags["Keys:CreationTime"] = format_iso_z(resolved.utc_dt)
    if resolved.offset is not None:
        # Also for Samsung clips: ExifTool reads SamsungAndroidUtcOffset but cannot write it.
        tags["Keys:CreationDate"] = format_iso_with_offset(resolved.local_dt, resolved.offset)
    return tags
