"""Publish complete files without ever replacing an unrelated destination."""

from __future__ import annotations

import errno
import os
import shutil
import tempfile
from pathlib import Path

from .generated_dirs import GENERATED_PREFIX
from .i18n import tr
from .logging_config import get_logger
from .models import MediaItem

LOGGER = get_logger(__name__)


def require_unchanged_source(source: Path, original: os.stat_result) -> None:
    """Refuse publication if another program replaced or edited the input during processing."""
    current = source.stat()
    if (
        not os.path.samestat(current, original)
        or current.st_size != original.st_size
        or current.st_mtime_ns != original.st_mtime_ns
    ):
        raise OSError(f"Source changed during processing: {source}")


def require_unchanged_since_scan(item: MediaItem, current: os.stat_result) -> None:
    """Refuse a file another program has changed since it was scanned.

    What is planned and written depends on what the scan read. It would replace the new
    capture time, position or city with the old one.
    """
    if item.modified_ns and (current.st_size, current.st_mtime_ns) != (item.size, item.modified_ns):
        raise OSError(tr("Die Datei wurde seit dem Scan geändert. Bitte den Ordner neu scannen."))


def _rename_no_replace(source: Path, target: Path) -> None:
    """Publish on one filesystem with an atomic destination-exists check."""
    if os.name == "nt":
        # Windows rename refuses an existing target. shutil.move would instead
        # fall back to an overwriting copy after that refusal.
        os.rename(source, target)
    else:
        # POSIX rename replaces existing files; link creation does not.
        os.link(source, target)
        source.unlink()


def copy_no_replace(source: Path, target: Path) -> None:
    """Copy through a unique sibling, then publish only if target is still free."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f"{GENERATED_PREFIX}transfer_", suffix=".tmp", dir=target.parent)
    os.close(fd)
    staging = Path(name)
    try:
        shutil.copy2(source, staging)
        _rename_no_replace(staging, target)
    finally:
        try:
            staging.unlink(missing_ok=True)
        except OSError:
            LOGGER.warning("Could not remove transfer temporary file: %s", staging, exc_info=True)


def move_no_replace(source: Path, target: Path) -> None:
    """Move without clobbering; cross-volume moves publish a full copy first."""
    target.parent.mkdir(parents=True, exist_ok=True)
    original = source.stat()
    try:
        _rename_no_replace(source, target)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        copy_no_replace(source, target)
        # Copying takes long enough for another program to save a new version.
        require_unchanged_source(source, original)
        source.unlink()
