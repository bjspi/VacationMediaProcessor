"""Qt-free file transfer helpers shared by the Trip Lasso and pair cleanup dialogs."""

from __future__ import annotations

from pathlib import Path

from ...core.file_access import replacing
from ...core.file_ops import copy_no_replace, move_no_replace
from ...core.logging_config import get_logger

LOGGER = get_logger(__name__)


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
            with replacing(source):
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
