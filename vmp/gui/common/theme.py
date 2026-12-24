"""The design of the app: light or dark, bundled files, the style sheet and a small tweak of the Qt style."""

from __future__ import annotations

from pathlib import Path
from string import Template

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication, QProxyStyle, QStyle

from .colors import Color, color_values, use_dark_colors

# Milliseconds before a tooltip appears on hover. Lower than Qt's ~700ms default
# so the info/overlay hints show up a bit quicker.
TOOLTIP_WAKEUP_DELAY_MS = 250

# This file lives at vmp/gui/common/theme.py, so the
# package directory is three levels up. If this module ever moves to a
# different folder depth, this constant must be adjusted — tests/test_assets.py
# guards every referenced icon path and fails loudly on a mismatch.
_PACKAGE_DIR = Path(__file__).resolve().parents[2]

_COLOR_SCHEMES = {
    "auto": Qt.ColorScheme.Unknown,
    "light": Qt.ColorScheme.Light,
    "dark": Qt.ColorScheme.Dark,
}
_PALETTE_COLORS = {
    QPalette.ColorRole.Window: Color.WINDOW,
    QPalette.ColorRole.WindowText: Color.TEXT,
    QPalette.ColorRole.Base: Color.SURFACE,
    QPalette.ColorRole.AlternateBase: Color.SURFACE_SOFT,
    QPalette.ColorRole.Text: Color.TEXT,
    QPalette.ColorRole.PlaceholderText: Color.TEXT_FAINT,
    QPalette.ColorRole.Button: Color.CONTROL,
    QPalette.ColorRole.ButtonText: Color.TEXT,
    QPalette.ColorRole.Highlight: Color.SELECTION,
    QPalette.ColorRole.HighlightedText: Color.TEXT_STRONG,
    QPalette.ColorRole.Link: Color.ACCENT,
}


def app_icon_path() -> Path:
    """Return the application icon path (bundled with the package assets)."""
    return _PACKAGE_DIR / "assets" / "icon.png"


def asset_path(name: str) -> Path:
    """Return the path of a bundled file."""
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


def apply_design(app: QApplication, preference: str) -> None:
    """Use the light or dark design, or with ``auto`` the one Windows uses."""
    hints = app.styleHints()
    if hasattr(hints, "setColorScheme"):  # Since Qt 6.8; also colors the title bars.
        hints.setColorScheme(_COLOR_SCHEMES[preference])
    is_dark = preference == "dark" or (preference == "auto" and hints.colorScheme() == Qt.ColorScheme.Dark)
    use_dark_colors(is_dark)
    app.setPalette(_palette())


def stylesheet() -> str:
    """Return the style sheet with the colors of the current design."""
    template = Template(asset_path("styles/main.qss").read_text(encoding="utf-8"))
    return template.substitute(
        color_values(),
        check_icon=asset_path("check.svg").as_posix(),
        chevron_icon=asset_path("chevron.svg").as_posix(),
    )


def _palette() -> QPalette:
    """Color whatever the style sheet does not reach, such as the lists of combo boxes."""
    palette = QPalette()
    for role, color in _PALETTE_COLORS.items():
        palette.setColor(role, QColor(color.css))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(Color.TEXT_DISABLED.css))
    return palette
