"""One-time registration of the optional HEIC/HEIF decoder with Pillow."""

from __future__ import annotations

from functools import cache

from .logging_config import get_logger

LOGGER = get_logger(__name__)


@cache
def enable_heif_support() -> bool:
    """Let ``PIL.Image.open`` read HEIC/HEIF; returns False without a usable pillow-heif."""
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
    except Exception:
        LOGGER.warning("pillow-heif is unavailable; HEIC/HEIF files cannot be decoded", exc_info=True)
        return False
    return True
