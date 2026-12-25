"""Which camera took a file, as far as its metadata says so."""

from __future__ import annotations

from typing import Any

from ..timestamps.parsing import get_first_str, has_samsung_tags

_MAKE_TAGS = (
    "EXIF:Make",
    "IFD0:Make",
    "QuickTime:Make",
    "Keys:Make",
    "Keys:AndroidMake",
    "UserData:Make",
    "MakerNotes:Make",
    "XMP-tiff:Make",
)
_MODEL_TAGS = (
    "EXIF:Model",
    "IFD0:Model",
    "QuickTime:Model",
    "Keys:Model",
    "Keys:AndroidModel",
    "UserData:Model",
    "MakerNotes:Model",
    "GoPro:Model",
    "QuickTime:DeviceModelName",
    "Samsung:SamsungModel",
    "XMP-tiff:Model",
)


def is_from_samsung(tags: dict[str, Any]) -> bool:
    """Return whether a Samsung phone took the file."""
    return camera_make(tags).casefold() == "samsung" or has_samsung_tags(tags)


def camera_make(tags: dict[str, Any]) -> str:
    """Return the manufacturer, or an empty string."""
    return (get_first_str(tags, *_MAKE_TAGS) or "").strip()


def camera_model(tags: dict[str, Any]) -> str:
    """Return the model, or an empty string."""
    return (get_first_str(tags, *_MODEL_TAGS) or "").strip()
