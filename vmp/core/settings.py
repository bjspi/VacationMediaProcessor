"""Load and save application settings."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import asdict, fields, is_dataclass, replace
from enum import Enum
from math import ceil, isfinite
from pathlib import Path
from typing import Any, TypeVar

from .models import AppSettings, ToolPaths

_Settings = TypeVar("_Settings")

_MINUTES_PER_HOUR = 60
# Older versions started the graphical program, which cannot convert in the background.
_FORMER_DEFAULT_CONVERTER = r"c:\program files\xnconvert\xnconvert.exe"


def settings_dir() -> Path:
    """Return the per-user settings directory."""
    base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    return base / "VacationMediaProcessor"


def settings_path() -> Path:
    """Return the JSON settings file path."""
    return settings_dir() / "settings.json"


def fallback_settings_path() -> Path:
    """Return a local fallback settings path for restricted environments."""
    return Path.cwd() / ".vmp_settings" / "settings.json"


def load_settings() -> AppSettings:
    """Load settings from disk, returning defaults when no file exists."""
    return settings_from_payload(_read_settings_payload())


def _read_settings_payload() -> dict[str, Any]:
    """Read the settings JSON, falling back to the local copy on any failure.

    A truncated/corrupt primary file must not silently reset the user's settings
    while an intact fallback copy exists — try both locations before defaulting.
    """
    for path in (settings_path(), fallback_settings_path()):
        if not path.exists():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict):
            return payload
    return {}


def settings_from_payload(payload: dict[str, Any]) -> AppSettings:
    """Build the settings from a parsed JSON file."""
    settings = _read_group(AppSettings(), payload)
    if settings.tools.xnconvert.lower() == _FORMER_DEFAULT_CONVERTER:
        settings.tools.xnconvert = ToolPaths().xnconvert
    if "theme" not in payload and not settings.table_hidden_columns:
        # Saved before the table was redesigned, which made some columns redundant.
        settings.table_hidden_columns = AppSettings().table_hidden_columns
    metadata = payload.get("metadata")
    if isinstance(metadata, dict) and "write_place" not in metadata and "PLACE" not in settings.table_hidden_columns:
        # Saved before places could be written. Their column appears together with the switch.
        settings.table_hidden_columns.append("PLACE")
    gps = settings.gps_repair
    # What needs no review must not be rejected by the stricter-looking review limits.
    gps.review_single_max_minutes = max(gps.review_single_max_minutes, gps.single_safe_minutes)
    gps.review_pair_max_distance_km = max(gps.review_pair_max_distance_km, gps.pair_safe_distance_km)
    gps.review_pair_max_hours = max(gps.review_pair_max_hours, ceil(gps.pair_safe_minutes / _MINUTES_PER_HOUR))
    return settings


def _read_group(defaults: _Settings, payload: object) -> _Settings:
    """Return a group of settings; whatever is missing or unusable keeps its default."""
    if not isinstance(payload, dict):
        return defaults
    values = {
        item.name: _read_value(payload[item.name], getattr(defaults, item.name), item.metadata)
        for item in fields(defaults)
        if item.name in payload
    }
    return replace(defaults, **values)


def _read_value(value: object, default: Any, metadata: Mapping[str, Any]) -> Any:
    """Return a stored value if it fits the setting, else the default."""
    if is_dataclass(default):
        return _read_group(default, value)
    if "range" in metadata:
        return _read_number(value, default, *metadata["range"])
    if isinstance(default, Enum):
        return type(default)(value) if value in set(type(default)) else default
    if value not in metadata.get("choices", (value,)):
        return default
    return value if isinstance(value, type(default)) else default


def _read_number(value: object, default: float, minimum: float, maximum: float) -> float:
    """Return a number of the same type as the default, moved into the allowed range."""
    if not isinstance(value, (int, float)) or not isfinite(value):
        return default
    return type(default)(min(max(value, minimum), maximum))


def write_atomic(path: Path, payload: str) -> None:
    """Write text via a temp file + rename so a crash cannot truncate the target."""
    temp_path = path.with_suffix(".json.tmp")
    temp_path.write_text(payload, encoding="utf-8")
    os.replace(temp_path, path)


def save_settings(settings: AppSettings) -> None:
    """Persist settings to disk."""
    payload = json.dumps(asdict(settings), indent=2)
    try:
        directory = settings_dir()
        directory.mkdir(parents=True, exist_ok=True)
        write_atomic(settings_path(), payload)
    except OSError:
        path = fallback_settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(path, payload)
