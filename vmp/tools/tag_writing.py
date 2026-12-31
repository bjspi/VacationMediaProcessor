"""Writes tags into working copies, also when EXIF refers to a thumbnail that is missing."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from collections import Counter
from pathlib import Path

from PIL import Image

from ..core.heif import enable_heif_support
from ..core.i18n import tr
from ..core.logging_config import get_logger
from ..core.models import IMAGE_EXTENSIONS, AppSettings
from ..core.processes import ExternalToolError, ProcessResult, run_exiftool

LOGGER = get_logger(__name__)

# Minor errors are tolerated, because many cameras write them. With ``-a``, ExifTool shows all
# warnings of a file and not only the first one.
_WRITE_ARGS = ("-m", "-a", "-P", "-overwrite_original")

# The EXIF/DCF convention for embedded previews.
_EXIF_THUMBNAIL_SIZE = (160, 160)
_EXIF_THUMBNAIL_QUALITY = 80

# Lines that say that something could not be written:
# - In HEIC files, ExifTool only warns if it could not write EXIF, and may still report success.
#   Videos get the same warning for blocks of the camera that nobody wanted to change.
# - With ``-m``, ExifTool 13.72 and newer edit a JPEG with a wrong reference and leave it in there.
#   Similar warnings about pictures in the data of the camera maker are common and harmless.
_FAILURE_RE = re.compile(r"^(?:Error: |Warning: \[error\] |Warning: (?=Error reading OtherImageStart data in IFD\d))")
# How ExifTool says that EXIF refers to an embedded picture that is not there.
_MISSING_PICTURE_RE = re.compile(r"\bError reading \w+ data in \w+")
# Only with this configuration, ExifTool knows the names of the tags below.
_MISSING_PICTURE_CONFIG = Path(__file__).resolve().parents[1] / "assets" / "exiftool" / "missing_picture.config"
_DELETE_PICTURE_REFERENCES = [
    f"-{directory}:MissingPicture{part}=" for directory in ("IFD0", "IFD1") for part in ("Start", "Length")
]

# The thumbnail is replaced, and where pictures are in the file may change.
_REPLACED_TAGS_RE = re.compile(r"^ThumbnailImage$|(?:Image|Thumbnail|Raw)(?:Start|Offset|Length)$")
_OTHER_PICTURE_TAG = "OtherImage"
_JPEG_IN_BASE64 = "base64:/9j/"


def write_tags(path: Path, settings: AppSettings, *commands: list[str]) -> ProcessResult:
    """Run ExifTool commands on a working copy; all but the last one may only copy tags to it.

    ExifTool edits EXIF data only if the pictures it refers to are there, or leaves a wrong
    reference in the file. Samsung's gallery causes this when it removes a thumbnail. Such a
    picture gets a new thumbnail before the last command. If that does not help or would lose
    anything else, this fails, and the caller still has the original.
    """
    if path.suffix.lower() not in IMAGE_EXTENSIONS:
        return _run(path, settings, *commands)
    with tempfile.TemporaryDirectory(prefix="vmp_tags_") as folder:
        # ExifTool may have changed the file already when it reports the damage.
        untouched = Path(shutil.copy2(path, Path(folder) / "untouched"))
        try:
            return _run(path, settings, *commands)
        except ExternalToolError as exc:
            if not _MISSING_PICTURE_RE.search(str(exc)):
                raise
            refusal = exc
        shutil.copy2(untouched, path)
    LOGGER.warning("Replacing the missing thumbnail of %s", path)
    *copies, edit = commands
    if copies:
        _run(path, settings, *copies)
    before = _exif_values(path, settings)
    _run(path, settings, _DELETE_PICTURE_REFERENCES, config=_MISSING_PICTURE_CONFIG)
    with tempfile.TemporaryDirectory(prefix="vmp_thumbnail_") as folder:
        _run(path, settings, _thumbnail_command(path, Path(folder)))
    lost = before - _exif_values(path, settings)
    if lost:
        LOGGER.error("Replacing the missing thumbnail of %s would lose %s", path, [tag for tag, _value in lost])
        raise refusal
    return _run(path, settings, edit)


def replace_thumbnail(picture: Path, settings: AppSettings) -> None:
    """Replace the EXIF thumbnail by one of the current pixels.

    NConvert's ``-buildexifthumb`` is no alternative: next to ``-jpegtrans`` it keeps the
    old preview, and on its own it re-encodes the whole picture.
    """
    with tempfile.TemporaryDirectory(prefix="vmp_thumbnail_") as folder:
        write_tags(picture, settings, _thumbnail_command(picture, Path(folder)))


def _thumbnail_command(picture: Path, folder: Path) -> list[str]:
    """Save a small copy of a picture in a folder; return the arguments that make it the EXIF thumbnail."""
    enable_heif_support()
    thumbnail = folder / "thumbnail.jpg"
    with Image.open(picture) as image:
        image.thumbnail(_EXIF_THUMBNAIL_SIZE)
        image.convert("RGB").save(thumbnail, "JPEG", quality=_EXIF_THUMBNAIL_QUALITY)
    return [f"-ThumbnailImage<={thumbnail}"]


def _run(path: Path, settings: AppSettings, *commands: list[str], config: Path | None = None) -> ProcessResult:
    """Run all commands in one process, as starting ExifTool takes longer than most edits."""
    path = path.absolute()  # With a configuration, ExifTool starts in another folder.
    first, *others = ([*_WRITE_ARGS, *command, str(path)] for command in commands)
    result = run_exiftool([settings.tools.exiftool, *first], *others, check=False, config=config)
    lines = result.stderr.splitlines()
    errors = [line for line in lines if _FAILURE_RE.match(line)]
    if result.returncode == 0 and not (errors and path.suffix.lower() in IMAGE_EXTENSIONS):
        return result
    reasons = [_reason(line, path) for line in errors or lines if line.strip()]
    reason = "; ".join(dict.fromkeys(reasons)) or tr("Abbruch mit Code {code}").format(code=result.returncode)
    raise ExternalToolError(tr("ExifTool kann die Datei nicht ändern: {reason}").format(reason=reason))


def _reason(line: str, path: Path) -> str:
    """Return a message of ExifTool without its kind and the working copy it names at the end."""
    return _FAILURE_RE.sub("", line).removesuffix(f" - {path.as_posix()}")


def _exif_values(path: Path, settings: AppSettings) -> Counter[tuple[str, str]]:
    """Return all EXIF values and how often each occurs, apart from the thumbnail.

    For a missing picture, ExifTool returns whatever is at its place; that is no value.
    """
    arguments = ["-j", "-n", "-b", "-a", "-G1:4", "-EXIF:all", "-MakerNotes:all", str(path)]
    values = json.loads(run_exiftool([settings.tools.exiftool, *arguments]).stdout)[0]
    values.pop("SourceFile", None)
    counted: Counter[tuple[str, str]] = Counter()
    for key, value in values.items():
        # Repeated tags have a number in the middle, such as "IFD0:Copy1:Make".
        directory, *_copy, name = key.split(":")
        is_missing = name == _OTHER_PICTURE_TAG and not str(value).startswith(_JPEG_IN_BASE64)
        if not is_missing and not _REPLACED_TAGS_RE.search(name):
            counted[f"{directory}:{name}", str(value)] += 1
    return counted
