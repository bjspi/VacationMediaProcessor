"""Qt-free file transfer helpers shared by the Trip Lasso and pair cleanup dialogs."""

from __future__ import annotations

import re
from pathlib import Path

from ...core.file_ops import copy_no_replace, move_no_replace
from ...core.logging_config import get_logger

LOGGER = get_logger(__name__)

_ILLEGAL_NAME_CHARS = re.compile(r'[\\/:*?"<>|]')


def sanitize_folder_name(name: str) -> str:
    """Make a user- or geocoder-supplied folder name safe as a single path segment.

    Real place names such as "Biel/Bienne" contain path separators, which would
    silently create nested directories (or fail on ``:``/``?``). Illegal
    characters collapse to a hyphen; surrounding whitespace/dots are trimmed.
    """
    cleaned = _ILLEGAL_NAME_CHARS.sub("-", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned


def unique_target(dest_dir: Path, name: str) -> Path:
    """Return a non-colliding target path inside ``dest_dir`` for ``name``."""
    candidate = dest_dir / name
    if not candidate.exists():
        return candidate
    stem, suffix = Path(name).stem, Path(name).suffix
    index = 1
    while True:
        candidate = dest_dir / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
        index += 1


def transfer_file(source: Path, folder: Path, copy: bool) -> str | None:
    """Copy or move a file into ``folder`` without overwriting; return the error text on failure."""
    try:
        target = unique_target(folder, source.name)
        if copy:
            copy_no_replace(source, target)
        else:
            move_no_replace(source, target)
    except OSError as exc:
        LOGGER.warning("Transfer failed for %s: %s", source, exc)
        return str(exc)
    LOGGER.info("%s %s -> %s", "Copied" if copy else "Moved", source, target)
    return None


def parent_directory(path: Path) -> Path:
    """Return the parent folder, keeping roots stable."""
    parent = path.parent
    return path if parent == path else parent
