"""Small upright sRGB pictures of photos for the workspace, and a disk cache of them."""

from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms, UnidentifiedImageError

from app.core.decode import DecodeError, small
from app.core.icc import differs_from_srgb, to_srgb

THUMB_PX = 320
CACHE_QUALITY = 85


def thumbnail(path: Path, size: int = THUMB_PX) -> np.ndarray | None:
    """Upright 8-bit sRGB RGB pixels at most `size` on the long edge; None when no decoder can read the file."""
    try:
        pixels, profile = small(path, size)
    except DecodeError:
        return None
    if pixels.ndim == 2:
        return np.repeat(pixels[..., None], 3, axis=2)
    if profile is not None and differs_from_srgb(profile):
        pixels = np.asarray(ImageCms.applyTransform(Image.fromarray(pixels), to_srgb(profile)))
    return pixels


class ThumbCache:
    """Thumbnails kept as JPEG files, named by the photo's path, size and modification time."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def _file(self, path: Path) -> Path | None:
        try:
            st = path.stat()
        except OSError:
            return None
        key = f"{path.resolve()}|{st.st_size}|{st.st_mtime_ns}|{THUMB_PX}"
        return self.folder / f"{hashlib.sha1(key.encode()).hexdigest()}.jpg"

    def get(self, path: Path) -> np.ndarray | None:
        file = self._file(path)
        if file is None or not file.exists():
            return None
        try:
            with Image.open(file) as im:
                return np.asarray(im.convert("RGB"))
        except (OSError, UnidentifiedImageError):
            return None

    def put(self, path: Path, pixels: np.ndarray) -> None:
        file = self._file(path)
        if file is None:
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        part = file.with_name(f"{file.name}.{os.getpid()}-{threading.get_ident()}.part")
        Image.fromarray(pixels).save(part, "JPEG", quality=CACHE_QUALITY)
        part.replace(file)
