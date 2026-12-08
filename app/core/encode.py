"""Compression modes: Auto finds the coarsest jpegli step with no visible loss; the others are fixed rules."""

from __future__ import annotations

import io
import struct
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache

import numpy as np
from PIL import Image, ImageCms

from app.core import icc as icc_profiles
from app.core.native import jpegli_encode, ssimulacra2
from app.core.settings import Mode

GRID: tuple[float, ...] = tuple(round(1.04**k, 6) for k in range(-30, 29))
ONE = GRID.index(1.0)
TILE, ALIGN, WORST_TILES = 1024, 16, 8
BAND_ROWS = 256  # rows converted at a time, so no conversion holds a whole-image temporary
THUMBNAIL_SIDE = 160

Tile = tuple[int, int, int, int]  # x, y, width, height


@dataclass(frozen=True)
class Encoded:
    data: bytes
    distance: float
    worst: float | None
    below_pass_mark: bool


def encode(pixels: np.ndarray, icc: bytes | None, mode: Mode, *, pass_mark: float = 90.0,
           manual_step: int | None = None, target_bytes: int | None = None, lossless_png: bool = False) -> Encoded:
    match mode:
        case Mode.UNCHANGED if lossless_png:
            return Encoded(png(pixels, icc), 0.0, None, False)
        case Mode.UNCHANGED:
            return Encoded(jpegli_encode(pixels, GRID[0], icc), GRID[0], None, False)
        case Mode.MANUAL:
            if manual_step is None or not 0 <= manual_step < len(GRID):
                raise ValueError(f"manual step must be 0..{len(GRID) - 1}")
            return Encoded(jpegli_encode(pixels, GRID[manual_step], icc), GRID[manual_step], None, False)
        case Mode.TARGET:
            if not target_bytes or target_bytes <= 0:
                raise ValueError("target size must be positive")
            return _fit_target(pixels, icc, target_bytes)
        case Mode.AUTO:
            return _auto(pixels, icc, pass_mark)
    raise ValueError(f"unknown mode {mode}")


def thumbnail_jpeg(pixels: np.ndarray, icc: bytes | None) -> bytes:
    """The EXIF thumbnail: at most 160 px a side, 8-bit sRGB, which is what viewers assume a thumbnail is."""
    stride = max(1, max(pixels.shape[:2]) // (THUMBNAIL_SIDE * 4))
    srgb, _ = _scoring_space(np.ascontiguousarray(pixels[::stride, ::stride]), icc)
    im = Image.fromarray(srgb)
    im.thumbnail((THUMBNAIL_SIDE, THUMBNAIL_SIDE), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=85)
    return out.getvalue()


def tiles(w: int, h: int) -> list[Tile]:
    """1024 px tiles from the top left; the last one in each row and column is moved in to end at the edge."""
    def starts(n: int) -> list[int]:
        if n <= TILE:
            return [0]
        s = list(range(0, n - TILE + 1, TILE))
        last = (n - TILE) // ALIGN * ALIGN
        if s[-1] + TILE < n and last > s[-1]:
            s.append(last)
        return s

    xs, ys = starts(w), starts(h)
    return [(x, y, w - x if x == xs[-1] else TILE, h - y if y == ys[-1] else TILE) for y in ys for x in xs]


def _fit_target(pixels: np.ndarray, icc: bytes | None, target: int) -> Encoded:
    """Finest grid step whose file fits; the coarsest step when none does."""
    sizes: dict[int, bytes] = {}

    def data(i: int) -> bytes:
        if i not in sizes:
            sizes[i] = jpegli_encode(pixels, GRID[i], icc)
        return sizes[i]

    lo, hi = 0, len(GRID) - 1  # fits(hi) is assumed; fits(lo) decides the search
    if len(data(lo)) <= target:
        return Encoded(data(lo), GRID[lo], None, False)
    while hi - lo > 1:
        mid = (lo + hi) // 2
        lo, hi = (lo, mid) if len(data(mid)) <= target else (mid, hi)
    return Encoded(data(hi), GRID[hi], None, False)


def _auto(pixels: np.ndarray, icc: bytes | None, pass_mark: float) -> Encoded:
    reference, to_scored = _scoring_space(pixels, icc)
    h, w = reference.shape[:2]
    all_tiles = tiles(w, h)

    def scores(candidate: np.ndarray, where: list[Tile]) -> list[float]:
        return [ssimulacra2(reference[y:y + th, x:x + tw], candidate[y:y + th, x:x + tw]) for x, y, tw, th in where]

    def full(i: int) -> tuple[bytes, list[float]]:
        data = jpegli_encode(pixels, GRID[i], icc)
        return data, scores(to_scored(_decode_jpeg(data)), all_tiles)

    def crops_pass(i: int, worst: list[Tile]) -> bool:
        for x, y, tw, th in worst:
            crop = np.ascontiguousarray(pixels[y:y + th, x:x + tw])
            decoded = to_scored(_decode_jpeg(jpegli_encode(crop, GRID[i], icc)))
            if ssimulacra2(reference[y:y + th, x:x + tw], decoded) < pass_mark:
                return False
        return True

    data_one, scores_one = full(ONE)
    worst = [all_tiles[j] for j in np.argsort(scores_one, kind="stable")[:WORST_TILES]]
    passes_one = min(scores_one) >= pass_mark
    lo, hi = (ONE, len(GRID) - 1) if passes_one else (0, ONE)
    if passes_one and crops_pass(hi, worst):
        lo = hi
    elif not passes_one and not crops_pass(lo, worst):
        hi = lo
    while hi - lo > 1:
        mid = (lo + hi) // 2
        lo, hi = (mid, hi) if crops_pass(mid, worst) else (lo, mid)
    i = lo
    data, found = (data_one, scores_one) if i == ONE else full(i)
    while min(found) < pass_mark and i > 0:
        i -= 1
        data, found = full(i)
    return Encoded(data, GRID[i], min(found), min(found) < pass_mark)


def _decode_jpeg(data: bytes) -> np.ndarray:
    with Image.open(io.BytesIO(data)) as im:
        return np.asarray(im if im.mode == "RGB" else im.convert("RGB"))


def _scoring_space(pixels: np.ndarray, icc: bytes | None) -> tuple[np.ndarray, Callable[[np.ndarray], np.ndarray]]:
    """8-bit sRGB reference, and the conversion that puts a decoded candidate in the same space."""
    transform = None if icc is None or pixels.ndim == 2 or not _differs_from_srgb(icc) else _to_srgb(icc)

    def convert(a: np.ndarray) -> np.ndarray:
        if a.dtype == np.uint8 and a.ndim == 3 and transform is None:
            return np.ascontiguousarray(a)
        out = np.empty((*a.shape[:2], 3), np.uint8)
        for y in range(0, a.shape[0], BAND_ROWS):
            band = a[y:y + BAND_ROWS]
            if band.dtype != np.uint8:
                band = ((band.astype(np.uint32) + 128) // 257).astype(np.uint8)
            if transform is not None:
                band = np.asarray(ImageCms.applyTransform(Image.fromarray(np.ascontiguousarray(band)), transform))
            out[y:y + BAND_ROWS] = band if band.ndim == 3 else band[..., None]
        return out

    return convert(pixels), convert


@cache
def _to_srgb(icc: bytes) -> ImageCms.ImageCmsTransform:
    src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
    dst = ImageCms.ImageCmsProfile(io.BytesIO(icc_profiles.SRGB_ICC))
    return ImageCms.buildTransform(src, dst, "RGB", "RGB")


@cache
def _differs_from_srgb(icc: bytes) -> bool:
    """True when 4,096 colours spread over the cube move by more than one level on the way to sRGB."""
    levels = np.linspace(0, 255, 16).round().astype(np.uint8)
    cube = np.stack(np.meshgrid(levels, levels, levels, indexing="ij"), -1).reshape(64, 64, 3)
    moved = np.asarray(ImageCms.applyTransform(Image.fromarray(cube), _to_srgb(icc))).astype(int) - cube
    return bool(np.abs(moved).max() > 1)


def png(pixels: np.ndarray, icc: bytes | None) -> bytes:
    """Lossless PNG with the profile embedded; 16-bit colour stays 16-bit."""
    if pixels.dtype == np.uint16 and pixels.ndim == 3:
        return _png16_rgb(pixels, icc)
    out = io.BytesIO()
    Image.fromarray(pixels).save(out, "PNG", icc_profile=icc, compress_level=6)
    return out.getvalue()


def _png16_rgb(pixels: np.ndarray, icc: bytes | None) -> bytes:
    h, w, _ = pixels.shape
    raw = np.ascontiguousarray(pixels.astype(">u2")).view(np.uint8).reshape(h, w * 6)
    up = raw.copy()
    up[1:] -= raw[:-1]  # PNG "Up" filter, bytewise modulo 256
    scanlines = np.concatenate([np.full((h, 1), 2, np.uint8), up], axis=1)

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    parts = [b"\x89PNG\r\n\x1a\n", chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 16, 2, 0, 0, 0))]
    if icc:
        parts.append(chunk(b"iCCP", b"ICC Profile\x00\x00" + zlib.compress(icc, 9)))
    parts += [chunk(b"IDAT", zlib.compress(scanlines.tobytes(), 6)), chunk(b"IEND", b"")]
    return b"".join(parts)
