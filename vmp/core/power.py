"""Keeps the computer awake while files are processed."""

from __future__ import annotations

import ctypes
import os
from collections.abc import Iterator
from contextlib import contextmanager

from .logging_config import get_logger

LOGGER = get_logger(__name__)

# SetThreadExecutionState: https://learn.microsoft.com/windows/win32/api/winbase/
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


@contextmanager
def keep_awake() -> Iterator[None]:
    """Prevent standby until the block ends; the screen may still turn off.

    Windows ties the request to the calling thread and drops it if the thread or the
    program ends, so a crash cannot keep the computer awake forever.
    """
    if os.name != "nt":
        yield
        return
    if not _request(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED):
        LOGGER.warning("Windows refused to prevent standby.")
    try:
        yield
    finally:
        _request(_ES_CONTINUOUS)


def _request(state: int) -> int:
    """Set what this thread needs; returns the previous state, or 0 on failure."""
    return ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(state))
