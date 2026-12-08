"""Output files: written under a temporary name, published without replacing anything, dated like their source."""

from __future__ import annotations

import filecmp
import os
import shutil
import sys
from pathlib import Path

_WINDOWS = sys.platform == "win32"
_FILE_WRITE_ATTRIBUTES = 0x100
_FILE_SHARE_ALL = 0x7
_OPEN_EXISTING = 3
_FILETIME_EPOCH = 116_444_736_000_000_000  # 1970-01-01 in 100 ns ticks since 1601-01-01


def part_path(dst: Path) -> Path:
    return dst.with_name(dst.name + ".part")


def file_times(path: Path) -> tuple[int, int]:
    """Created and modified times in nanoseconds."""
    s = path.stat()
    created = getattr(s, "st_birthtime_ns", None) or round(getattr(s, "st_birthtime", s.st_mtime) * 1e9)
    return created, s.st_mtime_ns


def set_file_times(path: Path, created_ns: int, modified_ns: int) -> None:
    if _WINDOWS:
        _set_windows_created(path, created_ns)
    else:
        # macOS moves a file's birth time back when its modified time is set earlier than it.
        os.utime(path, ns=(created_ns, created_ns))
    os.utime(path, ns=(modified_ns, modified_ns))


def publish(part: Path, dst: Path) -> None:
    """Renames a finished file into place; an existing file at `dst` is never replaced."""
    if not _WINDOWS and dst.exists():  # Windows refuses to rename onto an existing file by itself
        raise FileExistsError(dst)
    os.rename(part, dst)


def copy_file(src: Path, dst: Path) -> None:
    """Byte-for-byte copy that keeps the source's created and modified times."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = part_path(dst)
    try:
        shutil.copyfile(src, part)
        set_file_times(part, *file_times(src))
        publish(part, dst)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def same_bytes(a: Path, b: Path) -> bool:
    try:
        return filecmp.cmp(a, b, shallow=False)
    except FileNotFoundError:
        return False


def file_size(path: Path) -> int | None:
    """None when the file is no longer there."""
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return None


def _set_windows_created(path: Path, created_ns: int) -> None:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    kernel32.SetFileTime.restype = wintypes.BOOL
    kernel32.SetFileTime.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME),
                                     ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel32.CreateFileW(str(path), _FILE_WRITE_ATTRIBUTES, _FILE_SHARE_ALL, None, _OPEN_EXISTING, 0, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        ticks = created_ns // 100 + _FILETIME_EPOCH
        created = wintypes.FILETIME(ticks & 0xFFFFFFFF, ticks >> 32)
        if not kernel32.SetFileTime(handle, ctypes.byref(created), None, None):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.CloseHandle(handle)
