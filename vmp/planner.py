"""Build dry-run plans from analysis results."""

from __future__ import annotations

import itertools
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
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
from .metadata.place import place_to_write
from .naming import file_stem
from .timestamps.correction import describe_correction
from .timestamps.parsing import parse_filename_datetime
from .video_rules import crf_for_video, video_bucket_label, video_downscale_target, video_fps_limit

_FIRST_NUMBER = 2
_DIGIT = re.compile(r"\d")
# Phones name a picture up to some seconds before or after they note its time.
_MINOR_SECONDS = 5


@dataclass(slots=True)
class ReservedNames:
    """Names that are already given away while files are planned, so that no two get the same."""

    paths: set[Path] = field(default_factory=set)
    # Thousands of files can share one capture time. Counting from the start for each of them would take minutes.
    _next_numbers: dict[Path, int] = field(default_factory=dict)

    def reserve(self, wanted: Path, source: Path, microsecond: int = 0) -> Path:
        """Return the wanted path of a file, or the next free one like it.

        If it is taken, the file keeps its present name as long as that is only seconds
        away. Otherwise it gets the milliseconds of the capture time if ``microsecond`` is
        given, and a number if not. The present name of the file counts as free.
        """
        names = self._names_to_try(wanted, source, microsecond)
        target = next(filter(lambda path: self._is_free(path, source), map(wanted.with_name, names)))
        self.paths.add(target)
        return target

    def _is_free(self, candidate: Path, source: Path) -> bool:
        """Return whether a file may get a path."""
        return candidate == source or (candidate not in self.paths and not os.path.lexists(candidate))

    def _names_to_try(self, wanted: Path, source: Path, microsecond: int) -> Iterator[str]:
        """Yield the names in the order in which :meth:`reserve` prefers them."""
        yield wanted.name
        seconds = _seconds_between_stems(source.stem, wanted.stem)
        if seconds is not None and seconds <= _MINOR_SECONDS:
            yield f"{source.stem}{wanted.suffix}"
        if microsecond:
            yield f"{wanted.stem}.{microsecond // 1000:03d}ms{wanted.suffix}"
        stem, _, number = source.stem.rpartition("-")
        if stem == wanted.stem and number.isdecimal():
            yield f"{source.stem}{wanted.suffix}"
        for next_number in itertools.count(self._next_numbers.get(wanted, _FIRST_NUMBER)):
            self._next_numbers[wanted] = next_number + 1
            yield f"{wanted.stem}-{next_number}{wanted.suffix}"


def _may_encode(result: AnalysisResult, settings: AppSettings) -> bool:
    """Return whether new picture data may be created: only by Full normalize, and only once per file."""
    return settings.metadata.apply_mode == ApplyMode.FULL_NORMALIZE and not result.was_processed


def _converted_image_suffix(result: AnalysisResult, settings: AppSettings) -> str | None:
    """Return ``".jpg"`` when this image gets converted under Full normalize, else None.

    Single source of truth for the conversion decision: apply mode, media kind,
    the PNG/HEIC toggles, and the depth-HEIC keep rule all live here so
    :func:`final_extension` and :func:`needs_image_conversion` cannot drift apart.
    """
    if not _may_encode(result, settings):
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
    if not _may_encode(result, settings):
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
    if not _may_encode(result, settings):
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
    return _may_encode(result, settings) and result.item.kind == MediaKind.VIDEO


def needs_filename_exif_write(result: AnalysisResult, settings: AppSettings) -> bool:
    """Return True when Full normalize should visibly write filename-derived capture dates."""
    if settings.metadata.apply_mode != ApplyMode.FULL_NORMALIZE:
        return False
    resolved = result.resolved
    if resolved.local_dt is None or resolved.local_date_only:
        return False
    return set(resolved.local_sources) == {FILENAME_SOURCE}


def _filename_date_description(result: AnalysisResult) -> str:
    """Return why the date in the name of a file is written into it."""
    if result.resolved.recording_end is not None:
        return tr("Beginn der Aufnahme aus dem Dateinamen eintragen; im Video steht bisher nur ihr Ende")
    return tr("Aufnahmedatum aus dem Dateinamen in EXIF/Container-Metadaten schreiben")


def _image_conversion_description(result: AnalysisResult, settings: AppSettings) -> str:
    """Return a source-specific image conversion description."""
    suffix = result.item.suffix
    if suffix in JPEG_EXTENSIONS:
        return tr("JPEG bleibt JPEG, neu gespeichert mit Qualität {quality}").format(
            quality=settings.images.jpeg_quality
        )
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


def rename_target(
    result: AnalysisResult,
    settings: AppSettings,
    extension: str,
    reserved: ReservedNames,
) -> Path | None:
    """Build the final timestamp-based target path."""
    local_dt = result.resolved.local_dt
    if local_dt is None or result.resolved.local_date_only:
        return None
    source = result.item.path
    stem = Path(file_stem(settings.metadata.rename_format, result, local_dt))
    if result.was_processed or _ends_with(source.parent, stem.parent):
        # The file is in the subfolder already, if the pattern has one.
        stem = Path(stem.name)
    microsecond = local_dt.microsecond if settings.metadata.rename_collision_use_subsec else 0
    return reserved.reserve(source.parent / f"{stem}{extension}", source, microsecond)


def _ends_with(folder: Path, subfolder: Path) -> bool:
    """Return whether the last parts of a folder are the given subfolder."""
    parts = subfolder.parts
    return bool(parts) and folder.parts[-len(parts) :] == parts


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
    differences = _minor_differences(result.item.path, target)
    if not differences:
        return [_action(result, ActionKind.RENAME, tr("Umbenennen zu {name}").format(name=target.name), target)]
    description = tr("Umbenennen zu {name} (nur {differences})").format(
        name=target.name, differences=", ".join(differences)
    )
    return [replace(_action(result, ActionKind.RENAME, description, target), is_minor=True)]


def _minor_differences(source: Path, target: Path) -> list[str]:
    """Name what changes in a file name, or return nothing if it is more than a detail.

    Another extension is one, because it follows from the step that encodes the file.
    """
    seconds = _seconds_between_stems(source.stem, target.stem)
    if source.parent != target.parent or seconds is None or seconds > _MINOR_SECONDS:
        return []
    has_other_extension = source.suffix.lower() != target.suffix.lower()
    differences = (
        (has_other_extension, tr("andere Endung")),
        (seconds > 0, tr("{seconds:.0f} s Unterschied").format(seconds=seconds)),
    )
    return [text for applies, text in differences if applies]


def _seconds_between_stems(before: str, after: str) -> float | None:
    """Return by how much the time in a name changes, or None if anything else changes too."""
    if before == after:
        return 0
    times = parse_filename_datetime(before), parse_filename_datetime(after)
    if None in times or times[0] == times[1] or _DIGIT.sub("0", before) != _DIGIT.sub("0", after):
        return None
    return abs(times[1] - times[0]).total_seconds()


def _plan_rename(result: AnalysisResult, settings: AppSettings, reserved: ReservedNames) -> MediaPlan:
    """Assign one rename-only target without changing the source format."""
    target = rename_target(result, settings, result.item.path.suffix, reserved)
    actions = [*_unwritten_time_notes(result), *_rename_actions(result, target)]
    return MediaPlan(analysis=result, actions=actions, final_path=target)


def finish_optional_renames(plans: list[MediaPlan], settings: AppSettings, reserved: ReservedNames) -> None:
    """Reserve names for manually selectable DONE files after all bulk targets."""
    if settings.metadata.apply_mode == ApplyMode.RENAME_ONLY:
        for index, plan in enumerate(plans):
            if plan.analysis.status == PlanStatus.DONE:
                plans[index] = _plan_rename(plan.analysis, settings, reserved)


def build_plans(
    results: list[AnalysisResult],
    settings: AppSettings,
    *,
    reserved: ReservedNames | None = None,
) -> list[MediaPlan]:
    """Plan a batch in discovery order, sharing reserved names across scan batches."""
    names = ReservedNames() if reserved is None else reserved
    plans = [_plan_item(result, settings, names) for result in results]
    if reserved is None:
        finish_optional_renames(plans, settings, names)
    return plans


def _plan_item(result: AnalysisResult, settings: AppSettings, reserved: ReservedNames) -> MediaPlan:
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
        return _plan_cleanup(result, description, review, *_place_actions(result, settings, result.item.path))
    if mode != ApplyMode.FULL_NORMALIZE:
        return _plan_cleanup(result, _metadata_normalize_description(settings), *_unwritten_time_notes(result))
    if result.status == PlanStatus.DONE:
        description = tr("Bereits von VMP verarbeitet; nur Cleanup (idempotent)")
        return _plan_cleanup(result, description, *_place_actions(result, settings, result.item.path))
    return _plan_full_normalize(result, settings, reserved)


def _place_actions(result: AnalysisResult, settings: AppSettings, target: Path | None) -> list[PlannedAction]:
    """Return the action that writes city and country, or nothing if there is nothing to write."""
    place = place_to_write(result, settings.metadata)
    if place is None:
        return []
    return [_action(result, ActionKind.WRITE_PLACE, tr("Ort eintragen: {place}").format(place=place), target)]


def _plan_cleanup(result: AnalysisResult, description: str, *further_actions: PlannedAction) -> MediaPlan:
    """Plan a metadata cleanup that keeps name and format."""
    path = result.item.path
    cleanup = _action(result, ActionKind.METADATA_NORMALIZE, description, path)
    return MediaPlan(analysis=result, actions=[*further_actions, cleanup], final_path=path)


def _unwritten_time_notes(result: AnalysisResult) -> list[PlannedAction]:
    """Point out that only Full normalize writes a corrected time."""
    if not result.has_corrected_time:
        return []
    return [_review_action(result, tr("Prüfen: Die korrigierte Aufnahmezeit wird in diesem Modus nicht geschrieben"))]


def _plan_full_normalize(result: AnalysisResult, settings: AppSettings, reserved: ReservedNames) -> MediaPlan:
    """Plan conversion, metadata normalization and rename of one file."""
    target = rename_target(result, settings, final_extension(result, settings), reserved)
    actions: list[PlannedAction] = []
    if needs_image_conversion(result, settings):
        description = _image_conversion_description(result, settings)
        actions.append(_action(result, ActionKind.IMAGE_CONVERT, description, target))
    if needs_video_transcode(result, settings):
        actions.extend(_video_actions(result, settings, target))
    if needs_filename_exif_write(result, settings):
        description = _filename_date_description(result)
        actions.append(_action(result, ActionKind.WRITE_EXIF_FROM_FILENAME, description, target))
    if result.before_correction is not None:
        description = describe_correction(result.before_correction.resolved, result.resolved)
        actions.append(_action(result, ActionKind.WRITE_CORRECTED_TIME, description, target))
    actions.extend(_place_actions(result, settings, target))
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
