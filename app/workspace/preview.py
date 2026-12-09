"""Pictures of what one photo will look like once processed: the whole photo, or its stamp at full size."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image, ImageCms

from app.core.decode import Decoded, decode
from app.core.icc import differs_from_srgb, to_srgb
from app.core.layout import compose, resize, resized_size
from app.core.probe import Probe
from app.core.settings import Settings

if TYPE_CHECKING:
    from app.workspace.session import PhotoInfo

Decoder = Callable[[Probe, tuple[int, int, int], bool], Decoded]


@dataclass(frozen=True)
class _Source:
    key: tuple[Path, int, tuple[int, int, int], bool]
    full: np.ndarray  # upright 8-bit pixels at the photo's own size
    small: np.ndarray  # the same, at most `max_px` on the long side
    max_px: int
    icc: bytes | None


class Previewer:
    """Keeps the last photo decoded, so changing a setting redraws without reading the file again.

    The whole-photo picture is drawn on a small copy: every size the stamp and frame use is a share of the short
    side, so it looks as the full-size output does.
    """

    def __init__(self, decoder: Decoder = decode) -> None:
        self._decode = decoder
        self._last: _Source | None = None

    def whole(self, info: PhotoInfo, settings: Settings, max_px: int) -> np.ndarray:
        source = self._source(info, settings, max_px)
        h, w = source.full.shape[:2]
        out, icc = compose(source.small, source.icc, info.stamp_lines, settings.stamp, settings.frame,
                           full_short=min(resized_size(w, h, settings.resize)))
        return _srgb(out, icc)

    def close_up(self, info: PhotoInfo, settings: Settings, width: int, height: int) -> np.ndarray:
        """The stamp's corner of the output at 100%, `width` by `height` pixels or less."""
        source = self._source(info, settings, self._last.max_px if self._last else max(width, height))
        out, icc = compose(resize(source.full, settings.resize), source.icc, info.stamp_lines, settings.stamp,
                           settings.frame)
        h, w = out.shape[:2]
        corner = settings.stamp.corner
        y0 = h - min(height, h) if corner[0] == "b" or settings.frame.kind == "band" else 0
        x0 = w - min(width, w) if corner[1] == "r" else 0
        return _srgb(out[y0:y0 + height, x0:x0 + width], icc)

    def _source(self, info: PhotoInfo, settings: Settings, max_px: int) -> _Source:
        p = info.probe
        try:
            mtime = p.path.stat().st_mtime_ns
        except OSError:
            mtime = 0
        key = (p.path, mtime, settings.frame.colour, settings.always_develop)
        last = self._last
        if last is not None and last.key == key:
            if last.max_px != max_px:
                last = self._last = _Source(key, last.full, _shrink(last.full, max_px), max_px, last.icc)
            return last
        self._last = None  # let the old photo go before the new one is read
        decoded = self._decode(p, settings.frame.colour, settings.always_develop)
        full = _eight_bit(decoded.pixels)
        self._last = _Source(key, full, _shrink(full, max_px), max_px, decoded.icc)
        return self._last


def _eight_bit(pixels: np.ndarray) -> np.ndarray:
    if pixels.dtype == np.uint8:
        return pixels
    return (pixels.astype(np.uint32) * 255 // 65535).astype(np.uint8)


def _shrink(pixels: np.ndarray, max_px: int) -> np.ndarray:
    h, w = pixels.shape[:2]
    scale = max_px / max(h, w)
    if scale >= 1:
        return pixels
    size = (max(1, round(w * scale)), max(1, round(h * scale)))
    return np.asarray(Image.fromarray(pixels).resize(size, Image.Resampling.LANCZOS))


def _srgb(pixels: np.ndarray, icc: bytes | None) -> np.ndarray:
    """RGB pixels for the screen."""
    if pixels.ndim == 2:
        return np.repeat(pixels[..., None], 3, axis=2)
    if icc is not None and differs_from_srgb(icc):
        return np.asarray(ImageCms.applyTransform(Image.fromarray(np.ascontiguousarray(pixels)), to_srgb(icc)))
    return np.ascontiguousarray(pixels)
