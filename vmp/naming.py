"""How processed files are named: a date pattern with optional fields for camera and place.

A pattern is what :meth:`datetime.strftime` understands, for example ``%Y%m%d_%H%M%S``, plus
``{camera}`` and ``{place}``. A field without a value disappears together with the separator
in front of it, so ``20260517_155603_{place}`` never leaves a lonely underscore behind.
"""

from __future__ import annotations

import re
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from .core.i18n import tr
from .core.models import AnalysisResult
from .metadata.camera import camera_model
from .timestamps.parsing import parse_filename_datetime

_ILLEGAL_CHARS = re.compile(r'[\\/:*?"<>|]')
_GAPS = re.compile(r"[\s-]+")
_SEPARATORS = "_-. "
_FIELD = re.compile(rf"(?P<separator>[{re.escape(_SEPARATORS)}]*)\{{(?P<name>[^{{}}]*)\}}")
# A pattern may name subfolders as well.
_ILLEGAL_IN_PATTERN = re.compile(r'[:*?"<>|]')

# No two numbers are alike, so a pattern that mixes them up does not go unnoticed.
_SAMPLE_TIME = datetime(2026, 5, 17, 15, 56, 3)


class NameField(StrEnum):
    """What a pattern can contain besides the date, written in braces."""

    CAMERA = "camera"
    PLACE = "place"


NAME_PATTERNS = (
    "%Y%m%d_%H%M%S",
    "%Y-%m-%d_%H-%M-%S",
    "%Y%m%d_%H%M%S_{camera}",
    "%Y%m%d_%H%M%S_{place}",
    "%Y%m%d_%H%M%S_{place}_{camera}",
)

_SAMPLE_VALUES = {NameField.CAMERA: "iPhone 15 Pro", NameField.PLACE: "Palma"}


class NamePatternError(ValueError):
    """A pattern that cannot name files; the message is meant for the user."""


def sanitize_name(name: str) -> str:
    """Make a name safe as a single part of a path.

    Real place names such as "Biel/Bienne" contain path separators, which would
    silently create nested folders (or fail on ``:``/``?``). Illegal
    characters collapse to a hyphen; surrounding whitespace/dots are trimmed.
    """
    return " ".join(_ILLEGAL_CHARS.sub("-", name).split()).strip(" .")


def file_stem(pattern: str, result: AnalysisResult, local_dt: datetime) -> str:
    """Return the name for a file, without number and suffix."""
    values = {
        NameField.CAMERA: camera_model(result.metadata.tags),
        NameField.PLACE: result.place.name if result.place else "",
    }
    return _fill(pattern, local_dt, values)


def sample_stem(pattern: str) -> str:
    """Return what a name looks like, or raise :class:`NamePatternError` if the pattern is unusable."""
    sample = _fill(pattern, _SAMPLE_TIME, _SAMPLE_VALUES)
    # Many apps remove the metadata. The name is then all that is left to tell the capture time.
    if parse_filename_datetime(sample) != _SAMPLE_TIME:
        raise NamePatternError(
            tr("Der Name braucht Jahr, Monat, Tag, Stunde, Minute und Sekunde in dieser Reihenfolge.")
        )
    return sample


def names_place(pattern: str) -> bool:
    """Return whether the name of the place is needed."""
    return f"{{{NameField.PLACE}}}" in pattern


def _fill(pattern: str, moment: datetime, values: dict[NameField, str]) -> str:
    """Put the date and the values into a pattern."""
    if _ILLEGAL_IN_PATTERN.search(pattern):
        raise NamePatternError(
            tr("Diese Zeichen sind in Dateinamen nicht erlaubt: {chars}").format(chars=': * ? " < > |')
        )
    if Path(pattern).anchor or ".." in Path(pattern).parts:
        raise NamePatternError(tr("Das Schema muss im Ordner der Datei bleiben."))
    try:
        dated = moment.strftime(pattern)
    except ValueError as exc:
        raise NamePatternError(tr("Unbekannte Datumsangabe im Schema.")) from exc

    def field_text(match: re.Match[str]) -> str:
        name = match["name"]
        if name not in set(NameField):
            raise NamePatternError(tr("Unbekanntes Feld: {field}").format(field=f"{{{name}}}"))
        value = _GAPS.sub("-", sanitize_name(values[NameField(name)]))
        return f"{match['separator']}{value}" if value else ""

    stem = _FIELD.sub(field_text, dated).lstrip(f"{_SEPARATORS}/\\")
    if not Path(stem).name:
        raise NamePatternError(tr("Das Schema ergibt keinen gültigen Dateinamen."))
    return stem
