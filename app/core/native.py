"""ctypes bindings for our jpegli wrapper and fssimu2."""

from __future__ import annotations

import ctypes as C
from functools import cache

import numpy as np

from app.tools import native_lib

_BITS = {np.dtype(np.uint8): 8, np.dtype(np.uint16): 16}


class NativeError(Exception):
    pass


@cache
def _jpegli() -> C.CDLL:
    lib = C.CDLL(str(native_lib("jpegliwrap")))
    lib.jw_last_error.restype = C.c_char_p
    lib.jw_last_error.argtypes = []
    lib.jw_free.restype = None
    lib.jw_free.argtypes = [C.c_void_p]
    lib.jw_encode.restype = C.c_int
    lib.jw_encode.argtypes = [
        C.c_void_p, C.c_int, C.c_int, C.c_size_t, C.c_int, C.c_int, C.c_float, C.c_int,
        C.c_int, C.c_int, C.c_void_p, C.c_size_t, C.POINTER(C.POINTER(C.c_ubyte)),
        C.POINTER(C.c_ulong),
    ]
    return lib


@cache
def _ssimu2() -> C.CDLL:
    lib = C.CDLL(str(native_lib("ssimu2")))
    lib.ssimulacra2_score.restype = C.c_int
    lib.ssimulacra2_score.argtypes = [
        C.c_void_p, C.c_void_p, C.c_uint, C.c_uint, C.c_uint, C.POINTER(C.c_double)
    ]
    return lib


def jpegli_encode(pixels: np.ndarray, distance: float, icc: bytes | None) -> bytes:
    """Baseline 4:4:4 JPEG with adaptive quantisation and optimised Huffman tables."""
    if pixels.ndim == 2:
        pixels = pixels[:, :, None]
    if pixels.ndim != 3 or pixels.shape[2] not in (1, 3) or pixels.dtype not in _BITS:
        raise NativeError(f"cannot encode a {pixels.dtype} array of shape {pixels.shape}")
    if pixels.strides[1:] != (pixels.shape[2] * pixels.itemsize, pixels.itemsize):
        pixels = np.ascontiguousarray(pixels)
    h, w, channels = pixels.shape
    if not (h and w):
        raise NativeError("cannot encode an empty image")
    lib = _jpegli()
    out = C.POINTER(C.c_ubyte)()
    out_len = C.c_ulong(0)
    rc = lib.jw_encode(
        pixels.ctypes.data, w, h, pixels.strides[0], channels, _BITS[pixels.dtype], distance,
        1, 0, 1, icc, len(icc) if icc else 0, C.byref(out), C.byref(out_len),
    )
    if rc != 0:
        raise NativeError(f"jpegli: {(lib.jw_last_error() or b'').decode(errors='replace')}")
    try:
        return C.string_at(out, out_len.value)
    finally:
        lib.jw_free(out)


def ssimulacra2(ref: np.ndarray, dist: np.ndarray) -> float:
    """SSIMULACRA 2 score of two same-size H×W×3 uint8 sRGB images (100 = identical)."""
    if ref.shape != dist.shape or ref.ndim != 3 or ref.shape[2] != 3:
        raise NativeError(f"cannot compare shapes {ref.shape} and {dist.shape}")
    if ref.dtype != np.uint8 or dist.dtype != np.uint8:
        raise NativeError("SSIMULACRA 2 needs uint8 images")
    ref = np.ascontiguousarray(ref)
    dist = np.ascontiguousarray(dist)
    h, w = ref.shape[:2]
    score = C.c_double()
    rc = _ssimu2().ssimulacra2_score(ref.ctypes.data, dist.ctypes.data, w, h, 3, C.byref(score))
    if rc != 0:
        raise NativeError(f"fssimu2 error {rc}")
    return score.value
