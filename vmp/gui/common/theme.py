"""Bundled icons and style sheets, and a small tweak of the Qt style."""

from __future__ import annotations

from pathlib import Path
from string import Template

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QProxyStyle, QStyle

from .colors import COLOR_VALUES

# Milliseconds before a tooltip appears on hover. Lower than Qt's ~700ms default
# so the info/overlay hints show up a bit quicker.
TOOLTIP_WAKEUP_DELAY_MS = 250

# This file lives at vmp/gui/common/theme.py, so the
# package directory is three levels up. If this module ever moves to a
# different folder depth, this constant must be adjusted — tests/test_assets.py
# guards every referenced icon path and fails loudly on a mismatch.
_PACKAGE_DIR = Path(__file__).resolve().parents[2]


def app_icon_path() -> Path:
    """Return the application icon path (bundled with the package assets)."""
    return _PACKAGE_DIR / "assets" / "icon.png"


def asset_path(name: str) -> Path:
    """Return the path of a bundled asset (SVG icons in the package's assets dir)."""
    return _PACKAGE_DIR / "assets" / name


class FastTooltipStyle(QProxyStyle):
    """Proxy style that only shortens the tooltip wake-up delay.

    Wraps the application's existing style, so widget rendering is unchanged; it
    just returns a smaller value for the tooltip wake-up style hint.
    """

    def styleHint(self, hint, option=None, widget=None, returnData=None):  # type: ignore[override]
        if hint == QStyle.StyleHint.SH_ToolTip_WakeUpDelay:
            return TOOLTIP_WAKEUP_DELAY_MS
        return super().styleHint(hint, option, widget, returnData)


def asset_icon(name: str) -> QIcon:
    """Load a bundled SVG icon."""
    return QIcon(str(asset_path(name)))


def stylesheet(name: str) -> str:
    """Load a style sheet from ``assets/styles`` and fill in the colors."""
    template = Template(asset_path(f"styles/{name}").read_text(encoding="utf-8"))
    return template.substitute(COLOR_VALUES, check_icon=asset_path("check.svg").as_posix())
