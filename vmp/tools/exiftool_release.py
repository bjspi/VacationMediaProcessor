"""Download the official ExifTool package for Windows into a folder of the app.

exiftool.org publishes the newest version with its checksums; the package itself is on
SourceForge, where exiftool.org links to. Nothing is used before its checksum matches and
it has been started once.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from http.client import HTTPException
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from ..core.i18n import tr
from ..core.logging_config import get_logger
from ..core.processes import resolve_executable, run_process
from ..core.settings import settings_dir

LOGGER = get_logger(__name__)

# Both servers accept Python's own user agent. SourceForge rejects clients that pose as a browser.
_CHECKSUMS_URL = "https://exiftool.org/checksums.txt"
_PACKAGE_URL = "https://sourceforge.net/projects/exiftool/files/{folder}.zip/download"
_TIMEOUT_SECONDS = 20
_CHUNK_BYTES = 64 * 1024

_WINDOWS_PACKAGE_RE = re.compile(r"^SHA2-256\(exiftool-(\d+\.\d+)_64\.zip\)= *([0-9a-f]{64})\s*$", re.MULTILINE)
_VERSION_RE = re.compile(r"\d+\.\d+")

# Under its packaged name the program waits for a key press before it ends.
_PACKAGED_PROGRAM = "exiftool(-k).exe"
_PROGRAM = "exiftool.exe"


class UpdateError(RuntimeError):
    """Raised with a message for the user when a release cannot be installed."""


class UpdateCancelled(RuntimeError):
    """Raised when the user stops a download."""


@dataclass(frozen=True, slots=True)
class ExifToolRelease:
    """A version of ExifTool that can be downloaded."""

    version: str
    sha256: str

    @property
    def folder(self) -> str:
        """Return the name of the package, which is also the folder inside it."""
        return f"exiftool-{self.version}_64"

    def is_newer_than(self, installed: str | None) -> bool:
        """Compare with an installed version; None means that there is none."""
        return installed is None or _version_number(self.version) > _version_number(installed)


def installed_version(executable: str) -> str | None:
    """Return the version of an ExifTool, or None if it does not start."""
    resolved = resolve_executable(executable)
    if resolved is None:
        return None
    try:
        output = run_process([resolved, "-ver"], check=False).stdout
    except OSError:
        return None
    version = _VERSION_RE.match(output)
    return version.group() if version else None


def latest_release() -> ExifToolRelease:
    """Ask exiftool.org for the newest version."""
    package = _WINDOWS_PACKAGE_RE.search(_download(_CHECKSUMS_URL).decode("utf-8", errors="replace"))
    if package is None:
        raise UpdateError(tr("exiftool.org nennt gerade keine Version für Windows."))
    version, sha256 = package.groups()
    return ExifToolRelease(version, sha256)


def install_release(
    release: ExifToolRelease,
    *,
    keep: Iterable[str],
    on_progress: Callable[[int], None],
    is_cancelled: Callable[[], bool],
) -> Path:
    """Download, verify, unpack and try a release, then return its program.

    Of the versions downloaded before, only those in ``keep`` (paths of programs) stay.
    """
    program = _releases_dir() / release.folder / _PROGRAM
    if installed_version(str(program)) != release.version:
        package = _download(_PACKAGE_URL.format(folder=release.folder), on_progress, is_cancelled)
        if hashlib.sha256(package).hexdigest() != release.sha256:
            raise UpdateError(tr("Die Prüfsumme des Downloads passt nicht zu der von exiftool.org."))
        _unpack(package, program)
        _require_start(program, release.version)
    _remove_other_releases([str(program), *keep])
    LOGGER.info("ExifTool %s is ready: %s", release.version, program)
    return program


def _version_number(version: str) -> tuple[int, ...]:
    """Return a version in a form that can be compared."""
    return tuple(int(part) for part in version.split("."))


def _releases_dir() -> Path:
    """Return the folder with one subfolder per downloaded version."""
    return settings_dir() / "tools" / "exiftool"


def _download(
    url: str,
    on_progress: Callable[[int], None] = lambda percent: None,
    is_cancelled: Callable[[], bool] = lambda: False,
) -> bytes:
    """Return the content of an address and report the progress in percent."""
    LOGGER.info("Downloading %s", url)
    content = BytesIO()
    try:
        with urllib.request.urlopen(url, timeout=_TIMEOUT_SECONDS) as response:
            size = int(response.headers.get("Content-Length", 0))
            while chunk := response.read(_CHUNK_BYTES):
                if is_cancelled():
                    raise UpdateCancelled
                content.write(chunk)
                if size:
                    on_progress(content.tell() * 100 // size)
    except (OSError, HTTPException) as exc:
        raise UpdateError(tr("Download nicht möglich: {error}").format(error=exc)) from exc
    return content.getvalue()


def _unpack(package: bytes, program: Path) -> None:
    """Unpack a release. The program gets its name last, so a half unpacked one never counts as installed."""
    with ZipFile(BytesIO(package)) as archive:
        archive.extractall(_releases_dir())
    program.with_name(_PACKAGED_PROGRAM).replace(program)


def _require_start(program: Path, version: str) -> None:
    """Remove a release that does not run here, for example because of special characters in the path."""
    if installed_version(str(program)) == version:
        return
    shutil.rmtree(program.parent, ignore_errors=True)
    raise UpdateError(
        tr("ExifTool {version} startet nicht aus {folder}.").format(version=version, folder=program.parent)
    )


def _remove_other_releases(programs: Iterable[str]) -> None:
    """Delete downloaded versions except those of the given programs."""
    used = {Path(program).parent for program in programs}
    for folder in _releases_dir().glob("exiftool-*_64"):
        if folder not in used:
            LOGGER.info("Removing unused ExifTool: %s", folder)
            shutil.rmtree(folder, ignore_errors=True)
