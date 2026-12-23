"""Proves that a cropped photo is completely contained in its original.

The smaller image is slid over the bigger one and compared by normalized cross-correlation
(like OpenCV's ``TM_CCOEFF_NORMED``). A module of its own because of the slow numpy import.
"""

from __future__ import annotations

from collections.abc import Iterator

import numpy as np
from PIL import Image

# Real crops score 0.98 or more. The margin allows for resampling and JPEG artifacts;
# different renders of the same shot stay far below.
_CONTAINED_SCORE = 0.9
_PERFECT_SCORE = 0.999
_NO_MATCH = -1.0

_MIN_TEMPLATE_EDGE = 8
# Rounding while both images were shrunk shifts the ideal scale by a few percent.
_SCALE_CORRECTIONS = (1.0, 0.98, 1.02, 0.95, 1.05)

GrayImage = np.ndarray


def confirm_contained(
    bigger: GrayImage, smaller: GrayImage, bigger_long_edge: int, smaller_long_edge: int
) -> tuple[bool, float]:
    """Return whether the smaller image is part of the bigger one, and the best score.

    Both are previews that were shrunk to the same long edge. The original long edges are
    needed because a portrait crop of a landscape photo was shrunk less than the photo.
    """
    shrinkage = (max(bigger.shape) / bigger_long_edge) / (max(smaller.shape) / smaller_long_edge)
    best = _NO_MATCH
    for template in _templates(smaller, shrinkage):
        best = max(best, _best_match(bigger, template))
        if best >= _CONTAINED_SCORE:
            break
    return best >= _CONTAINED_SCORE, best


def _templates(smaller: GrayImage, shrinkage: float) -> Iterator[GrayImage]:
    """Yield the smaller image in the scale of the bigger one, best guess first."""
    picture = Image.fromarray(smaller.astype(np.uint8))
    for correction in _SCALE_CORRECTIONS:
        scale = shrinkage * correction
        width, height = int(picture.width * scale), int(picture.height * scale)
        if min(width, height) >= _MIN_TEMPLATE_EDGE:
            yield np.asarray(picture.resize((width, height), Image.Resampling.BILINEAR), dtype=np.float64)


def _best_match(bigger: GrayImage, template: GrayImage) -> float:
    """Return the highest correlation of the template over all positions."""
    rows = bigger.shape[0] - template.shape[0] + 1
    columns = bigger.shape[1] - template.shape[1] + 1
    pattern = template - template.mean()
    pattern_norm = np.linalg.norm(pattern)
    if rows < 1 or columns < 1 or pattern_norm == 0:
        return _NO_MATCH
    best = _NO_MATCH
    for windows in np.lib.stride_tricks.sliding_window_view(bigger, template.shape):
        centered = windows - windows.mean(axis=(1, 2), keepdims=True)
        norms = np.linalg.norm(centered, axis=(1, 2)) * pattern_norm
        products = np.tensordot(centered, pattern, axes=2)
        scores = np.divide(products, norms, out=np.full(columns, _NO_MATCH), where=norms > 0)
        best = max(best, float(scores.max()))
        if best >= _PERFECT_SCORE:
            break
    return best
