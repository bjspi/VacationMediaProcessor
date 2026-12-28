"""The design of the app: light or dark, bundled files, the style sheet and what it cannot do in Qt."""

from __future__ import annotations

from pathlib import Path
from string import Template

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication, QComboBox, QProxyStyle, QStyle, QStyleOption, QStyleOptionComplex, QWidget

from .colors import Color, color_values, use_dark_colors

# Milliseconds before a tooltip appears on hover. Lower than Qt's ~700ms default
# so the info/overlay hints show up a bit quicker.
TOOLTIP_WAKEUP_DELAY_MS = 250
_TOOLTIP_PADDING = 8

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


class AppStyle(QProxyStyle):
    """The Qt style of the system with other tooltips and lists of combo boxes.

    Only covers what the style sheet cannot do reliably; everything else looks as before.
    """

    def styleHint(self, hint, option=None, widget=None, returnData=None):  # type: ignore[override]
        """Show tooltips sooner."""
        if hint == QStyle.StyleHint.SH_ToolTip_WakeUpDelay:
            return TOOLTIP_WAKEUP_DELAY_MS
        return super().styleHint(hint, option, widget, returnData)

    def pixelMetric(
        self, metric: QStyle.PixelMetric, option: QStyleOption | None = None, widget: QWidget | None = None
    ) -> int:
        """Keep the text of tooltips away from the edge.

        Qt moves one tooltip from widget to widget and loses a padding of the style sheet on the way.
        """
        if metric == QStyle.PixelMetric.PM_ToolTipLabelFrameWidth:
            return _TOOLTIP_PADDING
        return super().pixelMetric(metric, option, widget)

    def subControlRect(
        self,
        control: QStyle.ComplexControl,
        option: QStyleOptionComplex | None,
        part: QStyle.SubControl,
        widget: QWidget | None = None,
    ) -> QRect:
        """Let the list of a combo box grow to the left until its longest entry fits."""
        area = super().subControlRect(control, option, part, widget)
        if part == QStyle.SubControl.SC_ComboBoxListBoxPopup and isinstance(widget, QComboBox):
            area.setLeft(min(area.left(), area.right() + 1 - _list_width(widget)))
        return area


def _list_width(combo: QComboBox) -> int:
    """Return the width at which the list of a combo box shows every entry in full."""
    entries = combo.view()
    entries.ensurePolished()
    width = entries.sizeHintForColumn(combo.modelColumn()) + entries.width() - entries.contentsRect().width()
    if combo.count() > combo.maxVisibleItems():
        width += entries.verticalScrollBar().sizeHint().width()
    return width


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
        submenu_icon=asset_path("chevron_right.svg").as_posix(),
    )


def _palette() -> QPalette:
    """Color whatever the style sheet does not reach, such as the lists of combo boxes."""
    palette = QPalette()
    for role, color in _PALETTE_COLORS.items():
        palette.setColor(role, QColor(color.css))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(Color.TEXT_DISABLED.css))
    return palette
