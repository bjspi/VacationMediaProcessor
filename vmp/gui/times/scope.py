"""Which files a time correction applies to: the selected ones, or everything from the same camera."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ...core.i18n import tr
from ...core.models import AnalysisResult
from ...metadata.camera import camera_model

# Cameras begin every name with the same letters: DJI_0001, GX010002, DSC00003.
_NAME_PREFIX = re.compile(r"[A-Za-z]{2,}")


@dataclass(frozen=True, slots=True)
class Scope:
    """A group of files with the name the user sees."""

    label: str
    results: list[AnalysisResult]


def possible_scopes(
    selected: list[AnalysisResult], everything: list[AnalysisResult], lead: AnalysisResult
) -> list[Scope]:
    """Offer the selection and, where they differ, all files that belong to the camera of ``lead``.

    Drones often name their model in pictures only, so the beginning of the name counts too.
    """
    scopes = [Scope(tr("Auswahl ({count})").format(count=len(selected)), selected)]
    known = [_paths(selected)]
    for label, trait in ((tr("Alle von {name} ({count})"), _model), (tr("Alle „{name}…“ ({count})"), _name_prefix)):
        related = _related(everything, lead, trait)
        paths = _paths(related)
        if paths - known[0] and paths not in known:
            known.append(paths)
            scopes.append(Scope(label.format(name=trait(lead), count=len(related)), related))
    return scopes


def _paths(results: list[AnalysisResult]) -> set[Path]:
    """Return the files of a group, to tell whether two groups are the same."""
    return {result.item.path for result in results}


def _related(
    everything: list[AnalysisResult], lead: AnalysisResult, trait: Callable[[AnalysisResult], str]
) -> list[AnalysisResult]:
    """Return all files that share a trait with ``lead``, if it has one."""
    wanted = trait(lead)
    return [result for result in everything if trait(result) == wanted] if wanted else []


def _model(result: AnalysisResult) -> str:
    """Return the camera model."""
    return camera_model(result.metadata.tags)


def _name_prefix(result: AnalysisResult) -> str:
    """Return the letters a file name begins with."""
    match = _NAME_PREFIX.match(result.item.path.name)
    return match[0].upper() if match else ""
