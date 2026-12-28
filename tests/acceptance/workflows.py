"""Everything a user can do with a file, as far as it leads to different results."""

from __future__ import annotations

import glob
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from vmp.core.discovery import discover_media
from vmp.core.generated_dirs import backup_root
from vmp.core.models import (
    HEIF_EXTENSIONS,
    IMAGE_EXTENSIONS,
    JPEG_EXTENSIONS,
    VIDEO_EXTENSIONS,
    AnalysisResult,
    ApplyItemUpdate,
    ApplyMode,
    AppSettings,
    Place,
)
from vmp.gps.positions import Position
from vmp.gps.records import GpsAssignment, GpsSuggestionMethod, record_from_result
from vmp.metadata import has_gps
from vmp.pipeline import apply_plans, maintain_jpegs, scan_files
from vmp.pipeline.gps_repair import apply_gps_assignments
from vmp.planner import build_plans
from vmp.timestamps.correction import correct_capture_time, has_capture_time

PLACE = Place(name="Testort")
ADDED_POSITION = Position(48.137154, 11.576124)
CLOCK_ERROR = timedelta(hours=1, seconds=30)
# For files that have no capture time at all.
ENTERED_TIME = datetime(2026, 2, 3, 4, 5, 6)
ENTERED_ZONE = timedelta(hours=2)

_ALL_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS


@dataclass(slots=True)
class SampleFolder:
    """A working copy of samples that remembers where each file is after it was renamed."""

    root: Path
    paths: dict[str, Path]
    errors: list[str] = field(default_factory=list)

    def scan(self, settings: AppSettings) -> list[AnalysisResult]:
        """Read all files."""
        return [plan.analysis for plan in scan_files(discover_media(self.root), settings)]

    def process(self, settings: AppSettings, results: Iterable[AnalysisResult] | None = None) -> None:
        """Do what the workflow in the settings is meant for."""
        names = {path: name for name, path in self.paths.items()}

        def follow(update: ApplyItemUpdate) -> None:
            self.paths[names[update.source_path]] = update.final_path or update.source_path

        plans = build_plans(list(self.scan(settings) if results is None else results), settings)
        self.errors += apply_plans(self.root, plans, settings, item_callback=follow).errors

    def backup(self, name: str) -> Path | None:
        """Return the backup of a sample, if there is one."""
        return next(backup_root(self.root).glob(f"*/{glob.escape(name)}"), None)


@dataclass(frozen=True, slots=True)
class Workflow:
    """One way to process files; ``choice`` tells in words what the user chose."""

    name: str
    choice: str
    run: Callable[[SampleFolder], None]
    extensions: frozenset[str] = _ALL_EXTENSIONS


def _settings(mode: ApplyMode = ApplyMode.FULL_NORMALIZE) -> AppSettings:
    """Return the defaults, without a backup and without stopping at files that have no date."""
    settings = AppSettings(skip_backup=True)
    settings.metadata.apply_mode = mode
    settings.metadata.stop_on_conflict = False
    return settings


def _standard(folder: SampleFolder) -> None:
    settings = _settings()
    settings.skip_backup = False
    folder.process(settings)


def _again(folder: SampleFolder) -> None:
    folder.process(_settings())


def _save_space(folder: SampleFolder) -> None:
    settings = _settings()
    settings.images.jpeg_quality = settings.images.heic_heif_jpeg_quality = 75
    settings.videos.limit_to_fhd = settings.videos.limit_to_30_fps = True
    settings.videos.audio_bitrate = "128k"
    folder.process(settings)


def _keep_formats(folder: SampleFolder) -> None:
    settings = _settings()
    settings.images.heic_heif_to_jpg = False
    settings.videos.audio_codec = "copy"
    settings.metadata.cleanup_enabled = False
    settings.metadata.write_comment = False
    settings.metadata.set_filesystem_dates = False
    folder.process(settings)


def _png_to_jpg(folder: SampleFolder) -> None:
    settings = _settings()
    settings.images.png_to_jpg = True
    folder.process(settings)


def _embed_depth(folder: SampleFolder) -> None:
    settings = _settings()
    settings.images.preserve_depth_as_gdepth = True
    folder.process(settings)


def _keep_depth_heic(folder: SampleFolder) -> None:
    settings = _settings()
    settings.images.skip_depth_heic_conversion = True
    folder.process(settings)


def _surround_audio(folder: SampleFolder) -> None:
    settings = _settings()
    settings.videos.audio_codec = "ac3"
    settings.videos.audio_bitrate = "192k"
    folder.process(settings)


def _correct_clock(folder: SampleFolder) -> None:
    settings = _settings()
    tolerance = settings.metadata.sanity_tolerance_seconds

    def corrected(result: AnalysisResult) -> AnalysisResult:
        if has_capture_time(result):
            return correct_capture_time(result, result.resolved.local_dt + CLOCK_ERROR, None, tolerance)
        return correct_capture_time(result, ENTERED_TIME, ENTERED_ZONE, tolerance)

    folder.process(settings, map(corrected, folder.scan(settings)))


def _rename(folder: SampleFolder) -> None:
    settings = _settings(ApplyMode.RENAME_ONLY)
    settings.metadata.rename_format = "%Y-%m-%d_%H-%M-%S_{place}_{camera}"
    settings.metadata.rename_collision_use_subsec = True
    results = folder.scan(settings)
    for result in results:
        # As in the app, only a position leads to a place.
        result.place = PLACE if has_gps(result.metadata.tags) else Place()
    folder.process(settings, results)


def _samsung_cleanup(folder: SampleFolder) -> None:
    folder.process(_settings(ApplyMode.SAMSUNG_CLEANUP))


def _gps_cleanup(folder: SampleFolder) -> None:
    folder.process(_settings(ApplyMode.GPS_CLEANUP))


def _jpg_fix(folder: SampleFolder) -> None:
    folder.errors += maintain_jpegs(folder.root, _settings()).errors


def _add_position(folder: SampleFolder) -> None:
    settings = _settings()
    records = map(record_from_result, folder.scan(settings))
    assignments = [
        GpsAssignment(record, ADDED_POSITION, GpsSuggestionMethod.MANUAL)
        for record in records
        if record.position is None
    ]
    report = apply_gps_assignments(assignments, settings, create_backups=False)
    folder.errors += [f"{entry.assignment.target.path}: {entry.error}" for entry in report.entries if entry.error]


# The workflows of a group run one after the other on the same files.
WORKFLOW_GROUPS: tuple[tuple[Workflow, ...], ...] = (
    (
        Workflow("standard", "Full normalize with the default settings, originals are backed up", _standard),
        Workflow("standard-again", "The finished files are processed a second time", _again),
        Workflow(
            "correct-finished",
            "The user corrects the clock of the finished files by +1 h 30 s and processes them once more; "
            "files without a capture time get 2026-02-03 04:05:06 +02:00",
            _correct_clock,
        ),
    ),
    (
        Workflow(
            "save-space",
            "Full normalize; picture quality 75, videos limited to Full HD and 30 fps, audio 128k",
            _save_space,
        ),
    ),
    (
        Workflow(
            "keep-formats",
            "Full normalize; HEIC stays HEIC, audio is copied; cleanup, the VMP comment and the file dates are switched off",
            _keep_formats,
        ),
    ),
    (
        Workflow(
            "correct-clock",
            "The user corrects the clock by +1 h 30 s before Full normalize; "
            "files without a capture time get 2026-02-03 04:05:06 +02:00",
            _correct_clock,
        ),
    ),
    (Workflow("surround-audio", "Full normalize; audio as AC3 with 192k", _surround_audio, VIDEO_EXTENSIONS),),
    (Workflow("png-to-jpg", "Full normalize; PNG becomes JPG too", _png_to_jpg, frozenset({".png"})),),
    (Workflow("embed-depth", "Full normalize; depth maps are embedded as GDepth", _embed_depth, HEIF_EXTENSIONS),),
    (
        Workflow(
            "keep-depth-heic", "Full normalize; HEIC with a depth map stays HEIC", _keep_depth_heic, HEIF_EXTENSIONS
        ),
    ),
    (
        Workflow(
            "rename",
            "Rename only; pattern %Y-%m-%d_%H-%M-%S_{place}_{camera} with the place 'Testort', "
            "milliseconds instead of numbers for equal names",
            _rename,
        ),
    ),
    (Workflow("samsung-cleanup", "Clean up Samsung metadata only", _samsung_cleanup),),
    (Workflow("gps-cleanup", "Clean up Samsung metadata and the GPS time stamps only", _gps_cleanup),),
    (Workflow("jpg-fix", "JPG Fix: turn the pixels upright and renew the thumbnail", _jpg_fix, JPEG_EXTENSIONS),),
    (Workflow("add-position", "GPS repair: files without a position get one entered by hand", _add_position),),
)
