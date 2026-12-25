"""Moves or copies the selected media outside the GUI thread."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal

from ...core.power import keep_awake
from ..common.file_transfer import transfer_file


class TransferWorker(QObject):
    """Transfers files one by one; the results can be read once ``finished`` was emitted."""

    progressed = pyqtSignal(int, int)  # done, total
    finished = pyqtSignal()

    def __init__(self, sources: list[Path], target: Path, copy: bool) -> None:
        super().__init__()
        self.target = target
        self.copy = copy
        self.transferred: list[Path] = []
        self.errors: list[tuple[Path, str]] = []
        self._sources = sources

    def run(self) -> None:
        """Transfer every file and keep going after a failure."""
        with keep_awake():
            for done, source in enumerate(self._sources, start=1):
                self._transfer(source)
                self.progressed.emit(done, len(self._sources))
        self.finished.emit()

    def _transfer(self, source: Path) -> None:
        """Transfer one file and remember the outcome."""
        error = transfer_file(source, self.target, self.copy)
        if error is None:
            self.transferred.append(source)
        else:
            self.errors.append((source, error))
