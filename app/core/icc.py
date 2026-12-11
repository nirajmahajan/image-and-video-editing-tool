"""Builds ICC v4 matrix/TRC display profiles for RGB colour spaces without a profile."""

from __future__ import annotations

import hashlib
import io
import struct
from dataclasses import dataclass
from functools import cache

import numpy as np
from PIL import Image, ImageCms

_D50 = np.array([0.9642, 1.0, 0.8249])
_BRADFORD = np.array(
    [[0.8951, 0.2664, -0.1614], [-0.7502, 1.7135, 0.0367], [0.0389, -0.0685, 1.0296]]
)


@dataclass(frozen=True)
class Primaries:
    red: tuple[float, float]
    green: tuple[float, float]
    blue: tuple[float, float]
    white: tuple[float, float]


@dataclass(frozen=True)
class Curve:
    """ICC parametric curve: type 0 is a pure gamma, type 3 is the sRGB-style piecewise curve."""

    function: int
    params: tuple[float, ...]


BT709 = Primaries((0.64, 0.33), (0.30, 0.60), (0.15, 0.06), (0.3127, 0.3290))
DISPLAY_P3 = Primaries((0.680, 0.320), (0.265, 0.690), (0.150, 0.060), (0.3127, 0.3290))
ADOBE_RGB = Primaries((0.64, 0.33), (0.21, 0.71), (0.15, 0.06), (0.3127, 0.3290))
BT2020 = Primaries((0.708, 0.292), (0.170, 0.797), (0.131, 0.046), (0.3127, 0.3290))
DCI_P3 = Primaries((0.680, 0.320), (0.265, 0.690), (0.150, 0.060), (0.314, 0.351))

SRGB_CURVE = Curve(3, (2.4, 1 / 1.055, 0.055 / 1.055, 1 / 12.92, 0.04045))
ADOBE_RGB_CURVE = Curve(0, (563 / 256,))
BT709_CURVE = Curve(3, (1 / 0.45, 1 / 1.099, 0.099 / 1.099, 1 / 4.5, 0.081))
GAMMA_22_CURVE = Curve(0, (2.2,))
LINEAR_CURVE = Curve(0, (1.0,))


def _xyz(xy: tuple[float, float]) -> np.ndarray:
    x, y = xy
    return np.array([x / y, 1.0, (1 - x - y) / y])


def _to_d50(white: np.ndarray) -> np.ndarray:
    cone = (_BRADFORD @ _D50) / (_BRADFORD @ white)
    return np.linalg.inv(_BRADFORD) @ np.diag(cone) @ _BRADFORD


def _s15(values: np.ndarray | list[float] | tuple[float, ...]) -> bytes:
    return b"".join(struct.pack(">i", round(float(v) * 65536)) for v in values)


def _mluc(text: str) -> bytes:
    encoded = text.encode("utf-16-be")
    return b"mluc" + bytes(4) + struct.pack(">II2s2sII", 1, 12, b"en", b"US", len(encoded), 28) + encoded


def _xyz_tag(xyz: np.ndarray) -> bytes:
    return b"XYZ " + bytes(4) + _s15(xyz)


def _para(curve: Curve) -> bytes:
    return b"para" + bytes(4) + struct.pack(">HH", curve.function, 0) + _s15(curve.params)


def rgb_profile(description: str, primaries: Primaries, curve: Curve) -> bytes:
    """Display profile whose colorants are `primaries` adapted to D50 (Bradford)."""
    p = np.column_stack([_xyz(primaries.red), _xyz(primaries.green), _xyz(primaries.blue)])
    white = _xyz(primaries.white)
    to_xyz = p * np.linalg.solve(p, white)
    adapt = _to_d50(white)
    colorants = adapt @ to_xyz
    trc = _para(curve)
    tags = [
        (b"desc", _mluc(description)),
        (b"cprt", _mluc("No copyright, use freely")),
        (b"wtpt", _xyz_tag(_D50)),
        (b"chad", b"sf32" + bytes(4) + _s15(adapt.flatten())),
        (b"rXYZ", _xyz_tag(colorants[:, 0])),
        (b"gXYZ", _xyz_tag(colorants[:, 1])),
        (b"bXYZ", _xyz_tag(colorants[:, 2])),
        (b"rTRC", trc),
        (b"gTRC", trc),
        (b"bTRC", trc),
    ]
    table_end = 128 + 4 + 12 * len(tags)
    body = b""
    entries = []
    offsets: dict[bytes, int] = {}
    for sig, data in tags:
        if data not in offsets:
            offsets[data] = table_end + len(body)
            body += data + bytes(-len(data) % 4)
        entries.append(struct.pack(">4sII", sig, offsets[data], len(data)))
    size = table_end + len(body)
    header = (
        struct.pack(">I4sI4s4s4s", size, b"", 0x04300000, b"mntr", b"RGB ", b"XYZ ")
        + struct.pack(">6H", 2026, 1, 1, 0, 0, 0)
        + b"acsp"
        + bytes(24)
        + struct.pack(">I", 0)
        + _s15(_D50)
        + bytes(4 + 16 + 28)
    )
    profile = bytearray(header + struct.pack(">I", len(tags)) + b"".join(entries) + body)
    profile[84:100] = hashlib.md5(bytes(profile)).digest()
    return bytes(profile)


SRGB_ICC = rgb_profile("sRGB (built in)", BT709, SRGB_CURVE)
DISPLAY_P3_ICC = rgb_profile("Display P3 (built in)", DISPLAY_P3, SRGB_CURVE)
ADOBE_RGB_ICC = rgb_profile("Adobe RGB (1998) compatible (built in)", ADOBE_RGB, ADOBE_RGB_CURVE)

_NCLX_PRIMARIES = {
    1: ("BT.709", BT709), 9: ("BT.2020", BT2020), 11: ("DCI-P3", DCI_P3), 12: ("Display P3", DISPLAY_P3),
}
_NCLX_CURVES = {
    1: ("BT.709", BT709_CURVE), 6: ("BT.709", BT709_CURVE), 14: ("BT.709", BT709_CURVE),
    15: ("BT.709", BT709_CURVE), 4: ("gamma 2.2", GAMMA_22_CURVE), 8: ("linear", LINEAR_CURVE),
    13: ("sRGB", SRGB_CURVE),
}


def nclx_profile(color_primaries: int, transfer_characteristics: int) -> bytes | None:
    """ICC profile for HEIF nclx colour (ITU-T H.273 codes); None when it is plain sRGB."""
    primaries_name, primaries = _NCLX_PRIMARIES.get(color_primaries, ("BT.709", BT709))
    curve_name, curve = _NCLX_CURVES.get(transfer_characteristics, ("sRGB", SRGB_CURVE))
    if curve is SRGB_CURVE and primaries is BT709:
        return None
    if curve is SRGB_CURVE and primaries is DISPLAY_P3:
        return DISPLAY_P3_ICC
    return rgb_profile(f"{primaries_name}, {curve_name} transfer (built in)", primaries, curve)


def is_rgb(icc: bytes) -> bool:
    return icc[16:20] == b"RGB "


@cache
def usable(icc: bytes, mode: str) -> bool:
    """Whether the profile can be read and is for pixels of `mode` (RGB, L or CMYK); a damaged one says nothing."""
    if mode == "L" and is_rgb(icc):
        mode = "RGB"
    if icc[16:20] != {"RGB": b"RGB ", "L": b"GRAY", "CMYK": b"CMYK"}[mode]:
        return False
    try:
        profile, srgb = (ImageCms.ImageCmsProfile(io.BytesIO(data)) for data in (icc, SRGB_ICC))
        ImageCms.buildTransform(profile, srgb, mode, "RGB")
        ImageCms.buildTransform(srgb, profile, "RGB", mode)
    except (OSError, ImageCms.PyCMSError):
        return False
    return True


@cache
def to_srgb(icc: bytes) -> ImageCms.ImageCmsTransform:
    src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
    dst = ImageCms.ImageCmsProfile(io.BytesIO(SRGB_ICC))
    return ImageCms.buildTransform(src, dst, "RGB", "RGB")


@cache
def differs_from_srgb(icc: bytes) -> bool:
    """True when 4,096 colours spread over the cube move by more than one level on the way to sRGB."""
    levels = np.linspace(0, 255, 16).round().astype(np.uint8)
    cube = np.stack(np.meshgrid(levels, levels, levels, indexing="ij"), -1).reshape(64, 64, 3)
    moved = np.asarray(ImageCms.applyTransform(Image.fromarray(cube), to_srgb(icc))).astype(int) - cube
    return bool(np.abs(moved).max() > 1)
