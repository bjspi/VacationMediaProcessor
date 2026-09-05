"""Publish complete files without ever replacing an unrelated destination."""

from __future__ import annotations

import errno
import os
import shutil
import tempfile
from pathlib import Path

from .logging_config import get_logger

LOGGER = get_logger(__name__)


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
    fd, name = tempfile.mkstemp(prefix="_VacationMediaProcessor_transfer_", suffix=".tmp", dir=target.parent)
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
    try:
        _rename_no_replace(source, target)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        copy_no_replace(source, target)
        source.unlink()
