"""Look for and install ExifTool releases without blocking the window."""

from __future__ import annotations

import threading
from collections.abc import Callable
from functools import partial

from PyQt6.QtCore import QObject, pyqtSignal

from ...core.logging_config import get_logger
from ...tools.exiftool_release import (
    ExifToolRelease,
    UpdateCancelled,
    install_release,
    installed_version,
    latest_release,
)

LOGGER = get_logger(__name__)


class BackgroundUpdate(QObject):
    """Works on a background thread, one job at a time; has no parent, as it may outlive the dialog.

    Every job ends with exactly one of ``checked``, ``installed``, ``cancelled`` and ``failed``.
    """

    checked = pyqtSignal(object, object)  # installed version or None, ExifToolRelease
    progressed = pyqtSignal(int)  # percent
    installed = pyqtSignal(str)  # path of the new program
    cancelled = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        self._stop = threading.Event()

    def check(self, executable: str) -> None:
        """Find out which version is installed and which one is the newest."""
        self._start(partial(self._check, executable))

    def install(self, release: ExifToolRelease, keep: list[str]) -> None:
        """Download a release and make it ready to use."""
        self._start(partial(self._install, release, keep))

    def cancel(self) -> None:
        """Stop at the next opportunity."""
        self._stop.set()

    def _start(self, work: Callable[[], None]) -> None:
        """Run a job in the background."""
        self._stop.clear()
        threading.Thread(target=self._run, args=(work,), daemon=True).start()

    def _check(self, executable: str) -> None:
        """Look up both versions (runs on its own thread)."""
        installed, release = installed_version(executable), latest_release()
        if self._stop.is_set():
            raise UpdateCancelled
        self.checked.emit(installed, release)

    def _install(self, release: ExifToolRelease, keep: list[str]) -> None:
        """Install a release (runs on its own thread)."""
        program = install_release(release, keep=keep, on_progress=self.progressed.emit, is_cancelled=self._stop.is_set)
        self.installed.emit(str(program))

    def _run(self, work: Callable[[], None]) -> None:
        """Do the work and report why it ended early, if it did."""
        try:
            work()
        except UpdateCancelled:
            self.cancelled.emit()
        except Exception as exc:
            LOGGER.exception("ExifTool update failed")
            self.failed.emit(str(exc))
