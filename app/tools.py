"""Locations of the bundled tools, native libraries, fonts and place database."""

from __future__ import annotations

import ctypes
import os
import sys
from functools import cache
from pathlib import Path
from typing import Literal

BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
_NATIVE = BASE / "app" / "_native"
_VENDOR = BASE / "app" / "_vendor"
_WINDOWS = sys.platform == "win32"
APP_NAME = "image-and-video-editing-tool"


def exiftool_cmd() -> list[str]:
    if _WINDOWS:
        return [str(_VENDOR / "exiftool" / "exiftool.exe")]
    return ["/usr/bin/perl", str(_VENDOR / "exiftool" / "exiftool")]


@cache
def _cpu_x86_64_v3() -> bool:
    lib = ctypes.CDLL(str(native_lib("jpegliwrap")))
    lib.jw_cpu_x86_64_v3.restype = ctypes.c_int
    lib.jw_cpu_x86_64_v3.argtypes = []
    return lib.jw_cpu_x86_64_v3() == 1


def native_lib(name: Literal["jpegliwrap", "ssimu2"]) -> Path:
    if not _WINDOWS:
        return _NATIVE / f"lib{name}.dylib"
    if name == "ssimu2" and _cpu_x86_64_v3():
        return _NATIVE / "ssimu2_v3.dll"
    return _NATIVE / f"{name}.dll"


def load_text_shaping() -> None:
    """Preloads the bundled FriBiDi, which Pillow looks up by name once, when PIL.ImageFont is first imported."""
    ctypes.CDLL(str(_NATIVE / ("fribidi.dll" if _WINDOWS else "libfribidi.dylib")), mode=ctypes.RTLD_GLOBAL)


def exiftool_config() -> Path:
    return BASE / "app" / "core" / "ivet.config"


def exiftool_tag_rules() -> Path:
    return _VENDOR / "exiftool" / "tag_rules.json"


def font_dir() -> Path:
    return _VENDOR / "fonts"


def ffmpeg_dir() -> Path:
    return _VENDOR / "ffmpeg"


def geo_dir() -> Path:
    return _VENDOR / "geo"


def app_data_dir() -> Path:
    """Caches and remembered overrides; `IVET_APP_DIR` moves them (tests, portable installs)."""
    if moved := os.environ.get("IVET_APP_DIR"):
        return Path(moved)
    if _WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_NAME
    return Path.home() / "Library" / "Application Support" / APP_NAME
