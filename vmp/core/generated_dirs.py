"""Names of the folders this app creates next to the user's media.

Everything shares one prefix so discovery can skip all of it, including folders
added by later versions.
"""

from __future__ import annotations

from pathlib import Path

GENERATED_PREFIX = "_VacationMediaProcessor_"
PAIR_CLEANUP_DIR_NAME = f"{GENERATED_PREFIX}PairCleanup"


def is_generated_dir_name(name: str) -> bool:
    """Return True for any folder created by this app, regardless of case."""
    return name.casefold().startswith(GENERATED_PREFIX.casefold())


def work_root(root: Path) -> Path:
    """Return the folder that holds the working copies of all runs."""
    return root / f"{GENERATED_PREFIX}Work"


def backup_root(root: Path) -> Path:
    """Return the folder that holds the untouched originals of all runs."""
    return root / f"{GENERATED_PREFIX}Backup"


def manifest_dir(root: Path) -> Path:
    """Return the folder that holds the JSON manifests of all runs."""
    return root / f"{GENERATED_PREFIX}Manifest"


def diff_temp_dir(root: Path) -> Path:
    """Return the folder for metadata snapshots opened in a text diff tool."""
    return root / f"{GENERATED_PREFIX}Temp"
