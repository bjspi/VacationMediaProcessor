"""Set or restore filesystem timestamps, including the Windows creation time."""

from __future__ import annotations

import os
from pathlib import Path

from .logging_config import get_logger

LOGGER = get_logger(__name__)

# Win32 constants, see CreateFileW in the Windows SDK.
_FILE_WRITE_ATTRIBUTES = 0x0100
_FILE_SHARE_READ_WRITE_DELETE = 0x1 | 0x2 | 0x4
_OPEN_EXISTING = 3
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000

# FILETIME counts 100 ns ticks since 1601-01-01.
_SECONDS_1601_TO_1970 = 11_644_473_600
_TICKS_PER_SECOND = 10_000_000


def set_file_times(path: Path, timestamp: float) -> None:
    """Set access, modification and (on Windows) creation time to one moment."""
    os.utime(path, (timestamp, timestamp))
    _try_set_creation_time(path, timestamp)


def restore_file_times(path: Path, original: os.stat_result) -> None:
    """Give a rewritten file the timestamps it had before processing."""
    os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
    _try_set_creation_time(path, getattr(original, "st_birthtime", original.st_ctime))


def _try_set_creation_time(path: Path, timestamp: float) -> None:
    """Set the creation time where supported; a locked file must not fail the item."""
    if os.name != "nt":
        return
    try:
        set_windows_creation_time(path, timestamp)
    except OSError:
        LOGGER.warning("Could not set Windows creation time for %s", path, exc_info=True)


def set_windows_creation_time(path: Path, timestamp: float) -> None:
    """Set the Windows creation time; raises OSError when the file cannot be opened."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    # Without an explicit restype, ctypes truncates the HANDLE to a signed 32-bit
    # int on 64-bit Python, so the INVALID_HANDLE_VALUE comparison below would
    # never match and failures would go undetected.
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    kernel32.SetFileTime.argtypes = (wintypes.HANDLE, wintypes.LPVOID, wintypes.LPVOID, wintypes.LPVOID)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    ticks = int((timestamp + _SECONDS_1601_TO_1970) * _TICKS_PER_SECOND)
    filetime = wintypes.FILETIME(ticks & 0xFFFFFFFF, ticks >> 32)
    invalid_handle = wintypes.HANDLE(-1).value
    handle = kernel32.CreateFileW(
        str(path),
        _FILE_WRITE_ATTRIBUTES,
        _FILE_SHARE_READ_WRITE_DELETE,
        None,
        _OPEN_EXISTING,
        _FILE_FLAG_BACKUP_SEMANTICS,
        None,
    )
    if handle == invalid_handle or handle is None:
        raise OSError(f"Could not open file handle for creation time (error {ctypes.get_last_error()}): {path}")
    try:
        if not kernel32.SetFileTime(handle, ctypes.byref(filetime), None, None):
            raise OSError(f"Could not set Windows creation time (error {ctypes.get_last_error()}): {path}")
    finally:
        kernel32.CloseHandle(handle)
