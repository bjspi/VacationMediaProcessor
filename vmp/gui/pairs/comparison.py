"""Draws both images of a pair in the same scale.

Both get a box in the shape of the bigger image. That one fills its box; a crop is drawn
smaller, so that the dark border around it shows what was cut away.
"""

from __future__ import annotations

from PyQt6.QtCore import QPoint, QSize, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap

from ...core.models import AnalysisResult
from ...pair_cleanup import PairCandidate
from ..common.colors import Color

_KEEP_SHAPE = Qt.AspectRatioMode.KeepAspectRatio
_SMOOTH = Qt.TransformationMode.SmoothTransformation


def upright_size(result: AnalysisResult, image: QImage | None) -> QSize | None:
    """Return the full size of a photo as it is displayed.

    The metadata may contain the size of the unrotated sensor. The decoded preview is
    already upright and tells which side is the longer one.
    """
    if not result.width or not result.height:
        return None
    size = QSize(result.width, result.height)
    is_rotated = image is not None and (size.height() > size.width()) != (image.height() > image.width())
    return size.transposed() if is_rotated else size


def comparison_box(bigger: QSize, available: QSize) -> QSize:
    """Return the largest box in the shape of the bigger image."""
    return bigger.scaled(available, _KEEP_SHAPE).expandedTo(QSize(1, 1))


def draw_bigger(image: QImage, box: QSize) -> QPixmap:
    """Return the bigger image, filling the box."""
    return QPixmap.fromImage(image.scaled(box, _KEEP_SHAPE, _SMOOTH))


def draw_smaller(image: QImage, bigger_image: QImage | None, pair: PairCandidate, box: QSize) -> QPixmap:
    """Return the smaller image in the middle of a box that is as large as that of the bigger one."""
    scaled = image.scaled(_size_in_box(image, bigger_image, pair, box), _KEEP_SHAPE, _SMOOTH)
    canvas = QPixmap(box)
    canvas.fill(QColor(Color.PHOTO_BACKGROUND.css))
    painter = QPainter(canvas)
    painter.drawImage(
        QPoint((box.width() - scaled.width()) // 2, (box.height() - scaled.height()) // 2),
        scaled,
    )
    painter.end()
    return canvas


def _size_in_box(image: QImage, bigger_image: QImage | None, pair: PairCandidate, box: QSize) -> QSize:
    """Scale the smaller image exactly like the bigger one; without known sizes it fills the box."""
    bigger = upright_size(pair.bigger, bigger_image)
    smaller = upright_size(pair.smaller, image)
    if bigger is None or smaller is None:
        return box
    size = QSize(
        round(box.width() * smaller.width() / bigger.width()),
        round(box.height() * smaller.height() / bigger.height()),
    )
    return size.boundedTo(box).expandedTo(QSize(1, 1))
