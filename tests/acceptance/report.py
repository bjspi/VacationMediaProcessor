"""Writes the results down so that a person can judge them."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from itertools import groupby

from .facts import Facts
from .results import Results
from .workflows import WORKFLOW_GROUPS

# Shown first, in this order; whatever is not listed follows.
_ORDER = ("name", "content", "percent_of_size", "format", "upright_size", "streams", "app_reads", "dates", "file_date")


def markdown(results: Results) -> str:
    """Return all results, sample by sample."""
    return "\n".join(_lines(results))


def _lines(results: Results) -> Iterator[str]:
    """Yield the lines of the report."""
    yield "# Results of all workflows"
    yield ""
    for workflow in (workflow for group in WORKFLOW_GROUPS for workflow in group):
        yield f"- **{workflow.name}**: {workflow.choice}"
        yield from (f"  - ERROR: {error}" for error in results.errors.get(workflow.name, ()))
    for sample, before in results.before.items():
        yield f"\n## {sample}\n\nBefore:"
        yield from _facts(before)
        for facts, names in _grouped(results.after.get(sample, {})):
            yield f"\n### {sample}: {', '.join(names)}"
            yield from _facts(facts)


def _grouped(workflows: Mapping[str, Facts]) -> Iterator[tuple[Facts, list[str]]]:
    """Yield each result once, together with all workflows that lead to it."""
    ordered = sorted(workflows.items(), key=lambda entry: str(entry[1]))
    for _, entries in groupby(ordered, key=lambda entry: str(entry[1])):
        names, facts = zip(*entries, strict=True)
        yield facts[0], sorted(names)


def _facts(facts: Facts) -> Iterator[str]:
    """Yield a line for each fact that says something."""
    for key in (*_ORDER, *(key for key in facts if key not in _ORDER)):
        value = facts.get(key)
        if value in (None, "", [], {}):
            continue
        if isinstance(value, dict):
            value = "; ".join(f"{name} = {item}" for name, item in value.items())
        elif isinstance(value, list):
            value = "x".join(map(str, value)) if key == "upright_size" else ", ".join(map(str, value))
        yield f"- {key}: {value}"
