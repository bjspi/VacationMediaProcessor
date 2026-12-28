"""Shared typed data structures for Vacation Media Processor."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any


class MediaKind(StrEnum):
    """High-level media kind."""

    IMAGE = "image"
    VIDEO = "video"


class Confidence(StrEnum):
    """Confidence for resolved capture timestamps."""

    ZERO = "zero"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class PlanStatus(StrEnum):
    """Analysis and planning status."""

    OK = "ok"
    WARN = "warn"
    SKIP = "skip"
    DONE = "done"


class ActionKind(StrEnum):
    """Supported planned action categories."""

    IMAGE_CONVERT = "image_convert"
    VIDEO_TRANSCODE = "video_transcode"
    VIDEO_DOWNSCALE = "video_downscale"
    WRITE_EXIF_FROM_FILENAME = "write_exif_from_filename"
    WRITE_CORRECTED_TIME = "write_corrected_time"
    WRITE_PLACE = "write_place"
    METADATA_NORMALIZE = "metadata_normalize"
    RENAME = "rename"
    REVIEW = "review"


class ApplyMode(StrEnum):
    """Metadata apply modes inherited from MediaTimeNormalizer."""

    RENAME_ONLY = "rename_only"
    SAMSUNG_CLEANUP = "samsung_cleanup"
    GPS_CLEANUP = "gps_cleanup"
    FULL_NORMALIZE = "full_normalize"


class Phase(StrEnum):
    """Pipeline phases shown in the GUI."""

    DISCOVERY = "discovery"
    METADATA_SCAN = "metadata_scan"
    PLANNING = "planning"
    IMAGE_CONVERSION = "image_conversion"
    JPEG_MAINTENANCE = "jpeg_maintenance"
    VIDEO_TRANSCODE = "video_transcode"
    MANIFEST = "manifest"
    GPS_REPAIR = "gps_repair"
    PLACE_LOOKUP = "place_lookup"


JPEG_EXTENSIONS: frozenset[str] = frozenset({".jpg", ".jpeg"})
HEIF_EXTENSIONS: frozenset[str] = frozenset({".heic", ".heif"})
IMAGE_EXTENSIONS: frozenset[str] = JPEG_EXTENSIONS | HEIF_EXTENSIONS | {".png"}
VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mov", ".m4v"})

# Named as a tag source when a capture time was read from the filename.
FILENAME_SOURCE = "System:FileName"


def _number(default: float, minimum: float, maximum: float) -> Any:
    """A setting whose range applies to the settings file and to the input fields alike."""
    return field(default=default, metadata={"range": (minimum, maximum)})


def _choice(default: str, *others: str) -> Any:
    """A setting that only knows a few values."""
    return field(default=default, metadata={"choices": (default, *others)})


def allowed_range(settings_type: type, name: str) -> tuple[Any, Any]:
    """Return the lowest and highest value of a number setting."""
    return next(item.metadata["range"] for item in fields(settings_type) if item.name == name)


@dataclass(slots=True)
class ToolPaths:
    """External executable paths used by the processing pipeline."""

    exiftool: str = "exiftool"
    exiftool_previous: str = ""  # used before the last update, to go back to
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"
    xnconvert: str = "nconvert"
    xnconvert_gui: str = r"C:\Program Files\XnConvert\xnconvert.exe"
    xnviewmp: str = r"C:\Program Files\XnViewMP\xnviewmp.exe"
    shutter_encoder: str = r"C:\Program Files\Shutter Encoder\Shutter Encoder.exe"


@dataclass(slots=True)
class DiffToolSettings:
    """External diff-tool command templates for image and video comparison."""

    image: str = ""
    video: str = ""
    text: str = ""


@dataclass(slots=True)
class VideoSettings:
    """Video transcoding settings."""

    fhd_crf: int = _number(25, 10, 40)
    qhd_crf: int = _number(26, 10, 40)
    uhd_crf: int = _number(28, 10, 40)
    limit_to_fhd: bool = False
    limit_to_30_fps: bool = False
    qhd_long_edge_threshold: int = _number(2000, 720, 7999)
    uhd_long_edge_threshold: int = _number(3000, 721, 8000)
    preset: str = "medium"
    replace_if_larger: bool = False
    always_replace_below_mb: int = 50
    encoder: str = "libx265"
    audio_codec: str = _choice("aac", "ac3", "copy")
    audio_bitrate: str = "160k"


@dataclass(slots=True)
class ImageSettings:
    """Image conversion settings."""

    jpeg_quality: int = _number(83, 1, 100)
    heic_heif_to_jpg: bool = True
    heic_heif_jpeg_quality: int = _number(83, 1, 100)
    skip_depth_heic_conversion: bool = False
    preserve_depth_as_gdepth: bool = False
    png_to_jpg: bool = False
    jpeg_rotate_by_exif: bool = True
    jpeg_rebuild_exif_thumbnail: bool = True
    parallel_workers: int = _number(8, 1, 16)


@dataclass(slots=True)
class MetadataSettings:
    """Metadata normalization and cleanup settings."""

    cleanup_enabled: bool = True
    set_filesystem_dates: bool = True
    apply_mode: ApplyMode = ApplyMode.FULL_NORMALIZE
    stop_on_conflict: bool = True
    write_comment: bool = True
    write_place: bool = False  # sends rounded positions to OpenStreetMap, so only if the user wants it
    sanity_tolerance_seconds: int = _number(180, 0, 3600)
    vacation_span_weeks: int = _number(6, 0, 104)
    rename_format: str = "%Y%m%d_%H%M%S"  # may also contain the fields of vmp.naming
    rename_collision_use_subsec: bool = False


@dataclass(slots=True)
class GpsRepairSettings:
    """Persistent confidence thresholds for GPS suggestion generation."""

    single_safe_minutes: int = _number(2, 1, 120)
    pair_safe_minutes: int = _number(30, 1, 1440)
    pair_safe_distance_km: float = _number(5.0, 0.1, 500.0)
    pair_safe_speed_kmh: float = _number(20.0, 1.0, 300.0)
    cluster_min_anchors: int = _number(3, 3, 20)
    cluster_min_span_minutes: int = _number(5, 1, 1440)
    cluster_radius_m: int = _number(200, 10, 5000)
    cluster_max_gap_minutes: int = _number(60, 1, 1440)
    review_pair_max_hours: int = _number(4, 1, 48)
    review_pair_max_distance_km: float = _number(50.0, 1.0, 2000.0)
    review_single_max_minutes: int = _number(30, 1, 1440)


@dataclass(slots=True)
class MapSettings:
    """Shared map provider settings used by every map-based tool."""

    provider: str = "osm"
    mapy_api_key: str = field(default="", repr=False, metadata={"secret": True})


@dataclass(slots=True)
class AppSettings:
    """User-configurable application settings."""

    recursive: bool = True
    language: str = "auto"  # or a language code; "auto" follows the system
    theme: str = _choice("auto", "light", "dark")  # "auto" follows the system
    folder_drop_behavior: str = _choice("ask", "add", "replace")
    recent_folders: list[str] = field(default_factory=list)  # newest first
    skip_backup: bool = False
    read_after_exif: bool = False
    table_font_size: int = _number(10, 7, 20)
    table_previews: bool = True
    table_previews_whole: bool = False  # portrait stays portrait; otherwise all are cut to one shape
    # Only columns the user resized; all others are fitted automatically.
    table_column_widths: dict[str, int] = field(default_factory=dict)
    # Other columns show the same in short, so these are only of interest for filters.
    # The one for places appears when they are written.
    table_hidden_columns: list[str] = field(default_factory=lambda: ["TYPE", "PLACE", "SOURCE", "BUCKET", "CODEC"])
    main_window_geometry: str = ""
    sidebar_width: int = _number(390, 0, 4000)  # 0: folded away
    lasso_window_geometry: str = ""
    pair_window_geometry: str = ""
    pair_viewer_geometry: str = ""
    gps_repair_window_geometry: str = ""
    time_window_geometry: str = ""
    lasso_load_target_after_move: bool = False
    lasso_thumbnail_cache_mode: str = _choice("ram", "disk", "off")
    lasso_thumbnail_workers: int = _number(8, 1, 12)
    lasso_thumbnail_display_size: int = _number(132, 90, 240)
    pair_check_workers: int = _number(8, 1, 16)
    exiftool_read_batch_size: int = _number(20, 1, 200)
    exiftool_parallel_batches: int = _number(4, 1, 8)
    exiftool_update_check: bool = True
    exiftool_update_checked_on: str = ""  # ISO date of the last automatic check
    tools: ToolPaths = field(default_factory=ToolPaths)
    diff_tools: DiffToolSettings = field(default_factory=DiffToolSettings)
    images: ImageSettings = field(default_factory=ImageSettings)
    videos: VideoSettings = field(default_factory=VideoSettings)
    metadata: MetadataSettings = field(default_factory=MetadataSettings)
    gps_repair: GpsRepairSettings = field(default_factory=GpsRepairSettings)
    maps: MapSettings = field(default_factory=MapSettings)


@dataclass(slots=True)
class MediaItem:
    """A discovered media file and its stable project-relative identity."""

    path: Path
    root: Path
    kind: MediaKind
    # Remembered, because asking the disk for thousands of sizes blocks the window.
    size: int = 0
    modified_ns: int = 0  # 0: unknown

    @property
    def suffix(self) -> str:
        """Return the lowercase file suffix."""
        return self.path.suffix.lower()

    @property
    def relative_path(self) -> Path:
        """Return the path relative to the selected root."""
        return self.path.relative_to(self.root)

    @property
    def display_path(self) -> Path:
        """Return a short path for messages; it begins with the folder, as several may be open."""
        return Path(self.root.name, self.relative_path)

    def remember_state(self) -> None:
        """Note size and time of the last change; both stay as they are if the file is gone or locked."""
        try:
            state = self.path.stat()
        except OSError:
            return
        self.size, self.modified_ns = state.st_size, state.st_mtime_ns

    def remember_size(self) -> None:
        """Note the size after a change that kept the time of the last change.

        Another time means that another program has written the file since the scan.
        """
        try:
            state = self.path.stat()
        except OSError:
            return
        if state.st_mtime_ns == self.modified_ns:
            self.size = state.st_size


@dataclass(slots=True)
class RawMetadata:
    """Raw ExifTool metadata payload for one file."""

    source_file: str
    tags: dict[str, Any]


@dataclass(slots=True)
class ResolvedTimestamp:
    """Resolved timestamp model used by planning and metadata writes."""

    local_dt: datetime | None
    utc_dt: datetime | None
    offset: timedelta | None
    confidence: Confidence
    source: str = ""
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    local_date_only: bool = False
    local_sources: tuple[str, ...] = ()
    offset_sources: tuple[str, ...] = ()
    utc_sources: tuple[str, ...] = ()
    recording_end: datetime | None = None  # local time; only for videos that do not hold their start


@dataclass(frozen=True, slots=True)
class TimeBeforeCorrection:
    """What an analysis said before the user corrected the capture time."""

    resolved: ResolvedTimestamp
    status: PlanStatus
    warnings: list[str]
    notices: list[str]


@dataclass(frozen=True, slots=True)
class Place:
    """Where something is, in words. What is unknown is empty; at sea, that is everything."""

    name: str = ""  # city or island, for the names of files and folders
    city: str = ""
    state: str = ""
    country: str = ""
    country_code: str = ""  # two letters (ISO 3166-1)

    @property
    def region(self) -> str:
        """Return what the city belongs to."""
        return ", ".join(filter(None, (self.state, self.country)))

    def __str__(self) -> str:
        return ", ".join(filter(None, (self.city, self.region))) or self.country_code


@dataclass(slots=True)
class AnalysisResult:
    """Complete analysis result for a media item."""

    item: MediaItem
    metadata: RawMetadata
    resolved: ResolvedTimestamp
    status: PlanStatus
    warnings: list[str] = field(default_factory=list)
    width: int | None = None
    height: int | None = None
    codec: str | None = None
    fps: float | None = None
    has_depth: bool = False
    notices: list[str] = field(default_factory=list)
    place: Place | None = None  # None until it was looked up
    before_correction: TimeBeforeCorrection | None = None
    was_processed: bool = False  # Full normalize has written the file, so its pictures are finished

    @property
    def has_corrected_time(self) -> bool:
        """Return whether the user corrected the capture time and it was not written yet."""
        return self.before_correction is not None


@dataclass(slots=True)
class PlannedAction:
    """One planned filesystem, metadata, or conversion action."""

    kind: ActionKind
    description: str
    source: Path
    target: Path | None = None
    enabled: bool = True
    is_minor: bool = False  # hardly changes anything, so the table need not mention it


@dataclass(slots=True)
class MediaPlan:
    """Planned processing for one media item."""

    analysis: AnalysisResult
    actions: list[PlannedAction] = field(default_factory=list)
    final_path: Path | None = None


@dataclass(slots=True)
class PipelineProgress:
    """Progress event emitted by worker threads."""

    phase: Phase
    current: int
    total: int
    message: str


@dataclass(slots=True)
class ApplyItemUpdate:
    """Per-file apply result emitted as soon as one plan is finished."""

    run_id: str
    source_path: Path
    final_path: Path | None = None
    backup_path: Path | None = None
    changed: bool = False
    errors: list[str] = field(default_factory=list)
    original_size: int | None = None
    current_size: int | None = None
    current_modified_ns: int = 0


@dataclass(slots=True)
class PipelineReport:
    """Final report returned by a pipeline run."""

    run_id: str
    changed: int = 0
    skipped: int = 0
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    cancelled: bool = False
