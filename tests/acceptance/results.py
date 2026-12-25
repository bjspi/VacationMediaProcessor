"""Runs all workflows on a collection of samples, and stores and compares the results."""

from __future__ import annotations

import json
import shutil
import tempfile
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

from vmp.core.discovery import discover_media
from vmp.core.models import AppSettings
from vmp.pipeline import scan_files

from .facts import Facts, compare, describe
from .observe import MediaFile, read_files
from .workflows import WORKFLOW_GROUPS, SampleFolder, Workflow

APPROVED_FILE = "approved.json"
LATEST_FILE = "latest.json"
_PARALLEL_COMPARISONS = 4
# A newer encoder may need a little more or less space for the same quality.
_SIZE_TOLERANCE = 0.15
_SIZE_FACTS = ("percent_of_size", "megabytes")
_SMALL_SIZE_DIFFERENCE = 3


@dataclass(frozen=True, slots=True)
class Selection:
    """Which workflows and samples to run; by default all."""

    workflow: str = "*"
    sample: str = "*"

    @property
    def is_everything(self) -> bool:
        """Return whether nothing is left out."""
        return self == Selection()


@dataclass(slots=True)
class Results:
    """The facts about each sample before and after each workflow."""

    before: dict[str, Facts] = field(default_factory=dict)
    after: dict[str, dict[str, Facts]] = field(default_factory=dict)
    errors: dict[str, list[str]] = field(default_factory=dict)
    about: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, file: Path) -> Results:
        """Read stored results."""
        return cls(**json.loads(file.read_text(encoding="utf-8")))

    def save(self, file: Path) -> None:
        """Store the results in a form that shows every change in a diff."""
        content = {"about": self.about, "errors": self.errors, "before": self.before, "after": self.after}
        file.write_text(json.dumps(content, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def run(collection: Path, selection: Selection, report: Callable[[str], None]) -> Results:
    """Process copies of the samples in every selected way and describe what comes out."""
    app_reads = _app_reads(collection)
    names = [name for name in app_reads if fnmatch(name, selection.sample)]
    originals = dict(zip(names, read_files([collection / name for name in names]), strict=True))
    results = Results(before={name: describe(file, app_reads[name]) for name, file in originals.items()})
    for name, file in originals.items():
        results.before[name]["sha256"] = file.digest

    # One after the other: an encode already uses all cores, and 3 GB of memory for a 4K video.
    for group in WORKFLOW_GROUPS:
        for workflow, facts, errors, seconds in _run_group(collection, group, originals, selection):
            for name, result in facts.items():
                results.after.setdefault(name, {})[workflow.name] = result
            if errors:
                results.errors[workflow.name] = errors
            report(f"{collection.name} / {workflow.name}: {len(facts)} files, {seconds:.0f} s, {len(errors)} errors")
    return results


def _run_group(
    collection: Path, group: tuple[Workflow, ...], originals: dict[str, MediaFile], selection: Selection
) -> Iterator[tuple[Workflow, dict[str, Facts], list[str], float]]:
    """Run workflows that build on each other; yields the facts, the errors and the duration of each."""
    if not any(fnmatch(workflow.name, selection.workflow) for workflow in group):
        return
    names = [name for name in originals if Path(name).suffix.lower() in group[0].extensions]
    if not names:
        return
    with tempfile.TemporaryDirectory(prefix="vmp-acceptance-", ignore_cleanup_errors=True) as temporary:
        root = Path(temporary) / "samples"
        for name in names:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(collection / name, root / name)
        folder = SampleFolder(root, {name: root / name for name in names})
        for workflow in group:
            start = time.monotonic()
            folder.errors.clear()
            workflow.run(folder)
            facts = _facts_after(folder, originals)
            errors = [error.replace(str(root), "") for error in folder.errors]
            yield workflow, facts, errors, time.monotonic() - start


def _facts_after(folder: SampleFolder, originals: dict[str, MediaFile]) -> dict[str, Facts]:
    """Describe all files of a working copy and compare them with their originals."""
    app_reads = _app_reads(folder.root)
    files = dict(zip(folder.paths, read_files(list(folder.paths.values())), strict=True))

    def facts(name: str) -> Facts:
        original, file = originals[name], files[name]
        backup = folder.backup(name)
        return {
            "name": file.path.relative_to(folder.root).as_posix(),
            "backup": None if backup is None else MediaFile(backup, {}).digest == original.digest,
            **describe(file, app_reads[file.path.relative_to(folder.root).as_posix()]),
            **compare(original, file),
        }

    with ThreadPoolExecutor(_PARALLEL_COMPARISONS) as pool:
        return dict(zip(files, pool.map(facts, files), strict=True))


def _app_reads(root: Path) -> dict[str, str]:
    """Return what the app makes of each file: its status, the local time and the time zone."""
    reads = {}
    for plan in scan_files(discover_media(root), AppSettings()):
        resolved = plan.analysis.resolved
        zone = "" if resolved.offset is None else f"UTC{resolved.offset.total_seconds() / 3600:+g} h"
        parts = (plan.analysis.status.value, resolved.local_dt, "(date only)" if resolved.local_date_only else "", zone)
        reads[plan.analysis.item.relative_path.as_posix()] = " ".join(str(part) for part in parts if part)
    return reads


def differences(approved: Results, latest: Results, selection: Selection) -> list[str]:
    """Return every point in which the latest results are not what was approved."""
    found = [f"{workflow}: {error}" for workflow, errors in latest.errors.items() for error in errors]
    found += _missing(approved, latest, selection)
    for name, workflows in latest.after.items():
        if name not in approved.before:
            found.append(f"{name}: nobody has approved results for this sample yet")
        elif approved.before[name]["sha256"] != latest.before[name]["sha256"]:
            found.append(f"{name}: this is not the sample the results were approved for")
        else:
            for workflow, facts in workflows.items():
                wanted = approved.after[name].get(workflow, {})
                found += [f"{name} / {workflow} / {text}" for text in _different_facts(wanted, facts)]
    return found


def _missing(approved: Results, latest: Results, selection: Selection) -> Iterator[str]:
    """Yield everything that was approved and selected, but did not come out this time."""
    if not latest.after:
        yield "nothing was processed"
    for name, workflows in approved.after.items():
        if not fnmatch(name, selection.sample):
            continue
        for workflow in workflows:
            if fnmatch(workflow, selection.workflow) and workflow not in latest.after.get(name, {}):
                yield f"{name} / {workflow}: there is no result any more"


def _different_facts(wanted: Facts, actual: Facts) -> Iterator[str]:
    """Yield the facts about one file that differ."""
    for key in sorted(wanted.keys() | actual.keys()):
        left, right = wanted.get(key), actual.get(key)
        if left == right or (key in _SIZE_FACTS and _is_similar_size(left, right)):
            continue
        yield f"{key}: approved {_details(left, right)}, now {_details(right, left)}"


def _is_similar_size(left: Any, right: Any) -> bool:
    """Return whether two sizes are about the same."""
    if left is None or right is None:
        return False
    return abs(left - right) <= max(_SMALL_SIZE_DIFFERENCE, _SIZE_TOLERANCE * left)


def _details(value: Any, other: Any) -> Any:
    """Return only the part of a collection that the other one does not have."""
    if isinstance(value, dict) and isinstance(other, dict):
        return {key: item for key, item in value.items() if other.get(key) != item}
    if isinstance(value, list) and isinstance(other, list):
        return [item for item in value if item not in other]
    return value
