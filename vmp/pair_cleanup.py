"""Finds iPhone photos that arrived twice: ``IMG_1234`` and its edited version ``IMG_E1234``.

Two kinds of edits occur, and only the first can be deleted without losing anything:

* A **crop** has fewer pixels and is completely contained in the original. The pixels are
  compared by :mod:`vmp.pair_containment` before anything is preselected for deletion.
* A **look** has the same size, for example the blurred background of portrait mode. It is
  a different picture, so the user always decides.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .core.models import JPEG_EXTENSIONS, AnalysisResult, MediaKind

_PAIR_NAME = re.compile(r"^IMG_(E?)(\d+)$", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class PairCandidate:
    """Two versions of one shot; only the smaller one is redundant in a crop pair."""

    bigger: AnalysisResult
    smaller: AnalysisResult
    is_crop: bool

    @property
    def bigger_path(self) -> Path:
        """Return the file with more pixels, or the original if both have the same size."""
        return self.bigger.item.path

    @property
    def smaller_path(self) -> Path:
        """Return the file with fewer pixels, or the edit if both have the same size."""
        return self.smaller.item.path


def find_pairs(results: list[AnalysisResult]) -> list[PairCandidate]:
    """Find all pairs by folder, number, file type and capture time; reads no pixels."""
    originals: dict[tuple[Path, str, str], AnalysisResult] = {}
    edits: dict[tuple[Path, str, str], AnalysisResult] = {}
    for result in results:
        path = result.item.path
        match = _PAIR_NAME.match(path.stem)
        if match is None or result.item.kind != MediaKind.IMAGE:
            continue
        edit_mark, number = match.groups()
        (edits if edit_mark else originals)[path.parent, number, _file_type(path)] = result
    pairs = [
        _as_pair(originals[key], edit)
        for key, edit in edits.items()
        if key in originals and _same_capture_time(originals[key], edit)
    ]
    return sorted(pairs, key=lambda pair: str(pair.bigger_path))


def _file_type(path: Path) -> str:
    """Return the suffix; both spellings of JPEG count as one type."""
    suffix = path.suffix.lower()
    return ".jpg" if suffix in JPEG_EXTENSIONS else suffix


def _as_pair(original: AnalysisResult, edit: AnalysisResult) -> PairCandidate:
    """Tell a crop from a look by the number of pixels."""
    sizes = {_pixel_count(original), _pixel_count(edit)}
    if len(sizes) == 1 or 0 in sizes:
        return PairCandidate(bigger=original, smaller=edit, is_crop=False)
    smaller, bigger = sorted((original, edit), key=_pixel_count)
    return PairCandidate(bigger, smaller, is_crop=True)


def _pixel_count(result: AnalysisResult) -> int:
    """Return the number of pixels, or 0 when the size is unknown."""
    return (result.width or 0) * (result.height or 0)


def _same_capture_time(first: AnalysisResult, second: AnalysisResult) -> bool:
    """Return whether two files with the same number really show the same moment.

    The number starts over after ``IMG_9999``, so it is not unique in large folders. Two
    files without any time are accepted: then only the name can decide.
    """
    first_time, second_time = first.resolved.local_dt, second.resolved.local_dt
    if first_time is None or second_time is None:
        return first_time is second_time
    if first.resolved.local_date_only or second.resolved.local_date_only:
        return first_time.date() == second_time.date()
    return first_time == second_time
