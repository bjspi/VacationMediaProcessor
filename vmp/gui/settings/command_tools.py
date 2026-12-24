"""Settings tab for the command line tools, with updates for ExifTool."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial

from PyQt6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ...core.i18n import tr
from ...core.models import AppSettings, ToolPaths
from ...core.processes import resolve_executable
from ...tools.exiftool_release import ExifToolRelease
from ..common.exiftool_update import BackgroundUpdate
from .base import Problem, SettingsTab


class CommandToolsTab(SettingsTab):
    """Paths of the command line tools the pipeline depends on."""

    def __init__(self, settings: AppSettings) -> None:
        super().__init__("CMD Tools", tr("Diese Tools braucht die Automatik zum Scannen und Verarbeiten."))
        self.exiftool_edit = self._add_path_row("ExifTool", settings.tools.exiftool)
        self.exiftool_update = ExifToolUpdateRow(self.exiftool_edit, settings.tools.exiftool_previous)
        self.form.addRow(self.exiftool_update)
        self.update_check_box = QCheckBox(tr("Jede Woche nach einem ExifTool-Update suchen und nachfragen"))
        self.update_check_box.setChecked(settings.exiftool_update_check)
        self.form.addRow(self.update_check_box)
        self.ffmpeg_edit = self._add_path_row("FFmpeg", settings.tools.ffmpeg)
        self.ffprobe_edit = self._add_path_row("FFprobe", settings.tools.ffprobe)
        self.xnconvert_edit = self._add_path_row("NConvert", settings.tools.xnconvert)

    def problem(self) -> Problem | None:
        """Do not let the user save while an update would still change the path."""
        if not self.exiftool_update.is_running():
            return None
        return Problem(
            tr("ExifTool-Update läuft"), tr("Bitte warte, bis das ExifTool-Update fertig ist, oder brich es ab.")
        )

    def store(self, settings: AppSettings) -> None:
        """Store the paths; an emptied field falls back to the lookup in PATH."""
        defaults = ToolPaths()
        settings.tools.exiftool = self.exiftool_edit.text().strip() or defaults.exiftool
        settings.tools.exiftool_previous = self.exiftool_update.previous
        settings.exiftool_update_check = self.update_check_box.isChecked()
        settings.tools.ffmpeg = self.ffmpeg_edit.text().strip() or defaults.ffmpeg
        settings.tools.ffprobe = self.ffprobe_edit.text().strip() or defaults.ffprobe
        settings.tools.xnconvert = self.xnconvert_edit.text().strip() or defaults.xnconvert


class ExifToolUpdateRow(QWidget):
    """Looks for a newer ExifTool, installs it and can go back to the one used before.

    The new version is only for this app; an ExifTool installed by the user is never changed.
    The row just fills in the path. As with all settings, saving the dialog makes the change
    permanent. ``previous`` is the path to go back to, empty if there is none.
    """

    def __init__(self, path_edit: QLineEdit, previous: str) -> None:
        super().__init__()
        self.previous = previous
        self._path_edit = path_edit
        self._is_running = False
        self._background = BackgroundUpdate()
        self._background.checked.connect(self._on_checked)
        self._background.progressed.connect(self._on_progress)
        self._background.installed.connect(self._on_installed)
        self._background.cancelled.connect(self._on_cancelled)
        self._background.failed.connect(self._offer_check)
        self._action: Callable[[], None] = self._check
        self._button = QPushButton()
        self._button.clicked.connect(lambda: self._action())
        self._back_button = QPushButton(tr("Zurück zur vorherigen Version"))
        self._back_button.clicked.connect(self._go_back)
        self._status = QLabel()
        self._status.setObjectName("sectionHint")
        self._status.setWordWrap(True)
        buttons = QHBoxLayout()
        buttons.addWidget(self._button)
        buttons.addWidget(self._back_button)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addLayout(buttons)
        layout.addWidget(self._status)
        self._offer_check("")

    def is_running(self) -> bool:
        """Return whether a check or an installation has not ended yet."""
        return self._is_running

    def cancel(self) -> None:
        """Stop a running check or installation."""
        if not self._is_running:
            return
        self._background.cancel()
        self._button.setEnabled(False)
        self._status.setText(tr("Wird abgebrochen …"))

    # -- states ---------------------------------------------------------------- #

    def _show(self, status: str, button_text: str, action: Callable[[], None]) -> None:
        """Show what is going on and what the button does next."""
        self._status.setText(status)
        self._status.setVisible(bool(status))
        self._button.setText(button_text)
        self._button.setEnabled(True)
        self._action = action
        self._back_button.setVisible(bool(self.previous) and not self._is_running)
        self._back_button.setToolTip(self.previous)

    def _offer_check(self, status: str) -> None:
        """Let the user look for updates (again)."""
        self._is_running = False
        self._show(status, tr("Nach ExifTool-Update suchen"), self._check)

    def _show_running(self, status: str) -> None:
        """Show that a job is running, which the button cancels."""
        self._is_running = True
        self._show(status, tr("Abbrechen"), self.cancel)

    # -- actions --------------------------------------------------------------- #

    def _check(self) -> None:
        """Compare the installed version with the newest one."""
        self._show_running(tr("Suche auf exiftool.org …"))
        self._background.check(self._current_path())

    def _on_checked(self, installed: str | None, release: ExifToolRelease) -> None:
        """Offer a newer version."""
        if not release.is_newer_than(installed):
            self._offer_check(tr("ExifTool {version} ist aktuell.").format(version=installed))
            return
        self._is_running = False
        self._show(
            tr(
                "Installiert: {installed} · Neueste Version: {latest}\n"
                "Die neue Version nutzt nur dieses Programm, deine Installation bleibt unverändert."
            ).format(installed=installed or tr("nicht gefunden"), latest=release.version),
            tr("ExifTool {version} installieren").format(version=release.version),
            partial(self.install, release),
        )

    def install(self, release: ExifToolRelease) -> None:
        """Download the version the user agreed to."""
        self._show_running(tr("ExifTool {version} wird geladen …").format(version=release.version))
        self._background.install(release, keep=[self._current_path(), self.previous])

    def _on_progress(self, percent: int) -> None:
        """Show how much has been downloaded, unless the user has just cancelled."""
        if self._button.isEnabled():
            self._status.setText(tr("ExifTool wird geladen … {percent} %").format(percent=percent))

    def _on_cancelled(self) -> None:
        """Confirm that nothing was changed."""
        self._offer_check(tr("Abgebrochen."))

    def _on_installed(self, program: str) -> None:
        """Fill in the new path and remember the old one, if it was of any use."""
        current = self._current_path()
        if resolve_executable(current) is not None:
            self.previous = current
        self._path_edit.setText(program)
        self._offer_check(tr("Die neue Version ist bereit. Sie gilt, sobald du speicherst."))

    def _go_back(self) -> None:
        """Swap the current and the previous version."""
        current = self._current_path()
        self._path_edit.setText(self.previous)
        self.previous = current
        self._offer_check(tr("Die vorherige Version ist eingetragen. Sie gilt, sobald du speicherst."))

    def _current_path(self) -> str:
        """Return the path in the field; an empty one means the lookup in PATH."""
        return self._path_edit.text().strip() or ToolPaths().exiftool
