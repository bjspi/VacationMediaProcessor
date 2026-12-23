"""Open files and helper programs outside the app and tell the user when that fails."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QMessageBox, QWidget

from ...core.i18n import tr
from ...core.logging_config import get_logger
from ...core.processes import launch_gui_tool, resolve_executable

LOGGER = get_logger(__name__)


def open_in_default_app(parent: QWidget, path: Path) -> None:
    """Open a file or folder with the program the system uses for it."""
    LOGGER.info("Opening with the default app: %s", path)
    if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
        QMessageBox.warning(parent, tr("Datei öffnen"), tr("Konnte Datei nicht öffnen:\n{path}").format(path=path))


def launch_helper_tool(parent: QWidget, executable: str, display_name: str, arguments: Sequence[str] = ()) -> None:
    """Launch a configured GUI tool without blocking the app."""
    configured = executable.strip()
    resolved = resolve_executable(configured) if configured else None
    if resolved is None:
        LOGGER.warning("Optional helper not found: %s executable=%s", display_name, executable)
        QMessageBox.warning(
            parent,
            display_name,
            tr("{display_name} wurde nicht gefunden. Bitte in Settings konfigurieren oder installieren.").format(
                display_name=display_name
            ),
        )
        return
    try:
        launch_gui_tool(resolved, list(arguments))
    except OSError as exc:
        LOGGER.exception("%s could not be launched", display_name)
        QMessageBox.critical(
            parent,
            display_name,
            tr("{display_name} konnte nicht gestartet werden:\n{error}").format(display_name=display_name, error=exc),
        )
