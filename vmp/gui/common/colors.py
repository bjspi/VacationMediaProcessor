"""The colors of the user interface, named by what they are used for.

Style sheets refer to them as ``$border`` (see :mod:`vmp.gui.common.theme`), map pages as
``var(--border)`` or ``COLORS.border`` (see ``assets/maps/map.js``).
"""

from __future__ import annotations

from enum import StrEnum


class Color(StrEnum):
    """Every color of the app; code and style sheets never contain hex values of their own."""

    # Areas and controls
    WINDOW = "#eef1f5"
    SURFACE = "#ffffff"
    SURFACE_SOFT = "#f8fafc"
    CONTROL = "#e8edf4"
    CONTROL_HOVER = "#dce3ee"
    DISABLED = "#c7ced8"
    BORDER = "#cfd6e3"
    BORDER_SOFT = "#d6dce6"
    BORDER_STRONG = "#8fa0b5"

    # Text
    TEXT = "#1f2937"
    TEXT_STRONG = "#111827"
    TEXT_MUTED = "#526071"
    TEXT_FAINT = "#667085"
    TEXT_DISABLED = "#7b8796"

    # Blue: selection, links and normal buttons
    ACCENT = "#2f6fed"
    ACCENT_HOVER = "#245fd4"
    ACCENT_DARK = "#1f4f9b"
    ACCENT_SOFT = "#e8f1ff"
    ACCENT_BORDER = "#b8cae8"
    ACCENT_BORDER_HOVER = "#86a8dd"
    SELECTION = "#dbeafe"

    # Teal: the main action of a window and its small helpers
    PRIMARY = "#0f766e"
    PRIMARY_HOVER = "#0b665f"
    PRIMARY_DARK = "#0f3f37"
    PRIMARY_SOFT = "#eef6f3"
    PRIMARY_SOFT_HOVER = "#dff0eb"
    PRIMARY_BORDER = "#bcd9d1"

    # Ratings
    SUCCESS = "#178c54"
    SUCCESS_HOVER = "#0f7a46"
    WARNING = "#b54708"
    ERROR = "#dc2626"
    ERROR_DARK = "#7f1d1d"

    # Dark areas
    TOOLTIP = "#111827"
    TOOLTIP_TEXT = "#f8fafc"
    TOOLTIP_BORDER = "#374151"
    LOG = "#1e1e1e"
    LOG_TEXT = "#d4d4d4"
    LOG_BORDER = "#3c3c3c"
    PHOTO_BACKGROUND = "#111111"
    PHOTO_TEXT = "#888888"

    # Maps
    MARKER = "#2f6fed"
    MARKER_HIGHLIGHT = "#e0532f"
    MARKER_FADED = "#9aa6b2"
    SHADOW = "#00000077"


# By the lower-case name that style sheets and map pages use.
COLOR_VALUES = {name.lower(): color.value for name, color in Color.__members__.items()}
