"""Web view for the Leaflet pages of the map tools.

Importing this module requires QtWebEngine. Callers check
:func:`vmp.gui.common.map_provider.webengine_available` first and import it late.
"""

from __future__ import annotations

import json

from PyQt6.QtCore import QObject, QUrl
from PyQt6.QtWebChannel import QWebChannel
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineScript, QWebEngineSettings
from PyQt6.QtWebEngineWidgets import QWebEngineView

from ...core.logging_config import get_logger
from ...core.models import MapSettings
from ...map_providers import tile_layer_config
from .colors import color_values
from .theme import asset_path

LOGGER = get_logger(__name__)

_WEB_CHANNEL_URL = QUrl("qrc:///qtwebchannel/qwebchannel.js")


def allow_remote_content(settings: QWebEngineSettings) -> None:
    """Let a page loaded from disk fetch the Leaflet scripts and map tiles."""
    for attribute in (
        QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls,
        QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls,
        QWebEngineSettings.WebAttribute.JavascriptEnabled,
    ):
        settings.setAttribute(attribute, True)


def _startup_script() -> QWebEngineScript:
    """Return an empty script that will share the page's variables and run before it."""
    script = QWebEngineScript()
    script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
    script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
    return script


class _LoggingPage(QWebEnginePage):
    """Forwards the JavaScript console to the log file."""

    def javaScriptConsoleMessage(self, level, message, line, source) -> None:
        LOGGER.info("Map JS [%s] %s:%s - %s", level, source, line, message)


class LeafletView(QWebEngineView):
    """Shows a page from ``assets/maps`` that talks to Python through an object named ``bridge``."""

    def __init__(self, page_name: str, bridge: QObject, map_settings: MapSettings) -> None:
        super().__init__()
        self._map_settings = map_settings
        page = _LoggingPage(self)
        allow_remote_content(page.settings())
        web_channel_script = _startup_script()
        web_channel_script.setSourceUrl(_WEB_CHANNEL_URL)
        constants_script = _startup_script()
        constants_script.setSourceCode(
            f"const COLORS = {json.dumps(color_values())};\n"
            f"const INITIAL_TILES = {json.dumps(tile_layer_config(map_settings))};"
        )
        page.scripts().insert([web_channel_script, constants_script])
        channel = QWebChannel(page)
        channel.registerObject("bridge", bridge)
        page.setWebChannel(channel)
        self.setPage(page)
        self.loadFinished.connect(self._log_load_result)
        self.load(QUrl.fromLocalFile(str(asset_path(f"maps/{page_name}"))))

    @staticmethod
    def _log_load_result(ok: bool) -> None:
        """Record whether the page itself could be loaded."""
        if ok:
            LOGGER.info("Map page loaded")
        else:
            LOGGER.warning("Map page could not be loaded")

    def call(self, function: str, *arguments: object) -> None:
        """Call a JavaScript function of the page with JSON-compatible arguments."""
        self.page().runJavaScript(f"{function}({', '.join(map(json.dumps, arguments))});")

    def apply_provider(self) -> None:
        """Switch to the tile provider selected in the settings."""
        self.call("setTileProvider", tile_layer_config(self._map_settings))
