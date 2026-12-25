"""Decodes the previews of all pairs and checks the crops in the background."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import TYPE_CHECKING

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QImage

from ...core.logging_config import get_logger
from ...core.models import AnalysisResult
from ...core.power import keep_awake
from ...pair_cleanup import PairCandidate
from ..common.image_decoding import decode_image

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ...pair_containment import GrayImage

LOGGER = get_logger(__name__)

THUMB_SIZE = 200


class PairWorker(QObject):
    """Handles the pairs in parallel; results arrive in any order with the index of the pair."""

    biggerReady = pyqtSignal(int, object)  # pair, QImage | None
    smallerReady = pyqtSignal(int, object)  # pair, QImage | None
    containmentChecked = pyqtSignal(int, bool, float)  # pair, contained, score
    progressed = pyqtSignal(int)  # finished pairs
    finished = pyqtSignal()

    def __init__(self, pairs: list[PairCandidate], ffmpeg: str | None, workers: int) -> None:
        super().__init__()
        self._pairs = pairs
        self._ffmpeg = ffmpeg
        self._workers = workers
        self._is_stopped = False

    def stop(self) -> None:
        """Skip all pairs that were not started yet."""
        self._is_stopped = True

    def run(self) -> None:
        """Handle all pairs; decoding and comparing release the GIL, so threads help."""
        with keep_awake(), ThreadPoolExecutor(max_workers=self._workers) as pool:
            jobs = [pool.submit(self._process, index, pair) for index, pair in enumerate(self._pairs)]
            for done, job in enumerate(as_completed(jobs), start=1):
                if job.exception() is not None:
                    LOGGER.warning("Pair could not be checked", exc_info=job.exception())
                self.progressed.emit(done)
        self.finished.emit()

    def _process(self, index: int, pair: PairCandidate) -> None:
        """Decode both previews and compare them if one should be a crop of the other."""
        if self._is_stopped:
            return
        bigger = decode_image(pair.bigger_path, self._ffmpeg, THUMB_SIZE)
        self.biggerReady.emit(index, bigger)
        smaller = decode_image(pair.smaller_path, self._ffmpeg, THUMB_SIZE)
        self.smallerReady.emit(index, smaller)
        if pair.is_crop and bigger is not None and smaller is not None:
            self.containmentChecked.emit(index, *_check_containment(pair, bigger, smaller))


def _check_containment(pair: PairCandidate, bigger: QImage, smaller: QImage) -> tuple[bool, float]:
    """Compare the previews, which saves decoding the photos a second time."""
    # Loads numpy, which is too slow for the start of the app.
    from ...pair_containment import confirm_contained

    return confirm_contained(_to_gray(bigger), _to_gray(smaller), _long_edge(pair.bigger), _long_edge(pair.smaller))


def _long_edge(result: AnalysisResult) -> int:
    """Return the longer side in pixels; it is known for every crop."""
    return max(result.width or 0, result.height or 0)


def _to_gray(image: QImage) -> GrayImage:
    """Convert a preview to an array of brightness values."""
    import numpy as np

    gray = image.convertToFormat(QImage.Format.Format_Grayscale8)
    pixels = gray.constBits()
    pixels.setsize(gray.sizeInBytes())
    # Qt pads every line to a multiple of four bytes.
    lines = np.frombuffer(pixels, np.uint8).reshape(gray.height(), gray.bytesPerLine())
    return lines[:, : gray.width()].astype(np.float64)
