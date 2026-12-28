"""The colors of the user interface, named by what they are used for.

Style sheets refer to them as ``$border`` (see :mod:`vmp.gui.common.theme`), map pages as
``var(--border)`` or ``COLORS.border`` (see ``assets/maps/map.js``), and code that paints as
``Color.BORDER.css``. All of them get the shade for the design that is in use.
"""

from __future__ import annotations

from enum import Enum
from typing import NamedTuple

_is_dark = False


class Shades(NamedTuple):
    """One color in both designs."""

    light: str
    dark: str


class Color(Enum):
    """Every color of the app; code and style sheets never contain hex values of their own."""

    # Areas and controls
    WINDOW = Shades("#f4f6fa", "#10151d")
    SURFACE = Shades("#ffffff", "#18202b")
    SURFACE_SOFT = Shades("#fafbfd", "#1c2532")
    CONTROL = Shades("#eef2f8", "#232e3d")
    CONTROL_HOVER = Shades("#e3e9f3", "#2c394b")
    BORDER = Shades("#dbe2ec", "#2e3a4b")
    BORDER_SOFT = Shades("#e6ebf3", "#253040")
    BORDER_STRONG = Shades("#a9b6c8", "#4d5d73")

    # Text
    TEXT = Shades("#263244", "#d7dfeb")
    TEXT_STRONG = Shades("#0f1b2d", "#f3f7fc")
    TEXT_MUTED = Shades("#5f6f86", "#93a3b8")
    TEXT_FAINT = Shades("#728198", "#8494aa")
    TEXT_FADED = Shades("#9aa7b8", "#5f6f85")
    TEXT_DISABLED = Shades("#a3afc0", "#566479")

    # Blue: the main action, selection and links
    ACCENT = Shades("#0b74c4", "#38a5f5")
    ACCENT_HOVER = Shades("#0962a6", "#5cb7f8")
    ACCENT_DARK = Shades("#0a5590", "#9bd2fb")
    ACCENT_SOFT = Shades("#e6f3fd", "#17324a")
    ACCENT_BORDER = Shades("#bcdcf5", "#25506f")
    ACCENT_BORDER_HOVER = Shades("#86bfeb", "#3b7aa6")
    ON_ACCENT = Shades("#ffffff", "#06263d")
    SELECTION = Shades("#e3f1fd", "#1b3a55")

    # Signs on strong colors: knobs of switches, play marks, numbers on the map
    ON_COLOR = Shades("#ffffff", "#ffffff")

    # Ratings
    SUCCESS = Shades("#0c7f57", "#34c98e")
    WARNING = Shades("#b25708", "#f0a044")
    ERROR = Shades("#d02f3f", "#f4707b")
    ERROR_DARK = Shades("#7f1d1d", "#ff9aa2")

    # Areas that are dark in both designs
    TOOLTIP = Shades("#111827", "#2b3748")
    TOOLTIP_TEXT = Shades("#f8fafc", "#f3f7fc")
    TOOLTIP_CODE = Shades("#9bd2fb", "#9bd2fb")
    TOOLTIP_BORDER = Shades("#374151", "#45556b")
    LOG = Shades("#1e1e1e", "#0c1016")
    LOG_TEXT = Shades("#d4d4d4", "#c7d0dc")
    LOG_BORDER = Shades("#3c3c3c", "#2e3a4b")
    PHOTO_BACKGROUND = Shades("#111111", "#0a0d12")
    PHOTO_TEXT = Shades("#888888", "#8494aa")

    # Maps, whose tiles are light in both designs
    MARKER = Shades("#2f6fed", "#2f6fed")
    MARKER_HIGHLIGHT = Shades("#e0532f", "#e0532f")
    MARKER_FADED = Shades("#9aa6b2", "#9aa6b2")
    SHADOW = Shades("#00000077", "#00000077")

    @property
    def css(self) -> str:
        """Return the shade for the current design, as Qt and CSS understand it."""
        return self.value.dark if _is_dark else self.value.light


def use_dark_colors(is_dark: bool) -> None:
    """Choose the design; what is already on the screen has to be built again."""
    global _is_dark
    _is_dark = is_dark


def are_colors_dark() -> bool:
    """Return whether the dark design is in use."""
    return _is_dark


def color_values() -> dict[str, str]:
    """Return all current shades by the lower-case name that style sheets and map pages use."""
    return {name.lower(): color.css for name, color in Color.__members__.items()}
