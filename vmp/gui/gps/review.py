"""State of a GPS review: suggestions, manual positions and what is chosen for writing."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from ...core.models import GpsRepairSettings
from ...gps.positions import Position
from ...gps.records import (
    GpsAssignment,
    GpsRepairEntryResult,
    GpsRepairRecord,
    GpsRepairReport,
    GpsSuggestion,
    GpsSuggestionMethod,
    GpsSuggestionStatus,
)
from ...gps.suggestions import build_gps_suggestions
from ...metadata import gps_coordinates


class GpsReview:
    """Everything the user has decided so far, independent of how it is shown."""

    def __init__(self, records: list[GpsRepairRecord], settings: GpsRepairSettings) -> None:
        self.records = records
        self._settings = settings
        self.suggestions: dict[Path, GpsSuggestion] = {}
        self.chosen: set[Path] = set()
        self.declined: set[Path] = set()
        self.manual: dict[Path, GpsAssignment] = {}
        self.errors: dict[Path, str] = {}
        # Chosen because they are safe rather than by hand; stricter limits undo these again.
        self._chosen_as_safe: set[Path] = set()
        self.recalculate()

    def recalculate(self) -> None:
        """Suggest positions again after the limits or the records changed."""
        suggestions = build_gps_suggestions(self.records, self._settings)
        self.suggestions = {suggestion.target.path: suggestion for suggestion in suggestions}
        chosen_by_hand = (self.chosen - self._chosen_as_safe) & self.suggestions.keys()
        self.declined &= self.suggestions.keys()
        self._chosen_as_safe = self._safe_paths() - self.declined - chosen_by_hand
        self.chosen = chosen_by_hand | self._chosen_as_safe
        self.manual = {path: assignment for path, assignment in self.manual.items() if path in self.suggestions}

    @property
    def decided(self) -> set[Path]:
        """Return the files that need no more attention."""
        return self.chosen | self.declined

    def _safe_paths(self) -> set[Path]:
        """Return the files whose suggested position needs no review."""
        return {path for path, suggestion in self.suggestions.items() if suggestion.status == GpsSuggestionStatus.SAFE}

    def choose(self, path: Path, chosen: bool) -> None:
        """Include one file in the write batch or leave it out."""
        self._chosen_as_safe.discard(path)
        if chosen:
            self.chosen.add(path)
            self.declined.discard(path)
        else:
            self.chosen.discard(path)
            self.declined.add(path)

    def confirm(self, paths: Iterable[Path]) -> None:
        """Include files with the position they have at the moment; the others stay undecided."""
        for path in paths:
            if self.position_of(path) is not None:
                self.choose(path, True)

    def choose_safe(self) -> None:
        """Include every file with a safe suggestion."""
        safe = self._safe_paths()
        self._chosen_as_safe |= safe - self.chosen
        self.chosen |= safe
        self.declined -= safe

    def choose_none(self) -> None:
        """Leave out all files that were chosen."""
        self.declined |= self.chosen
        self.chosen.clear()
        self._chosen_as_safe.clear()

    def set_position(self, paths: Iterable[Path], position: Position) -> None:
        """Place files by hand, which also includes them in the write batch."""
        for path in paths:
            suggestion = self.suggestions[path]
            self.manual[path] = GpsAssignment(
                target=suggestion.target,
                position=position,
                method=GpsSuggestionMethod.MANUAL,
                anchor_paths=suggestion.anchor_paths,
            )
            self.choose(path, True)

    def assignment_for(self, path: Path) -> GpsAssignment | None:
        """Return the position to write for a file: the manual one, else the suggestion."""
        if path in self.manual:
            return self.manual[path]
        suggestion = self.suggestions[path]
        if suggestion.position is None:
            return None
        return GpsAssignment(
            target=suggestion.target,
            position=suggestion.position,
            method=suggestion.method,
            anchor_paths=suggestion.anchor_paths,
        )

    def position_of(self, path: Path) -> Position | None:
        """Return the position a file has at the moment."""
        assignment = self.assignment_for(path)
        return assignment.position if assignment is not None else None

    def chosen_assignments(self) -> tuple[list[GpsAssignment], list[Path]]:
        """Return what to write, and the chosen files that have no position yet."""
        assignments: list[GpsAssignment] = []
        without_position: list[Path] = []
        for path in sorted(self.chosen, key=lambda value: str(value).casefold()):
            assignment = self.assignment_for(path)
            if assignment is None:
                without_position.append(path)
            else:
                assignments.append(assignment)
        return assignments, without_position

    def take_over(self, report: GpsRepairReport) -> None:
        """Turn verified writes into known positions and remember what failed."""
        records = {record.path: record for record in self.records}
        for entry in report.entries:
            self._take_over_entry(entry, records)
        self.recalculate()

    def _take_over_entry(self, entry: GpsRepairEntryResult, records: dict[Path, GpsRepairRecord]) -> None:
        """Update one file from what was read back after writing."""
        path = entry.assignment.target.path
        position = gps_coordinates(entry.readback.tags) if entry.readback is not None else None
        if position is None:
            if entry.error:
                self.errors[path] = entry.error
            return
        records[path].position = position
        self.errors.pop(path, None)
