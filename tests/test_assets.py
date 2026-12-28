"""Guard tests for bundled asset paths.

Paths computed relative to ``__file__`` break silently when a module moves to
a different folder depth — every icon path the GUI references must resolve to
an existing file, independent of where the helpers live.
"""

from __future__ import annotations

import unittest

from vmp.gui.common.colors import use_dark_colors
from vmp.gui.common.icons import Icon
from vmp.gui.common.theme import app_icon_path, asset_path, stylesheet

REFERENCED_ASSETS = ("check.svg", "chevron.svg", "chevron_right.svg", *(f"icons/{icon}.svg" for icon in Icon))


class AssetPathTests(unittest.TestCase):
    def test_app_icon_exists(self) -> None:
        self.assertTrue(app_icon_path().is_file(), f"app icon missing: {app_icon_path()}")

    def test_all_referenced_assets_exist(self) -> None:
        for name in REFERENCED_ASSETS:
            with self.subTest(asset=name):
                path = asset_path(name)
                self.assertTrue(path.is_file(), f"asset missing: {path}")

    def test_stylesheet_uses_only_known_colors_and_differs_by_design(self) -> None:
        self.addCleanup(use_dark_colors, False)
        styles = []
        for is_dark in (False, True):
            use_dark_colors(is_dark)
            styles.append(stylesheet())
            self.assertNotIn("$", styles[-1])
        self.assertNotEqual(*styles)


if __name__ == "__main__":
    unittest.main()
