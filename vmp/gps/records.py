"""Data passed between the scan, the GPS review and the GPS writer."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from ..core.models import AnalysisResult, Confidence, MediaKind, RawMetadata
from ..metadata import gps_coordinates
from ..metadata.camera import camera_make, camera_model
from .positions import Position

_RELIABLE_CONFIDENCE = frozenset({Confidence.MEDIUM, Confidence.HIGH})


class GpsSuggestionStatus(StrEnum):
    """How much a suggested position can be trusted."""

    SAFE = "safe"
    REVIEW = "review"
    MANUAL = "manual"


class GpsSuggestionMethod(StrEnum):
    """How a proposed or assigned position was produced."""

    NONE = "none"
    SINGLE_ANCHOR = "single_anchor"
    INTERPOLATED = "interpolated"
    CLUSTER_SUPPORTED = "cluster_supported"
    MANUAL = "manual"


@dataclass(slots=True)
class GpsRepairRecord:
    """What the GPS repair needs to know about one scanned file."""

    path: Path
    root: Path
    kind: MediaKind
    local_dt: datetime | None
    confidence: Confidence
    date_only: bool
    position: Position | None = None
    make: str = ""
    model: str = ""
    size: int = 0
    modified_ns: int = 0  # 0: unknown

    @property
    def device_key(self) -> str:
        """Identify the camera model, or return an empty string if it is not fully known."""
        make = " ".join(self.make.casefold().split())
        model = " ".join(self.model.casefold().split())
        return f"{make}|{model}" if make and model else ""

    @property
    def reliable_time(self) -> datetime | None:
        """Return the capture time if it is good enough to derive a position from."""
        is_reliable = not self.date_only and self.confidence in _RELIABLE_CONFIDENCE
        return self.local_dt if is_reliable else None


@dataclass(frozen=True, slots=True)
class GpsSuggestion:
    """Computed proposal for one file without a position."""

    target: GpsRepairRecord
    status: GpsSuggestionStatus
    method: GpsSuggestionMethod = GpsSuggestionMethod.NONE
    position: Position | None = None
    anchor_paths: tuple[Path, ...] = ()
    supporting_paths: tuple[Path, ...] = ()  # not used for the position, but the reason refers to them
    summary: str = ""
    reason: str = ""  # one or two sentences for the user
    doubts: tuple[str, ...] = ()  # which limits keep the suggestion from being safe

    @property
    def named_paths(self) -> tuple[Path, ...]:
        """Return all files the reason refers to."""
        return self.anchor_paths + self.supporting_paths


@dataclass(frozen=True, slots=True)
class GpsAssignment:
    """One confirmed position, ready to be written."""

    target: GpsRepairRecord
    position: Position
    method: GpsSuggestionMethod
    anchor_paths: tuple[Path, ...] = ()


@dataclass(slots=True)
class GpsRepairEntryResult:
    """Outcome for one attempted GPS metadata write."""

    assignment: GpsAssignment
    success: bool = False
    skipped: bool = False
    backup_path: Path | None = None
    error: str = ""
    readback: RawMetadata | None = None


@dataclass(slots=True)
class GpsRepairReport:
    """Result of one standalone GPS repair batch."""

    run_id: str
    entries: list[GpsRepairEntryResult] = field(default_factory=list)
    manifest_paths: list[Path] = field(default_factory=list)
    cancelled: bool = False

    @property
    def changed(self) -> int:
        """Return how many files got a position."""
        return sum(entry.success for entry in self.entries)

    @property
    def failed(self) -> int:
        """Return how many files could not be written."""
        return sum(bool(entry.error) for entry in self.entries)


def record_from_result(result: AnalysisResult) -> GpsRepairRecord:
    """Build a repair record from an existing scan result."""
    tags = result.metadata.tags
    return GpsRepairRecord(
        path=result.item.path,
        root=result.item.root,
        kind=result.item.kind,
        local_dt=result.resolved.local_dt,
        confidence=result.resolved.confidence,
        date_only=result.resolved.local_date_only,
        position=gps_coordinates(tags),
        make=camera_make(tags),
        model=camera_model(tags),
        size=result.item.size,
        modified_ns=result.item.modified_ns,
    )
