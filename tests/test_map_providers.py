"""Tests for the centralized map provider configuration."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PyQt6.QtWidgets import QApplication

from vmp.core.models import AppSettings, MapSettings
from vmp.core.settings import load_settings, save_settings, settings_from_payload
from vmp.gui.common.map_provider import MapProviderSwitch
from vmp.gui.settings import SettingsDialog
from vmp.map_providers import tile_layer_config, usable_provider


class MapProviderConfigurationTests(unittest.TestCase):
    def test_provider_definitions_generate_expected_leaflet_configuration(self) -> None:
        osm = tile_layer_config(MapSettings(provider="osm"))
        mapy = tile_layer_config(MapSettings(provider="mapy", mapy_api_key="a b&c"))

        self.assertEqual(osm["url"], "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png")
        self.assertEqual(osm["options"]["maxZoom"], 19)
        self.assertEqual(mapy["url"], "https://api.mapy.com/v1/maptiles/basic/256/{z}/{x}/{y}?apikey={apikey}")
        self.assertEqual(mapy["options"]["apikey"], "a%20b%26c")

    def test_missing_mapy_key_or_unknown_provider_falls_back_to_osm(self) -> None:
        for provider in ("mapy", "mapy_aerial", "not-a-provider"):
            with self.subTest(provider=provider):
                self.assertEqual(usable_provider(MapSettings(provider=provider)).id, "osm")


class MapSettingsPersistenceTests(unittest.TestCase):
    def test_old_settings_without_map_section_default_to_osm(self) -> None:
        loaded = settings_from_payload({"recursive": False})
        self.assertEqual(loaded.maps.provider, "osm")
        self.assertEqual(loaded.maps.mapy_api_key, "")

    def test_mapy_api_key_round_trips(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_file = root / "settings.json"
            with (
                patch("vmp.core.settings.settings_dir", return_value=root),
                patch("vmp.core.settings.settings_path", return_value=settings_file),
                patch("vmp.core.settings.fallback_settings_path", return_value=root / "fallback.json"),
            ):
                original = AppSettings(maps=MapSettings(provider="mapy", mapy_api_key="secret-key"))
                save_settings(original)
                loaded = load_settings()
        self.assertEqual(loaded.maps.provider, "mapy")
        self.assertEqual(loaded.maps.mapy_api_key, "secret-key")


class MapProviderWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_tool_combo_updates_shared_settings_and_calls_common_callback(self) -> None:
        settings = MapSettings()
        changed = Mock()
        combo = MapProviderSwitch(settings)
        combo.switched.connect(changed)
        combo.setCurrentIndex(combo.findData("opentopo"))

        self.assertEqual(settings.provider, "opentopo")
        changed.assert_called_once_with()

    def test_provider_selected_in_one_tool_is_preselected_in_the_next(self) -> None:
        shared = MapSettings(mapy_api_key="configured-key")
        lasso_combo = MapProviderSwitch(shared)
        lasso_combo.setCurrentIndex(lasso_combo.findData("mapy"))

        gps_combo = MapProviderSwitch(shared)

        self.assertEqual(shared.provider, "mapy")
        self.assertEqual(gps_combo.currentData(), "mapy")

    def test_settings_dialog_rejects_mapy_without_key(self) -> None:
        settings = AppSettings()
        dialog = SettingsDialog(settings)
        dialog.maps.provider_combo.setCurrentIndex(dialog.maps.provider_combo.findData("mapy"))
        with (
            patch("vmp.gui.settings.dialog.QMessageBox.warning") as warning,
            patch("vmp.gui.settings.dialog.save_settings") as save_mock,
        ):
            dialog.save()

        warning.assert_called_once()
        save_mock.assert_not_called()
        self.assertEqual(settings.maps.provider, "osm")

    def test_settings_dialog_saves_mapy_key_and_provider(self) -> None:
        settings = AppSettings()
        dialog = SettingsDialog(settings)
        dialog.maps.provider_combo.setCurrentIndex(dialog.maps.provider_combo.findData("mapy"))
        dialog.maps.api_key_edit.setText("configured-key")
        with patch("vmp.gui.settings.dialog.save_settings") as save_mock:
            dialog.save()

        self.assertEqual(settings.maps.provider, "mapy")
        self.assertEqual(settings.maps.mapy_api_key, "configured-key")
        save_mock.assert_called_once_with(settings)

    def test_settings_dialog_enables_same_key_for_mapy_aerial(self) -> None:
        dialog = SettingsDialog(AppSettings())
        dialog.maps.provider_combo.setCurrentIndex(dialog.maps.provider_combo.findData("mapy_aerial"))

        self.assertTrue(dialog.maps.api_key_edit.isEnabled())


if __name__ == "__main__":
    unittest.main()
