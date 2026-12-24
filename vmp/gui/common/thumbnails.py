"""Decodes thumbnails in the background and remembers them.

Lasso and GPS dialog show hundreds of previews at once. The :class:`ThumbnailService`
decodes them on a few threads and reports each one through a Qt signal.
"""

from __future__ import annotations

import hashlib
import queue
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path
from typing import NamedTuple

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QImage

from ...core.logging_config import get_logger
from .image_decoding import decode_image

LOGGER = get_logger(__name__)

# Larger than the biggest size the slider offers, so that enlarged thumbnails stay sharp.
THUMB_DECODE_SIZE = 240

_MEMORY_CACHE_MAX_BYTES = 256 * 1024 * 1024
_FAILED_DECODE_COST = 64
_DISK_CACHE = Path(tempfile.gettempdir()) / "VacationMediaProcessor" / "thumbs"


class ThumbRelay(QObject):
    """Hands finished thumbnails to the GUI thread."""

    ready = pyqtSignal(str, object, int)  # path, QImage | None, token of the request


class ThumbKey(NamedTuple):
    """Identifies a thumbnail; a changed file gets a new key."""

    path: str
    modified_ns: int
    file_size: int
    size: int


def thumb_key(path: Path, size: int) -> ThumbKey:
    """Return the key of a thumbnail for the current contents of a file."""
    try:
        stat = path.stat()
    except OSError:
        return ThumbKey(str(path), modified_ns=0, file_size=0, size=size)
    return ThumbKey(str(path), stat.st_mtime_ns, stat.st_size, size)


class _MemoryCache:
    """Keeps the most recently used thumbnails up to a number of bytes; safe for threads.

    A failed decode is remembered as None, so that it is not tried again in every dialog.
    """

    def __init__(self, max_bytes: int) -> None:
        self._max_bytes = max_bytes
        self._bytes = 0
        self._images: OrderedDict[ThumbKey, QImage | None] = OrderedDict()
        self._lock = threading.Lock()

    def __contains__(self, key: ThumbKey) -> bool:
        with self._lock:
            return key in self._images

    def get(self, key: ThumbKey) -> QImage | None:
        """Return a thumbnail and mark it as recently used."""
        with self._lock:
            if key in self._images:
                self._images.move_to_end(key)
            return self._images.get(key)

    def put(self, key: ThumbKey, image: QImage | None) -> None:
        """Remember a thumbnail and drop the oldest ones if there are too many."""
        with self._lock:
            if key in self._images:
                self._bytes -= _cost(self._images.pop(key))
            self._images[key] = image
            self._bytes += _cost(image)
            while self._bytes > self._max_bytes and len(self._images) > 1:
                _oldest, dropped = self._images.popitem(last=False)
                self._bytes -= _cost(dropped)


def _cost(image: QImage | None) -> int:
    """Return the memory a cached entry takes."""
    return _FAILED_DECODE_COST if image is None else image.sizeInBytes()


# Shared by all dialogs, so opening one again shows everything at once.
_MEMORY_CACHE = _MemoryCache(_MEMORY_CACHE_MAX_BYTES)


class ThumbnailService:
    """Decodes requested thumbnails on background threads.

    ``cache_mode`` is ``ram``, ``disk`` (which also survives a restart) or ``off``.
    """

    def __init__(
        self,
        ffmpeg: str | None,
        relay: ThumbRelay,
        size: int = THUMB_DECODE_SIZE,
        workers: int = 3,
        cache_mode: str = "ram",
    ) -> None:
        self._ffmpeg = ffmpeg
        self._relay = relay
        self._size = size
        self._uses_cache = cache_mode != "off"
        self._uses_disk = cache_mode == "disk"
        self._requests: queue.SimpleQueue[tuple[Path, int]] = queue.SimpleQueue()
        self._oldest_valid_token = 0
        self._is_stopped = False
        self._threads = [threading.Thread(target=self._run, daemon=True) for _ in range(workers)]
        for thread in self._threads:
            thread.start()

    def cached(self, path: Path) -> QImage | None:
        """Return a thumbnail from memory; never decodes, so the GUI may call it for every item."""
        return _MEMORY_CACHE.get(thumb_key(path, self._size)) if self._uses_cache else None

    def submit(self, path: Path, token: int) -> None:
        """Request a thumbnail; the relay reports it together with the token."""
        self._requests.put((path, token))

    def invalidate_before(self, token: int) -> None:
        """Skip all waiting requests with an older token."""
        self._oldest_valid_token = token

    def stop(self) -> None:
        """Skip all waiting requests and end the threads."""
        self._is_stopped = True
        for _thread in self._threads:
            self._requests.put((Path(), 0))

    def wait(self) -> None:
        """Wait until the stopped threads have closed their files."""
        for thread in self._threads:
            thread.join()

    def _run(self) -> None:
        """Handle requests until the service is stopped."""
        while True:
            path, token = self._requests.get()
            if self._is_stopped:
                return
            if token >= self._oldest_valid_token:
                self._relay.ready.emit(str(path), self._load(path), token)

    def _load(self, path: Path) -> QImage | None:
        """Return a thumbnail from the cache or decode it."""
        if not self._uses_cache:
            return decode_image(path, self._ffmpeg, self._size)
        key = thumb_key(path, self._size)
        if key in _MEMORY_CACHE:
            return _MEMORY_CACHE.get(key)
        image = self._load_through_disk(path, key) if self._uses_disk else decode_image(path, self._ffmpeg, self._size)
        _MEMORY_CACHE.put(key, image)
        return image

    def _load_through_disk(self, path: Path, key: ThumbKey) -> QImage | None:
        """Return a thumbnail from the disk cache, which is filled on the way."""
        cached_file = _DISK_CACHE / f"{hashlib.sha256(repr(key).encode()).hexdigest()}.png"
        image = QImage(str(cached_file))
        if not image.isNull():
            return image
        image = decode_image(path, self._ffmpeg, self._size)
        if image is not None and not self._save(image, cached_file):
            LOGGER.debug("Could not write to the thumbnail cache: %s", cached_file)
        return image

    @staticmethod
    def _save(image: QImage, target: Path) -> bool:
        """Write a thumbnail to the disk cache."""
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            return False
        return image.save(str(target))
