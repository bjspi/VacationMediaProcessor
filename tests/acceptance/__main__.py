"""Command line of the acceptance check, see :mod:`tests.acceptance`."""

from __future__ import annotations

import argparse
import logging
import sys
import tomllib
from datetime import datetime
from pathlib import Path

from vmp.core.processes import run_process

from . import positions
from .report import markdown
from .results import APPROVED_FILE, LATEST_FILE, Results, Selection, differences, run

REPORT_FILE = "latest.md"
_REPOSITORY = Path(__file__).parents[2]
SAMPLES = _REPOSITORY / "temp_samples"


def main() -> int:
    """Run the chosen command and return the exit code."""
    parser = argparse.ArgumentParser(prog="python -m tests.acceptance", description="Checks results for real files.")
    parser.add_argument("command", nargs="?", choices=("check", "approve", "positions"), default="check")
    parser.add_argument("--collection", default="*", help="folders below temp_samples, such as 'devices'")
    parser.add_argument("--workflow", default="*", help="only these workflows, such as 'standard*'")
    parser.add_argument("--sample", default="*", help="only these samples, such as 'gopro/*'")
    parser.add_argument("--folder", type=Path, action="append", help="for 'positions': any folder with pictures")
    parser.add_argument("--by", default="", help="who has reviewed the results that are approved")
    options = parser.parse_args()
    # Expected warnings, such as files without a date, would hide the differences.
    logging.disable(logging.ERROR)
    if options.command == "positions" and options.folder:
        return _check_positions(options.folder)
    collections = [folder for folder in sorted(SAMPLES.glob(options.collection)) if _is_collection(folder)]
    if not collections:
        parser.error(f"There are no samples in {SAMPLES}")
    if options.command == "approve":
        return _approve(collections, options.by)
    if options.command == "positions":
        return _check_positions(collections)
    return _check(collections, Selection(options.workflow, options.sample))


def _is_collection(folder: Path) -> bool:
    """Return whether results are kept for a folder; a new one is marked by an empty file."""
    return (folder / APPROVED_FILE).exists()


def _check(collections: list[Path], selection: Selection) -> int:
    """Compare all results with the approved ones."""
    found = []
    for collection in collections:
        latest = run(collection, selection, lambda text: print(text, flush=True))
        latest.about = _about()
        if selection.is_everything:
            latest.save(collection / LATEST_FILE)
            (collection / REPORT_FILE).write_text(markdown(latest), encoding="utf-8")
        approved_file = collection / APPROVED_FILE
        approved = Results.load(approved_file) if approved_file.stat().st_size else Results()
        found += [f"{collection.name}/{text}" for text in differences(approved, latest, selection)]
    print("\n".join(["", *found, f"{len(found)} differences"]))
    has_wrong_positions = selection.is_everything and _check_positions(collections)
    return bool(found or has_wrong_positions)


def _check_positions(folders: list[Path]) -> int:
    """Measure the suggested positions; one that is wrong although it counts as safe is an error."""
    wrong = []
    for folder in folders:
        found = positions.deviations(positions.read_records(folder))
        print(f"{folder.name} / suggested positions: {positions.summary(found)}")
        wrong += [f"{folder.name}/{text}" for text in positions.mistakes(found)]
    print("\n".join([*wrong, f"{len(wrong)} wrong positions that count as safe"]))
    return bool(wrong)


def _approve(collections: list[Path], reviewers: str) -> int:
    """Make the latest results the ones that must come out from now on."""
    for collection in collections:
        latest = Results.load(collection / LATEST_FILE)
        latest.about |= {"approved_on": f"{datetime.now():%Y-%m-%d}", "approved_by": reviewers}
        latest.save(collection / APPROVED_FILE)
        print(f"{collection.name}: approved the results for {len(latest.after)} samples")
    return 0


def _about() -> dict[str, str]:
    """Return which versions have led to the results."""
    # An editable installation keeps reporting the version from the day it was installed.
    project = tomllib.loads((_REPOSITORY / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    ffmpeg = run_process(["ffmpeg", "-version"]).stdout.splitlines()[0]
    return {
        "app": project["version"],
        "exiftool": run_process(["exiftool", "-ver"]).stdout.strip(),
        "ffmpeg": ffmpeg,
    }


if __name__ == "__main__":
    sys.exit(main())
