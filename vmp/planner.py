"""Build dry-run plans from analysis results."""

from __future__ import annotations

import itertools
import os
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from .core.i18n import tr
from .core.models import (
    FILENAME_SOURCE,
    HEIF_EXTENSIONS,
    IMAGE_EXTENSIONS,
    JPEG_EXTENSIONS,
    ActionKind,
    AnalysisResult,
    ApplyMode,
    AppSettings,
    MediaKind,
    MediaPlan,
    PlannedAction,
    PlanStatus,
)
from .video_rules import crf_for_video, video_bucket_label, video_downscale_target, video_fps_limit


def _converted_image_suffix(result: AnalysisResult, settings: AppSettings) -> str | None:
    """Return ``".jpg"`` when this image gets converted under Full normalize, else None.

    Single source of truth for the conversion decision: apply mode, media kind,
    the PNG/HEIC toggles, and the depth-HEIC keep rule all live here so
    :func:`final_extension` and :func:`needs_image_conversion` cannot drift apart.
    """
    if settings.metadata.apply_mode != ApplyMode.FULL_NORMALIZE:
        return None
    if result.item.kind != MediaKind.IMAGE:
        return None
    suffix = result.item.suffix
    if suffix not in IMAGE_EXTENSIONS:
        return None
    if suffix == ".png" and not settings.images.png_to_jpg:
        return None
    if suffix in HEIF_EXTENSIONS and not settings.images.heic_heif_to_jpg:
        return None
    if keeps_depth_heic(result, settings):
        return None
    return ".jpg"


def final_extension(result: AnalysisResult, settings: AppSettings) -> str:
    """Return the final extension for a planned media file."""
    suffix = result.item.suffix
    if settings.metadata.apply_mode != ApplyMode.FULL_NORMALIZE:
        return suffix
    if result.item.kind == MediaKind.VIDEO:
        return ".mp4"
    return _converted_image_suffix(result, settings) or suffix


def needs_image_conversion(result: AnalysisResult, settings: AppSettings) -> bool:
    """Return True when an image should be converted by XnConvert."""
    return _converted_image_suffix(result, settings) is not None


def keeps_depth_heic(result: AnalysisResult, settings: AppSettings) -> bool:
    """Return True when a depth-bearing HEIC/HEIF is kept native instead of converted.

    When the user enables "skip depth HEIC conversion", HEIC/HEIF files that carry
    an editable depth map (``result.has_depth``) are left as HEIC. They still get the
    normal capture-date normalization and timestamp rename; only the format conversion
    is skipped so the depth data survives.
    """
    if settings.metadata.apply_mode != ApplyMode.FULL_NORMALIZE:
        return False
    if not settings.images.skip_depth_heic_conversion:
        return False
    if result.item.kind != MediaKind.IMAGE:
        return False
    if result.item.suffix not in HEIF_EXTENSIONS:
        return False
    return result.has_depth


def needs_video_transcode(result: AnalysisResult, settings: AppSettings) -> bool:
    """Return True when a video should be transcoded."""
    if settings.metadata.apply_mode != ApplyMode.FULL_NORMALIZE:
        return False
    return result.item.kind == MediaKind.VIDEO


def needs_filename_exif_write(result: AnalysisResult, settings: AppSettings) -> bool:
    """Return True when Full normalize should visibly write filename-derived capture dates."""
    if settings.metadata.apply_mode != ApplyMode.FULL_NORMALIZE:
        return False
    resolved = result.resolved
    if resolved.local_dt is None or resolved.local_date_only:
        return False
    return set(resolved.local_sources) == {FILENAME_SOURCE}


def _image_conversion_description(result: AnalysisResult, settings: AppSettings) -> str:
    """Return a source-specific image conversion description."""
    suffix = result.item.suffix
    if suffix in JPEG_EXTENSIONS:
        return tr("JPEG-Re-Encode, Qualität {quality}").format(quality=settings.images.jpeg_quality)
    quality = settings.images.heic_heif_jpeg_quality if suffix in HEIF_EXTENSIONS else settings.images.jpeg_quality
    return tr("{format} -> JPEG, Qualität {quality}").format(format=suffix.removeprefix(".").upper(), quality=quality)


def _metadata_normalize_description(settings: AppSettings) -> str:
    """Return the metadata-normalization action text for current settings."""
    if settings.metadata.apply_mode == ApplyMode.SAMSUNG_CLEANUP:
        return tr("Nur Samsung-Metadaten bereinigen; Dateiname und Dateisystemzeiten erhalten")
    if settings.metadata.apply_mode == ApplyMode.GPS_CLEANUP:
        return tr("Nur Samsung-Metadaten und GPS-Zeitstempel bereinigen; Dateiname und Dateisystemzeiten erhalten")
    if settings.metadata.set_filesystem_dates:
        return tr("Metadaten normalisieren, Dateisystem-Zeitstempel setzen, Junk-Tags bereinigen")
    return tr("Metadaten normalisieren und Junk-Tags bereinigen")


def _audio_transcode_description(settings: AppSettings) -> str:
    """Return the planned audio handling text for video transcode actions."""
    codec = settings.videos.audio_codec
    if codec == "copy":
        return tr("Audio-Kopie, falls MP4-kompatibel")
    label = "AC3" if codec == "ac3" else "AAC"
    return tr("Audio -> {label} {bitrate}").format(label=label, bitrate=settings.videos.audio_bitrate)


def resolve_collision_target(
    parent: Path,
    base_dt: datetime,
    rename_format: str,
    extension: str,
    source_path: Path,
    reserved: set[Path],
    *,
    microsecond: int = 0,
    use_subsec: bool = False,
) -> Path:
    """Find a collision-free target path without changing the capture time.

    If the desired target already exists but is the same file being processed,
    it is returned as-is. On collision the fallback is normally ``-2``, ``-3``, ...
    suffixes. When ``use_subsec`` is set and the capture time carries sub-second
    precision (``microsecond`` > 0), a millisecond suffix like ``.450ms`` is tried
    first, giving a more meaningful disambiguator than a running index.
    """
    base = base_dt.strftime(rename_format)
    relative = Path(base)
    if not relative.name or relative.anchor or ".." in relative.parts or ":" in base:
        raise ValueError(f"Rename format must stay inside the source folder: {rename_format!r}")

    def is_free(candidate: Path) -> bool:
        return candidate == source_path or (candidate not in reserved and not os.path.lexists(candidate))

    names = _names_to_try(base, microsecond if use_subsec else 0)
    target = next(filter(is_free, (parent / f"{name}{extension}" for name in names)))
    reserved.add(target)
    return target


def _names_to_try(base: str, microsecond: int) -> Iterator[str]:
    """Yield the plain name, then one with milliseconds if they are known, then numbered ones."""
    yield base
    if microsecond:
        yield f"{base}.{microsecond // 1000:03d}ms"
    for number in itertools.count(2):
        yield f"{base}-{number}"


def rename_target(
    result: AnalysisResult,
    settings: AppSettings,
    extension: str,
    reserved: set[Path],
) -> Path | None:
    """Build the final timestamp-based target path."""
    local_dt = result.resolved.local_dt
    if local_dt is None or result.resolved.local_date_only:
        return None
    return resolve_collision_target(
        result.item.path.parent,
        local_dt,
        settings.metadata.rename_format,
        extension,
        result.item.path,
        reserved,
        microsecond=local_dt.microsecond,
        use_subsec=settings.metadata.rename_collision_use_subsec,
    )


def _action(result: AnalysisResult, kind: ActionKind, description: str, target: Path | None) -> PlannedAction:
    """Return one enabled action on this file."""
    return PlannedAction(kind=kind, description=description, source=result.item.path, target=target)


def _review_action(result: AnalysisResult, description: str) -> PlannedAction:
    """Return a note for the user; it is never executed."""
    return PlannedAction(kind=ActionKind.REVIEW, description=description, source=result.item.path, enabled=False)


def _rename_actions(result: AnalysisResult, target: Path | None) -> list[PlannedAction]:
    """Return the rename action, or nothing when the name already fits."""
    if target is None or target == result.item.path:
        return []
    return [_action(result, ActionKind.RENAME, tr("Umbenennen zu {name}").format(name=target.name), target)]


def _plan_rename(result: AnalysisResult, settings: AppSettings, reserved: set[Path]) -> MediaPlan:
    """Assign one rename-only target without changing the source format."""
    target = rename_target(result, settings, result.item.path.suffix, reserved)
    return MediaPlan(analysis=result, actions=_rename_actions(result, target), final_path=target)


def finish_optional_renames(plans: list[MediaPlan], settings: AppSettings, reserved: set[Path]) -> None:
    """Reserve names for manually selectable DONE files after all bulk targets."""
    if settings.metadata.apply_mode == ApplyMode.RENAME_ONLY:
        for index, plan in enumerate(plans):
            if plan.analysis.status == PlanStatus.DONE:
                plans[index] = _plan_rename(plan.analysis, settings, reserved)


def build_plans(
    results: list[AnalysisResult],
    settings: AppSettings,
    *,
    reserved: set[Path] | None = None,
) -> list[MediaPlan]:
    """Plan a batch in discovery order, sharing reserved names across scan batches."""
    names = set() if reserved is None else reserved
    plans = [_plan_item(result, settings, names) for result in results]
    if reserved is None:
        finish_optional_renames(plans, settings, names)
    return plans


def _plan_item(result: AnalysisResult, settings: AppSettings, reserved: set[Path]) -> MediaPlan:
    """Plan one file according to its status and the selected workflow."""
    mode = settings.metadata.apply_mode
    if result.status == PlanStatus.SKIP:
        review = _review_action(result, tr("Prüfen: kein verwertbarer Aufnahmezeitpunkt"))
        return MediaPlan(analysis=result, actions=[review], final_path=None)
    if mode == ApplyMode.RENAME_ONLY:
        if result.status == PlanStatus.DONE:
            return MediaPlan(analysis=result, final_path=result.item.path)
        return _plan_rename(result, settings, reserved)
    if result.resolved.local_date_only:
        description = tr("Nur Cleanup; kein Zeitstempel-Schreiben und kein Rename für Datum-only-Dateien")
        review = _review_action(result, tr("Prüfen: nur ein Datum gefunden; keine echte Aufnahmezeit"))
        return _plan_cleanup(result, description, review)
    if mode != ApplyMode.FULL_NORMALIZE:
        return _plan_cleanup(result, _metadata_normalize_description(settings))
    if result.status == PlanStatus.DONE:
        return _plan_cleanup(result, tr("Bereits von VMP verarbeitet; nur Cleanup (idempotent)"))
    return _plan_full_normalize(result, settings, reserved)


def _plan_cleanup(result: AnalysisResult, description: str, *notes: PlannedAction) -> MediaPlan:
    """Plan a metadata cleanup that keeps name and format."""
    path = result.item.path
    cleanup = _action(result, ActionKind.METADATA_NORMALIZE, description, path)
    return MediaPlan(analysis=result, actions=[*notes, cleanup], final_path=path)


def _plan_full_normalize(result: AnalysisResult, settings: AppSettings, reserved: set[Path]) -> MediaPlan:
    """Plan conversion, metadata normalization and rename of one file."""
    target = rename_target(result, settings, final_extension(result, settings), reserved)
    actions: list[PlannedAction] = []
    if needs_image_conversion(result, settings):
        description = _image_conversion_description(result, settings)
        actions.append(_action(result, ActionKind.IMAGE_CONVERT, description, target))
    if needs_video_transcode(result, settings):
        actions.extend(_video_actions(result, settings, target))
    if needs_filename_exif_write(result, settings):
        description = tr("Aufnahmedatum aus dem Dateinamen in EXIF/Container-Metadaten schreiben")
        actions.append(_action(result, ActionKind.WRITE_EXIF_FROM_FILENAME, description, target))
    description = _metadata_normalize_description(settings)
    if keeps_depth_heic(result, settings):
        description = tr("HEIC bleibt HEIC (Tiefendaten erhalten), nur Rename. {rest}").format(rest=description)
    actions.append(_action(result, ActionKind.METADATA_NORMALIZE, description, target))
    actions.extend(_rename_actions(result, target))
    return MediaPlan(analysis=result, actions=actions, final_path=target)


def _video_actions(result: AnalysisResult, settings: AppSettings, target: Path | None) -> list[PlannedAction]:
    """Return the transcode action, preceded by a visible downscale action if needed."""
    actions: list[PlannedAction] = []
    steps = [
        tr("Transcode zu HEVC/x265 MP4, Bucket {bucket}, CRF {crf}").format(
            bucket=video_bucket_label(result, settings), crf=crf_for_video(result, settings)
        )
    ]
    if video_downscale_target(result, settings) is not None:
        description = tr("Video auf Full HD herunterskalieren, Seitenverhältnis bleibt erhalten")
        actions.append(_action(result, ActionKind.VIDEO_DOWNSCALE, description, target))
        steps.append(tr("Full-HD-Downscale"))
    if video_fps_limit(result, settings) is not None:
        steps.append(tr("max. 30 fps"))
    steps.append(_audio_transcode_description(settings))
    actions.append(_action(result, ActionKind.VIDEO_TRANSCODE, "; ".join(steps), target))
    return actions
