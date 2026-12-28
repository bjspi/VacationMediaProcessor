"""Writes confirmed GPS positions into media files, independent of the apply pipeline."""

from __future__ import annotations

import json
import os
import re
import shutil
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from ..core.file_access import replacing
from ..core.file_ops import require_unchanged_since_scan, require_unchanged_source
from ..core.file_times import restore_file_times
from ..core.generated_dirs import GENERATED_PREFIX, manifest_dir
from ..core.i18n import tr
from ..core.logging_config import get_logger
from ..core.models import AppSettings, MediaItem, MediaKind, Phase, RawMetadata
from ..gps.positions import Position, distance_km
from ..gps.records import GpsAssignment, GpsRepairEntryResult, GpsRepairReport
from ..manifest import json_default
from ..metadata import gps_coordinates, read_metadata_batch
from ..metadata.gps import position_edits
from ..timestamps.candidates import gps_utc
from ..tools.tag_writing import write_tags
from .apply_item import back_up_source
from .shared import (
    CancelCallback,
    PipelineCancelled,
    PipelineError,
    ProgressCallback,
    emit,
    make_run_id,
    raise_if_cancelled,
)

LOGGER = get_logger(__name__)
_READBACK_TOLERANCE_KM = 0.002

# ExifTool reports a refused write on stdout instead of via its exit status.
_EXIFTOOL_NO_UPDATE_RE = re.compile(r"^\s*0 image files updated", re.MULTILINE)


def gps_write_arguments(kind: MediaKind, tags: dict[str, Any], position: Position) -> list[str]:
    """Return ExifTool assignments for a position and against what a phone without a fix made up.

    That is a placeholder for the position and a time such as 1970-01-01. Next to the real
    position, they would claim another place and time.
    """
    set_tags, delete_tags = position_edits(kind, tags, position)
    if gps_utc(tags) is None:
        delete_tags += [tag for tag in ("GPS:GPSDateStamp", "GPS:GPSTimeStamp") if tag in tags]
    return [*(f"-{tag}={value}" for tag, value in set_tags.items()), *(f"-{tag}=" for tag in delete_tags)]


def _require_exiftool_update(stdout: str, path: Path) -> None:
    """Turn ExifTool's silent "nothing written" report into a real error.

    A refused tag group leaves the file untouched with a zero exit status. The
    readback would catch it, but only as a confusing coordinate mismatch, so
    name the actual cause here instead.
    """
    if _EXIFTOOL_NO_UPDATE_RE.search(stdout or ""):
        raise PipelineError(
            tr("ExifTool hat {name} nicht verändert; das Dateiformat akzeptiert die GPS-Tags nicht.").format(
                name=path.name
            )
        )


def apply_gps_assignments(
    assignments: Sequence[GpsAssignment],
    settings: AppSettings,
    *,
    create_backups: bool,
    progress_callback: ProgressCallback | None = None,
    cancel_callback: CancelCallback | None = None,
) -> GpsRepairReport:
    """Write confirmed positions one by one; a file that fails does not stop the others."""
    report = GpsRepairReport(run_id=make_run_id())
    for index, assignment in enumerate(assignments):
        if cancel_callback is not None and cancel_callback():
            report.cancelled = True
            break
        path = assignment.target.path
        emit(progress_callback, Phase.GPS_REPAIR, index, len(assignments), f"GPS: {path.name}")
        entry = GpsRepairEntryResult(assignment)
        report.entries.append(entry)
        try:
            _repair_file(entry, settings, report.run_id if create_backups else None, cancel_callback)
        except PipelineCancelled:
            report.cancelled = True
            entry.skipped = True
            break
        except Exception as exc:
            LOGGER.exception("GPS repair failed for %s", path)
            entry.error = str(exc)
        emit(progress_callback, Phase.GPS_REPAIR, index + 1, len(assignments), f"GPS: {path.name}")
    _write_manifests(report)
    return report


def _repair_file(
    entry: GpsRepairEntryResult,
    settings: AppSettings,
    backup_run_id: str | None,
    cancel_callback: CancelCallback | None,
) -> None:
    """Write one position, unless the file has got one since the scan."""
    assignment = entry.assignment
    target = assignment.target
    if not assignment.position.is_valid:
        latitude, longitude = assignment.position
        raise PipelineError(
            tr("Ungültige Zielkoordinate: {latitude}, {longitude}").format(latitude=latitude, longitude=longitude)
        )
    item = MediaItem(target.path, target.root, target.kind, target.size, target.modified_ns)
    original = target.path.stat()
    current = _read_one(item, settings)
    if current is None:
        raise PipelineError(tr("ExifTool konnte die Datei vor dem Schreiben nicht lesen."))
    if gps_coordinates(current.tags) is not None:
        entry.skipped = True
        entry.readback = current
        return
    require_unchanged_since_scan(item, original)  # The position may be derived from the old capture time.
    raise_if_cancelled(cancel_callback)
    if backup_run_id is not None:
        entry.backup_path = back_up_source(target.path, target.root, backup_run_id)
    arguments = gps_write_arguments(target.kind, current.tags, assignment.position)
    entry.readback = _write_verified_copy(assignment, arguments, settings, original, cancel_callback)
    entry.success = True


def _read_one(item: MediaItem, settings: AppSettings) -> RawMetadata | None:
    """Read the current metadata of a single file."""
    return read_metadata_batch([item], settings.tools.exiftool).get(item.path)


def _write_verified_copy(
    assignment: GpsAssignment,
    changes: list[str],
    settings: AppSettings,
    original: os.stat_result,
    cancel_callback: CancelCallback | None,
) -> RawMetadata:
    """Replace a file only after its position could be read back from a copy."""
    path = assignment.target.path
    # Keep the filename for timestamp inference and stage on the same filesystem.
    with TemporaryDirectory(dir=path.parent, prefix=f"{GENERATED_PREFIX}GPS_", ignore_cleanup_errors=True) as folder:
        staged = Path(folder) / path.name
        shutil.copy2(path, staged)
        raise_if_cancelled(cancel_callback)
        _require_exiftool_update(write_tags(staged, settings, changes).stdout, path)
        raise_if_cancelled(cancel_callback)
        restore_file_times(staged, original)
        readback = _read_one(MediaItem(staged, staged.parent, assignment.target.kind), settings)
        written = gps_coordinates(readback.tags) if readback is not None else None
        if written is None or distance_km(written, assignment.position) > _READBACK_TOLERANCE_KM:
            raise PipelineError(
                tr("Die gespeicherte Position weicht von der gewünschten ab; die Datei bleibt unverändert.")
            )
        with replacing(path):
            raise_if_cancelled(cancel_callback)
            require_unchanged_source(path, original)
            staged.replace(path)
    # The metadata was read from the copy, but from now on describes the original path.
    readback.source_file = str(path)
    readback.tags["SourceFile"] = str(path)
    readback.tags["System:Directory"] = str(path.parent)
    return readback


def _write_manifests(report: GpsRepairReport) -> None:
    """Document the run in every scanned folder it touched."""
    by_root: dict[Path, list[GpsRepairEntryResult]] = defaultdict(list)
    for entry in report.entries:
        by_root[entry.assignment.target.root].append(entry)
    for root, entries in by_root.items():
        try:
            report.manifest_paths.append(_write_manifest(root, report, entries))
        except OSError as exc:
            LOGGER.exception("Could not write GPS repair manifest under %s", root)
            last = entries[-1]
            last.error = "; ".join(filter(None, (last.error, f"Manifest: {exc}")))


def _write_manifest(root: Path, report: GpsRepairReport, entries: list[GpsRepairEntryResult]) -> Path:
    """Write what happened to the files of one scanned folder."""
    path = manifest_dir(root) / f"{report.run_id}_gps_repair.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "run_id": report.run_id,
        "root": root,
        "cancelled": report.cancelled,
        "files": [
            {
                "path": entry.assignment.target.path,
                "method": entry.assignment.method,
                "anchors": entry.assignment.anchor_paths,
                "latitude": entry.assignment.position.latitude,
                "longitude": entry.assignment.position.longitude,
                "backup_path": entry.backup_path,
                "success": entry.success,
                "skipped": entry.skipped,
                "error": entry.error,
            }
            for entry in entries
        ],
    }
    path.write_text(json.dumps(payload, default=json_default, indent=2, sort_keys=True), encoding="utf-8")
    return path
