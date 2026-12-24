"""Asks once a week whether to download a newer ExifTool (main window mixin)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from PyQt6.QtWidgets import QApplication, QCheckBox, QMessageBox, QPushButton

from ...core.i18n import tr
from ...core.logging_config import get_logger
from ...core.models import AppSettings
from ...core.processes import resolve_executable
from ...tools.exiftool_release import ExifToolRelease
from ..common.exiftool_update import BackgroundUpdate

LOGGER = get_logger(__name__)

_CHECK_INTERVAL = timedelta(days=7)


def is_check_due(settings: AppSettings, today: date) -> bool:
    """Return whether the last automatic check was long enough ago."""
    if not settings.exiftool_update_check:
        return False
    try:
        last_check = date.fromisoformat(settings.exiftool_update_checked_on)
    except ValueError:
        return True
    return not last_check <= today < last_check + _CHECK_INTERVAL


class UpdateReminderMixin:
    """Compares the configured ExifTool with the newest one and offers a download."""

    def check_for_exiftool_update(self) -> None:
        """Look for a newer version in the background, if it is time to. Without a connection, nothing happens."""
        if not is_check_due(self.settings_model, datetime.now().date()):
            return
        self._exiftool_lookup = BackgroundUpdate()
        self._exiftool_lookup.checked.connect(self._on_exiftool_checked)
        self._exiftool_lookup.check(self.settings_model.tools.exiftool)

    def _on_exiftool_checked(self, installed: str | None, release: ExifToolRelease) -> None:
        """Offer a newer version, unless the user is already busy; then the next start asks."""
        if self._has_running_work() or QApplication.activeModalWidget() is not None:
            return
        self.settings_model.exiftool_update_checked_on = datetime.now().date().isoformat()
        if release.is_newer_than(installed) and self._wants_exiftool(installed, release):
            self.install_exiftool(release)

    def _wants_exiftool(self, installed: str | None, release: ExifToolRelease) -> bool:
        """Ask whether to download the new version; the user may also turn the question off."""
        LOGGER.info("ExifTool %s is available, configured is %s", release.version, installed)
        question = QMessageBox(self)
        question.setIcon(QMessageBox.Icon.Question)
        question.setWindowTitle(tr("ExifTool-Update"))
        question.setText(tr("ExifTool {version} ist verfügbar. Herunterladen?").format(version=release.version))
        question.setInformativeText(self._exiftool_update_details(installed))
        never_again = QCheckBox(tr("Nicht mehr automatisch suchen"))
        question.setCheckBox(never_again)
        download = question.addButton(tr("Herunterladen"), QMessageBox.ButtonRole.AcceptRole)
        later = QPushButton(tr("Später"))
        later.setObjectName("ghostButton")
        question.addButton(later, QMessageBox.ButtonRole.RejectRole)
        question.exec()
        self.settings_model.exiftool_update_check = not never_again.isChecked()
        return question.clickedButton() is download

    def _exiftool_update_details(self, installed: str | None) -> str:
        """Say what is in use now and that it stays as it is."""
        own_copy = tr("Die neue Version wird nur für dieses Programm geladen.")
        configured = self.settings_model.tools.exiftool
        if installed is None:
            return own_copy
        unchanged = tr("Deine Version {version} bleibt unverändert:\n{path}").format(
            version=installed, path=resolve_executable(configured) or configured
        )
        return f"{own_copy} {unchanged}"
