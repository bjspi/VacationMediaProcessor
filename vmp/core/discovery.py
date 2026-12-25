"""Media file discovery."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

from .generated_dirs import is_generated_dir_name
from .models import (
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    MediaItem,
    MediaKind,
)


def normalize_root(path: Path) -> Path:
    """Resolve and validate a user-selected media root."""
    root = path.expanduser().resolve()
    if not root.exists():
        raise FileNotFoundError(f"Folder does not exist: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"Path is not a folder: {root}")
    return root


def classify_media(path: Path) -> MediaKind | None:
    """Return the media kind for a supported path."""
    suffix = path.suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        return MediaKind.IMAGE
    if suffix in VIDEO_EXTENSIONS:
        return MediaKind.VIDEO
    return None


def _is_ignored_dir(name: str) -> bool:
    """Return True for hidden folders and those this app created."""
    return name.startswith(".") or is_generated_dir_name(name)


def discover_media(root: Path, recursive: bool = True) -> list[MediaItem]:
    """Discover supported media files below a root folder.

    The (potentially huge) backup and work trees and hidden folders are skipped entirely.
    """
    normalized_root = normalize_root(root)
    # Selecting a run subfolder directly must not bypass backup protection.
    if any(_is_ignored_dir(part) for part in normalized_root.parts):
        return []
    items = [
        MediaItem(path=path, root=normalized_root, kind=kind, size=_file_size(path))
        for path in _walk_files(normalized_root, recursive)
        if (kind := classify_media(path)) is not None
    ]
    # Without the suffix, or "a-2.jpg" would come before "a.jpg" and take over its name.
    return sorted(items, key=lambda item: (str(item.path.with_suffix("")).lower(), item.suffix))


def _file_size(path: Path) -> int:
    """Return the size of a file, or 0 if it was removed or locked in the meantime."""
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _walk_files(root: Path, recursive: bool) -> Iterator[Path]:
    """Yield the files in ``root`` and, if wanted, below it; ignored folders are never entered."""
    for folder, subfolders, filenames in os.walk(root):
        subfolders[:] = [name for name in subfolders if recursive and not _is_ignored_dir(name)]
        yield from (Path(folder, filename) for filename in filenames)
