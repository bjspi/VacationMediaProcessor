"""Lets previews read files while a run replaces them.

Windows neither replaces nor renames a file that somebody has open. Both sides therefore
say which file they need, and wait for each other only if it is the same one.
"""

from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_CHANGED = threading.Condition()
_READERS: Counter[Path] = Counter()
_REPLACED: set[Path] = set()


@contextmanager
def reading(path: Path) -> Iterator[None]:
    """Keep a file in its place for as long as it is open."""
    with _CHANGED:
        _CHANGED.wait_for(lambda: path not in _REPLACED)
        _READERS[path] += 1
    try:
        yield
    finally:
        with _CHANGED:
            _READERS[path] -= 1
            if not _READERS[path]:
                del _READERS[path]
            _CHANGED.notify_all()


@contextmanager
def replacing(path: Path) -> Iterator[None]:
    """Wait until nobody reads a file, and let new readers wait until it is replaced.

    The wait can take seconds. Check only inside whether the file is unchanged and the
    user has not aborted. A thread that already replaces a file must not ask for it again.
    """
    with _CHANGED:
        _CHANGED.wait_for(lambda: path not in _REPLACED)
        _REPLACED.add(path)
    try:
        with _CHANGED:
            _CHANGED.wait_for(lambda: path not in _READERS)
        yield
    finally:
        with _CHANGED:
            _REPLACED.discard(path)
            _CHANGED.notify_all()
