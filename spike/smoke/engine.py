"""Spike engine for the packaging smoke test: native bindings, decode, Auto search."""

import ctypes as C
import hashlib
import io
import subprocess
import sys
from pathlib import Path

import numpy as np
import pillow_heif
import rawpy
from PIL import Image, ImageCms, ImageOps

pillow_heif.register_heif_opener()
Image.MAX_IMAGE_PIXELS = None

BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
LIBS = BASE / "libs"
WIN = sys.platform == "win32"
EXIFTOOL = BASE / "tools" / "exiftool" / ("exiftool.exe" if WIN else "exiftool")

_jw = C.CDLL(str(LIBS / ("jpegliwrap.dll" if WIN else "libjpegliwrap.dylib")))
_jw.jw_last_error.restype = C.c_char_p
_jw.jw_free.argtypes = [C.c_void_p]
_jw.jw_encode.restype = C.c_int
_jw.jw_encode.argtypes = [C.c_void_p, C.c_int, C.c_int, C.c_size_t, C.c_int, C.c_int, C.c_float, C.c_int, C.c_int,
                          C.c_int, C.c_void_p, C.c_size_t, C.POINTER(C.POINTER(C.c_ubyte)), C.POINTER(C.c_ulong)]
_ss = C.CDLL(str(LIBS / ("ssimu2.dll" if WIN else "libssimu2.dylib")))
_ss.ssimulacra2_score.restype = C.c_int
_ss.ssimulacra2_score.argtypes = [C.c_void_p, C.c_void_p, C.c_uint, C.c_uint, C.c_uint, C.POINTER(C.c_double)]

GRID = [round(1.04**k, 6) for k in range(-30, 29)]
I_ONE = GRID.index(1.0)
TILE, ALIGN, WORST_N = 1024, 16, 8


def jpegli_encode(px: np.ndarray, distance: float, icc: bytes | None = None) -> bytes:
    px = np.ascontiguousarray(px)
    h, w = px.shape[:2]
    ch = 1 if px.ndim == 2 else px.shape[2]
    out, n = C.POINTER(C.c_ubyte)(), C.c_ulong(0)
    buf = C.create_string_buffer(icc, len(icc)) if icc else None
    if _jw.jw_encode(px.ctypes.data, w, h, px.strides[0], ch, 8, distance, 1, 0, 1, buf, len(icc) if icc else 0, C.byref(out), C.byref(n)):
        raise RuntimeError(f"jpegli: {(_jw.jw_last_error() or b'').decode()}")
    try:
        return C.string_at(out, n.value)
    finally:
        _jw.jw_free(out)


def ssimulacra2(a: np.ndarray, b: np.ndarray) -> float:
    a, b = np.ascontiguousarray(a), np.ascontiguousarray(b)
    s = C.c_double()
    if _ss.ssimulacra2_score(a.ctypes.data, b.ctypes.data, a.shape[1], a.shape[0], 3, C.byref(s)):
        raise RuntimeError("fssimu2 failed")
    return s.value


def exiftool_version() -> str:
    flags = subprocess.CREATE_NO_WINDOW if WIN else 0
    cmd = [str(EXIFTOOL)] if WIN else ["/usr/bin/perl", str(EXIFTOOL)]
    return subprocess.run([*cmd, "-ver"], capture_output=True, text=True, check=True, creationflags=flags).stdout.strip()


def decode(path: Path) -> tuple[np.ndarray, str, bytes | None]:
    try:
        raw = rawpy.imread(str(path))
    except rawpy.LibRawError:
        raw = None
    if raw is not None:
        with raw:
            rgb = raw.postprocess(use_camera_wb=True, output_bps=8, output_color=rawpy.ColorSpace.sRGB)
            return rgb, f"LibRaw {rgb.shape[1]}x{rgb.shape[0]}", None
    im = Image.open(path)
    icc = im.info.get("icc_profile")
    im = ImageOps.exif_transpose(im).convert("RGB")
    return np.asarray(im), f"Pillow {im.size[0]}x{im.size[1]}", icc


def _tiles(w: int, h: int) -> list:
    def starts(n: int) -> list:
        if n <= TILE:
            return [0]
        s = list(range(0, n - TILE + 1, TILE))
        if s[-1] + TILE < n and (n - TILE) // ALIGN * ALIGN > s[-1]:
            s.append((n - TILE) // ALIGN * ALIGN)
        return s
    xs, ys = starts(w), starts(h)
    span = lambda s, n, v: n - v if v == s[-1] else TILE
    return [(x, y, span(xs, w, x), span(ys, h, y)) for y in ys for x in xs]


def _decode_jpeg(b: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(b)).convert("RGB"))


def auto_encode(path: str, pass_mark: float = 90.0) -> dict:
    """Runs in a worker process: decode, then the design 6.9 search."""
    px, how, icc = decode(Path(path))
    ts = _tiles(px.shape[1], px.shape[0])
    score = lambda d: [ssimulacra2(px[y:y + h, x:x + w], d[y:y + h, x:x + w]) for x, y, w, h in ts]
    data1 = jpegli_encode(px, GRID[I_ONE], icc)
    s1 = score(_decode_jpeg(data1))
    worst = [ts[j] for j in np.argsort(s1)[:WORST_N]]

    def crops_pass(i: int) -> bool:
        return all(ssimulacra2(px[y:y + h, x:x + w], _decode_jpeg(jpegli_encode(px[y:y + h, x:x + w], GRID[i], icc))) >= pass_mark for x, y, w, h in worst)

    lo, hi = (I_ONE, len(GRID) - 1) if min(s1) >= pass_mark else (0, I_ONE)
    if min(s1) >= pass_mark and crops_pass(hi):
        lo = hi
    elif min(s1) < pass_mark and not crops_pass(lo):
        hi = lo
    while hi - lo > 1:
        mid = (lo + hi) // 2
        lo, hi = (mid, hi) if crops_pass(mid) else (lo, mid)
    i = lo
    data, s = (data1, s1) if i == I_ONE else (lambda b: (b, score(_decode_jpeg(b))))(jpegli_encode(px, GRID[i], icc))
    while min(s) < pass_mark and i > 0:
        i -= 1
        data = jpegli_encode(px, GRID[i], icc)
        s = score(_decode_jpeg(data))
    return {"decoded": how, "distance": GRID[i], "bytes": len(data), "worst": round(min(s), 2), "sha256": hashlib.sha256(data).hexdigest()}
