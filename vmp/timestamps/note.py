"""The note this app leaves in the comment of every file it has processed.

It marks the file as done and keeps what no other tag can say, such as that the time zone
of a video is unknown.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from ..core.models import MediaKind, ResolvedTimestamp
from .parsing import format_offset

# Released versions wrote it, so it must stay.
_MARKER = "VacationMediaProcessor"
_UNKNOWN = "-"
# Scans use -G1: EXIF comments are grouped under ExifIFD and the
# QuickTime comment written to MP4 normally comes back under ItemList.
_COMMENT_TAGS = {
    MediaKind.IMAGE: ("EXIF:UserComment", "ExifIFD:UserComment", "File:Comment"),
    MediaKind.VIDEO: ("QuickTime:Comment", "Keys:Comment", "ItemList:Comment", "UserData:Comment"),
}


def build_note(resolved: ResolvedTimestamp) -> str:
    """Build a small audit comment describing normalized timestamp evidence."""
    local = resolved.local_dt.isoformat(sep=" ") if resolved.local_dt else _UNKNOWN
    return (
        f"{_MARKER} normalized timestamps; local={local}; {_zone_text(resolved.utc_dt, resolved.offset)}; "
        f"confidence={resolved.confidence.value}"
    )


def has_note(tags: dict[str, Any], kind: MediaKind) -> bool:
    """Return whether this app has processed a file before."""
    return bool(_note(tags, kind))


def without_note(comment: str) -> str:
    """Return only what was in a comment before this app added its note."""
    return comment.partition(_MARKER)[0].rstrip("; ")


def says_zone_is_unknown(tags: dict[str, Any], kind: MediaKind) -> bool:
    """Return whether a file was processed without anybody knowing its time zone."""
    return _zone_text(None, None) in _note(tags, kind)


def _zone_text(utc_dt: datetime | None, offset: timedelta | None) -> str:
    """Return the part of the note that tells how local time relates to UTC."""
    utc = utc_dt.isoformat(sep=" ") if utc_dt else _UNKNOWN
    return f"utc={utc}; offset={format_offset(offset) if offset is not None else _UNKNOWN}"


def _note(tags: dict[str, Any], kind: MediaKind) -> str:
    """Return the comment that holds the note, or an empty string."""
    comments = (str(tags.get(tag, "")) for tag in _COMMENT_TAGS[kind])
    return next((comment for comment in comments if _MARKER in comment), "")
