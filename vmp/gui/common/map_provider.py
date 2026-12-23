"""Shared Qt controls and WebEngine helpers for all map-based tools."""

from __future__ import annotations

from functools import cache

from PyQt6.QtCore import QSignalBlocker, pyqtSignal
from PyQt6.QtWidgets import QComboBox, QMessageBox

from ...core.i18n import tr
from ...core.logging_config import get_logger
from ...core.models import MapSettings
from ...map_providers import MAP_PROVIDERS, MapProvider, provider_by_id, usable_provider

LOGGER = get_logger(__name__)


@cache
def webengine_available() -> bool:
    """Return whether the optional QtWebEngine can be loaded."""
    try:
        import PyQt6.QtWebChannel
        import PyQt6.QtWebEngineWidgets  # noqa: F401
    except ImportError as exc:
        LOGGER.info("QtWebEngine unavailable, maps are disabled: %s", exc)
        return False
    return True


class MapProviderCombo(QComboBox):
    """Lists the map providers."""

    def __init__(self, selected: MapProvider) -> None:
        super().__init__()
        for provider in MAP_PROVIDERS:
            self.addItem(tr(provider.name), provider.id)
        self.select(selected)

    def select(self, provider: MapProvider) -> None:
        """Choose an entry."""
        self.setCurrentIndex(self.findData(provider.id))

    def selected(self) -> MapProvider:
        """Return the chosen provider."""
        return provider_by_id(self.currentData())


class MapProviderSwitch(MapProviderCombo):
    """Changes the provider of all map tools right away."""

    switched = pyqtSignal()

    def __init__(self, settings: MapSettings) -> None:
        super().__init__(usable_provider(settings))
        self._settings = settings
        settings.provider = self.selected().id
        self.currentIndexChanged.connect(self._switch)

    def _switch(self) -> None:
        """Store the choice, unless its API key is missing."""
        provider = self.selected()
        if provider.requires_api_key and not self._settings.mapy_api_key:
            QMessageBox.warning(
                self,
                tr("Mapy.com API-Key fehlt"),
                tr("Bitte den Mapy.com API-Key zuerst unter Settings > Karten eintragen."),
            )
            with QSignalBlocker(self):
                self.select(provider_by_id(self._settings.provider))
            return
        self._settings.provider = provider.id
        self.switched.emit()
