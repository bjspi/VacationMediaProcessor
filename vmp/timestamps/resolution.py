"""Decides on the capture time of a file: local time, UTC, timezone offset and confidence."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from ..core.i18n import tr
from ..core.models import FILENAME_SOURCE, Confidence, MediaItem, MediaKind, RawMetadata, ResolvedTimestamp
from .candidates import (
    FILENAME_DATETIME_LABEL,
    TimeCandidate,
    TimeRole,
    choose_best,
    choose_best_local,
    choose_best_utc,
    is_utc_biased_key,
)
from .evidence import (
    InferredTime,
    TimeEvidence,
    gather_evidence,
    infer_local_utc_offset_from_spread,
    is_plausible_timezone_offset,
    maybe_derive_offset,
    seconds_between,
)
from .parsing import has_samsung_tags, nearest_timezone_offset, parse_duration_seconds, parse_tag_datetime

# A container date counts as "end of recording" when subtracting the clip length lands
# within the drift of a real timezone and explains at least that much the start could not.
_CLIP_END_DRIFT_SECONDS = 5.0

_FILE_DATE_TAG = "System:FileModifyDate"
# File systems store times with up to two seconds of rounding.
_FILE_DATE_TOLERANCE_SECONDS = 2


@dataclass(slots=True)
class _Resolution:
    """Working state while the resolution steps fill in the missing parts."""

    local_dt: datetime | None = None
    utc_dt: datetime | None = None
    offset: timedelta | None = None
    date_only: bool = False
    local_sources: tuple[str, ...] = ()
    utc_sources: tuple[str, ...] = ()
    offset_sources: tuple[str, ...] = ()
    recording_end: datetime | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def is_complete(self) -> bool:
        """Return True when local time, UTC and a non-zero offset are all known."""
        return (
            self.local_dt is not None
            and self.utc_dt is not None
            and self.offset is not None
            and is_plausible_timezone_offset(self.offset)
        )

    def adopt(self, inferred: InferredTime) -> None:
        """Take over a complete inference."""
        self.local_dt, self.utc_dt, self.offset = inferred.local_dt, inferred.utc_dt, inferred.offset
        self.local_sources = inferred.local_sources
        self.utc_sources = inferred.utc_sources
        self.offset_sources = inferred.offset_sources

    def set_offset(self, offset: timedelta) -> None:
        """Set a calculated offset, crediting the values it was calculated from."""
        self.offset = offset
        self.offset_sources = self.offset_sources or self.local_sources or self.utc_sources


def resolve_timestamp(
    item: MediaItem,
    metadata: RawMetadata,
    tolerance_seconds: int,
    evidence: TimeEvidence | None = None,
) -> ResolvedTimestamp:
    """Resolve canonical local time, offset, UTC time, confidence, and evidence.

    Each step only fills in or corrects what the previous ones left open, from the most
    direct evidence (capture tags) to the weakest (a date in the filename).
    """
    evidence = evidence or gather_evidence(metadata, item.kind, tolerance_seconds)
    candidates = evidence.candidates
    best_local = choose_best_local(candidates, item.kind)
    best_utc = choose_best_utc(candidates)
    state = _Resolution()

    _apply_inference(state, evidence.inferred, best_local)
    _apply_best_candidates(state, best_local, choose_best(candidates, TimeRole.OFFSET), best_utc)
    _read_filename_as_utc(state, best_local, best_utc, tolerance_seconds)
    _complete_from_known_parts(state, item.kind, tolerance_seconds)
    _complete_from_container_date(state, metadata.tags)
    _apply_spread(state, infer_local_utc_offset_from_spread(candidates, best_utc, tolerance_seconds), best_local)
    _apply_date_only(state, choose_best(candidates, TimeRole.DATE_ONLY))
    is_clip_end = item.kind == MediaKind.VIDEO and _correct_end_of_recording(state, metadata.tags)
    _correct_end_of_samsung_recording(state, item.kind, metadata.tags)
    _align_utc_with_local(state)
    return _finish(state, item.kind, best_utc, is_clip_end, tolerance_seconds)


def _contradicts_capture_tag(local_dt: datetime, best_local: TimeCandidate | None) -> bool:
    """Return True when a deduced local time disagrees with a real capture-time tag.

    Deduction pairs any two values whose difference happens to look like a timezone, so
    a photo edited an hour after capture (DateTimeOriginal 12:00 + ModifyDate 13:00)
    would otherwise get the edit time. Only the filename may be overruled.
    """
    return best_local is not None and best_local.label != FILENAME_DATETIME_LABEL and best_local.dt != local_dt


def _apply_inference(state: _Resolution, inferred: InferredTime | None, best_local: TimeCandidate | None) -> None:
    """Start from the relation between all datetime values, unless a capture tag disagrees."""
    if inferred is None:
        return
    if _contradicts_capture_tag(inferred.local_dt, best_local):
        state.notes.append("Ignored cross-value LOCAL/UTC inference because it contradicts a real capture-time tag.")
        return
    state.adopt(inferred)
    state.notes.append("Derived canonical LOCAL/UTC/OFFSET from all parsed datetime values.")


def _apply_best_candidates(
    state: _Resolution,
    best_local: TimeCandidate | None,
    best_offset: TimeCandidate | None,
    best_utc: TimeCandidate | None,
) -> None:
    """Fill gaps from the most trusted local, offset and UTC tags."""
    if best_local is not None:
        if state.local_dt is None:
            state.local_dt = best_local.dt
            state.local_sources = best_local.source_tags
        if best_local.label == FILENAME_DATETIME_LABEL:
            state.notes.append("Using filename datetime as local time source.")
        if state.offset is None and best_local.offset is not None:
            state.offset = best_local.offset
            state.offset_sources = best_local.source_tags
            state.notes.append(f"Offset embedded in {best_local.label}.")
    if state.offset is None and best_offset is not None:
        state.offset = best_offset.offset
        state.offset_sources = best_offset.source_tags
    if best_local is not None and best_local.offset:
        # The capture tag states its own zone. Container dates of a clip edited on the
        # phone hold the time of the export instead.
        state.utc_dt = best_local.dt - best_local.offset
        state.utc_sources = best_local.source_tags
    elif best_utc is not None:
        state.utc_dt = best_utc.dt
        state.utc_sources = best_utc.source_tags


def _read_filename_as_utc(
    state: _Resolution,
    best_local: TimeCandidate | None,
    best_utc: TimeCandidate | None,
    tolerance_seconds: int,
) -> None:
    """Calculate the local time when the filename repeats UTC although the zone is known not to be UTC."""
    if best_local is None or best_utc is None or not state.offset:
        return
    is_from_filename = best_local.label == FILENAME_DATETIME_LABEL and state.local_dt == best_local.dt
    if is_from_filename and seconds_between(best_local.dt, best_utc.dt) <= tolerance_seconds:
        state.local_dt, state.local_sources = best_utc.dt + state.offset, best_utc.source_tags
        state.utc_dt, state.utc_sources = best_utc.dt, best_utc.source_tags
        state.notes.append("The filename holds UTC; derived local time from UTC plus offset.")


def _complete_from_known_parts(state: _Resolution, kind: MediaKind, tolerance_seconds: int) -> None:
    """Calculate the missing one of local time, UTC and offset from the other two."""
    if state.local_dt is None and state.utc_dt is not None and state.offset is not None and kind == MediaKind.VIDEO:
        state.local_dt = state.utc_dt + state.offset
        state.local_sources = state.utc_sources or state.offset_sources
        state.notes.append("Derived local time from UTC plus offset.")
    if state.local_dt is not None and state.utc_dt is None and state.offset is not None:
        state.utc_dt = state.local_dt - state.offset
        state.utc_sources = state.local_sources or state.offset_sources
        state.notes.append("Derived UTC from local time plus offset.")
    if state.local_dt is not None and state.utc_dt is not None:
        derived = maybe_derive_offset(state.local_dt, state.utc_dt, tolerance_seconds)
        # A stated offset is a fact and a derived one a guess; only the default +00:00 is weaker.
        if derived is not None and not state.offset and derived != state.offset:
            state.set_offset(derived)
            state.notes.append("Derived offset from local time minus UTC.")


def _complete_from_container_date(state: _Resolution, tags: dict[str, Any]) -> None:
    """Handle action cameras and messengers, which store nothing but a UTC container date."""
    if state.local_dt is not None or state.utc_dt is None or state.offset is not None:
        return
    offset = _offset_from_file_date(tags, state.utc_dt)
    if offset is not None:
        state.local_dt, state.local_sources = state.utc_dt + offset, (*state.utc_sources, _FILE_DATE_TAG)
        state.offset, state.offset_sources = offset, (_FILE_DATE_TAG,)
        state.notes.append("Derived the timezone from the file date, which lies exactly a timezone from UTC.")
        return
    # The best time available, but its timezone is unknown, so claim neither UTC nor offset.
    state.local_dt, state.local_sources = state.utc_dt, state.utc_sources
    state.utc_dt, state.utc_sources = None, ()
    state.notes.append("Single datetime without offset treated as local time.")


def _offset_from_file_date(tags: dict[str, Any], utc_dt: datetime) -> timedelta | None:
    """Return the timezone between a UTC date and the wall clock of the file date.

    Camera cards and phone exports date the file with the local time of the recording.
    A file date that is the same instant as the UTC date proves nothing: its wall clock
    only shows the timezone of this computer.
    """
    parsed = parse_tag_datetime(str(tags.get(_FILE_DATE_TAG, "")))
    if parsed is None:
        return None
    wall_clock, computer_offset = parsed
    offset, drift_seconds = nearest_timezone_offset((wall_clock - utc_dt).total_seconds())
    is_same_instant = offset == computer_offset
    if is_same_instant or drift_seconds > _FILE_DATE_TOLERANCE_SECONDS or not is_plausible_timezone_offset(offset):
        return None
    return offset


def _apply_spread(state: _Resolution, inferred: InferredTime | None, best_local: TimeCandidate | None) -> None:
    """Fall back to the outermost datetime values while anything is still missing."""
    if inferred is None:
        return
    if _contradicts_capture_tag(inferred.local_dt, best_local):
        state.notes.append("Ignored datetime spread inference because it contradicts a real capture-time tag.")
    elif not state.is_complete:
        state.adopt(inferred)
        state.notes.append("Inferred local/UTC/offset from datetime spread and UTC-tag alignment.")


def _apply_date_only(state: _Resolution, date_only: TimeCandidate | None) -> None:
    """Use the bare date in the filename when there is no capture time at all."""
    if state.local_dt is not None or date_only is None:
        return
    state.local_dt = date_only.dt
    state.local_sources = date_only.source_tags
    state.date_only = True
    state.notes.append("Only a date could be extracted from the filename.")


def _correct_end_of_recording(state: _Resolution, tags: dict[str, Any]) -> bool:
    """Shift UTC to the capture start when the container holds the end of the clip.

    Samsung (and similar) write the container date when the recording is finalized, in
    UTC, while the filename holds the start in local time. The clip length tells: if
    only the shifted container date lands on a real timezone, it was the end. The end of a
    clip of a few seconds could also be the start by a clock that is off, unless the phone
    is known to store the end.
    """
    duration = parse_duration_seconds(tags)
    if state.local_dt is None or state.utc_dt is None or duration is None:
        return False
    offset_from_start = (state.local_dt - state.utc_dt).total_seconds()
    _, drift_as_start = nearest_timezone_offset(offset_from_start)
    offset, drift_as_end = nearest_timezone_offset(offset_from_start + duration)
    gain = drift_as_start - drift_as_end
    explains_more = gain > 0 if has_samsung_tags(tags) else gain >= _CLIP_END_DRIFT_SECONDS
    if drift_as_end > _CLIP_END_DRIFT_SECONDS or not explains_more or not is_plausible_timezone_offset(offset):
        return False
    if set(state.local_sources) == {FILENAME_SOURCE}:
        state.recording_end = state.utc_dt + offset
    state.utc_dt = state.local_dt - offset
    state.set_offset(offset)
    state.notes.append("Container timestamp is end-of-recording; corrected UTC to capture start using video duration.")
    return True


def _correct_end_of_samsung_recording(state: _Resolution, kind: MediaKind, tags: dict[str, Any]) -> None:
    """Calculate the start of a renamed Samsung clip, whose only date is the end of the recording."""
    duration = parse_duration_seconds(tags)
    is_from_container = state.utc_dt is not None and all(map(is_utc_biased_key, state.local_sources))
    if kind != MediaKind.VIDEO or state.local_dt is None or duration is None or not is_from_container:
        return
    if has_samsung_tags(tags):
        state.recording_end = state.local_dt
        state.local_dt -= timedelta(seconds=round(duration))
        state.notes.append("Samsung dates a clip with the end of the recording; subtracted the video duration.")


def _align_utc_with_local(state: _Resolution) -> None:
    """Make local time and UTC name the same moment.

    A container or satellite clock that is a few seconds off is good enough to tell the
    zone. Written as UTC, it would contradict the local time in the same file.
    """
    if state.local_dt is not None and state.offset is not None and not state.date_only:
        state.utc_dt = state.local_dt - state.offset


def _finish(
    state: _Resolution,
    kind: MediaKind,
    best_utc: TimeCandidate | None,
    is_clip_end: bool,
    tolerance_seconds: int,
) -> ResolvedTimestamp:
    """Rate the resolved values and describe where they came from."""
    warnings = [] if state.local_dt is not None else ["No usable local capture datetime could be resolved."]
    confidence = _base_confidence(state)
    source = ", ".join(dict.fromkeys(state.local_sources)) or "unresolved"
    if kind == MediaKind.VIDEO and FILENAME_SOURCE in state.local_sources and not state.date_only:
        # A filename start time is confirmed when a real container date agrees with it,
        # either directly or after moving it back by the clip length.
        if is_clip_end:
            confidence = Confidence.HIGH
            source += tr(" (passt zu Ende und Länge des Videos)")
            state.notes.append("Filename start time corroborated by container end minus duration.")
        elif _container_confirms_start(state, best_utc, tolerance_seconds):
            confidence = Confidence.HIGH
            source += tr(" (passt zum Datum im Video)")
            state.notes.append("Filename start time corroborated by container timestamp.")
        else:
            confidence = Confidence.HIGH if confidence == Confidence.MEDIUM else Confidence.MEDIUM
            state.notes.append("Android filename pattern treated as authoritative local time.")
    return ResolvedTimestamp(
        local_dt=state.local_dt,
        utc_dt=state.utc_dt,
        offset=state.offset,
        confidence=confidence,
        source=source,
        warnings=warnings,
        notes=state.notes,
        local_date_only=state.date_only,
        local_sources=state.local_sources,
        offset_sources=state.offset_sources,
        utc_sources=state.utc_sources,
        recording_end=state.recording_end,
    )


def _base_confidence(state: _Resolution) -> Confidence:
    """Rate a resolution by how much of it is known."""
    if state.local_dt is None:
        return Confidence.ZERO
    if state.date_only:
        return Confidence.LOW
    if state.offset is not None and state.utc_dt is not None:
        return Confidence.HIGH
    return Confidence.MEDIUM


def _container_confirms_start(state: _Resolution, best_utc: TimeCandidate | None, tolerance_seconds: int) -> bool:
    """Return True when the container's own UTC date matches the resolved start time."""
    if best_utc is None or best_utc.dt is None or state.local_dt is None or state.offset is None:
        return False
    return seconds_between(best_utc.dt, state.local_dt - state.offset) <= tolerance_seconds
