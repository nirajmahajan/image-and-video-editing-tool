"""Upright pixels and their colour profile, from any file LibRaw or Pillow can read."""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
import pillow_heif
import rawpy
from PIL import Image, ImageCms, UnidentifiedImageError

from app.core import icc
from app.core.probe import Probe

Image.MAX_IMAGE_PIXELS = None
pillow_heif.register_heif_opener()

PREVIEW_SHARE = 0.9
DAMAGED = "The image is damaged or incomplete"
UNKNOWN = "Damaged, or not an image this app can read"
UNREADABLE = "The file could not be read"
_ORIENTATION_TAG = 0x0112
# LibRaw's flip codes, as dcraw maps them from TIFF Orientation.
_FLIP_TO_ORIENTATION = {0: 1, 1: 2, 2: 4, 3: 3, 4: 5, 5: 8, 6: 6, 7: 7}
_SIDEWAYS = {5, 6, 7, 8}
_GRAY_ALPHA = {"LA", "La"}
_SIXTEEN_BIT = {"I;16", "I;16B", "I;16L", "I;16N"}


@dataclass(frozen=True)
class Decoded:
    """`icc` is None when the source had no profile: the pixels are sRGB and the output stays untagged."""

    pixels: np.ndarray
    icc: bytes | None
    how: str
    raw_preview_used: bool


class DecodeError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


Reader = Literal["libraw", "pillow"]
PHOTO_TYPES = frozenset({"JPEG", "PNG", "HEIC", "HEIF", "AVIF", "WEBP", "TIFF", "BMP", "JXL", "JP2", "DNG", "CR2",
                         "CR3", "CRW", "NEF", "NRW", "ARW", "RAF", "RW2", "ORF", "PEF", "SRW"})  # ExifTool's names
_PHOTO_SUFFIXES = frozenset(f".{t.lower()}" for t in PHOTO_TYPES) | {".jpg", ".jpe", ".hif", ".tif"}


def is_photo_file(p: Probe) -> bool:
    """Whether the file is a photo by what it holds, or by its name when nothing in it can be read."""
    return p.file_type in PHOTO_TYPES if p.file_type else p.path.suffix.lower() in _PHOTO_SUFFIXES


def reader(path: Path) -> Reader | None:
    """The decoder `decode` will use, judged from the file's header; None when neither can open it."""
    if _libraw_opens(path):
        return "libraw"
    try:
        with Image.open(path):
            return "pillow"
    except Exception:  # on damaged files the decoders raise errors of every kind
        return None


def _libraw_opens(path: Path) -> bool:
    try:
        with rawpy.imread(str(path)):  # reads only the header
            return True
    except rawpy.LibRawError:
        return False


def decode(p: Probe, flatten_on: tuple[int, int, int], always_develop: bool = False) -> Decoded:
    try:
        return _decode(p, flatten_on, always_develop)
    except DecodeError:
        raise
    except MemoryError as e:
        raise DecodeError("Not enough memory for this photo") from e
    except Exception as e:  # on damaged files the decoders raise errors of every kind
        raise DecodeError(DAMAGED) from e


def _decode(p: Probe, flatten_on: tuple[int, int, int], always_develop: bool) -> Decoded:
    if not _libraw_opens(p.path):
        return _decode_with_pillow(p, flatten_on)
    try:
        data = p.path.read_bytes()
    except OSError as e:
        raise DecodeError(UNREADABLE) from e
    # LibRaw's Windows file reader does not report a truncated file; its memory reader does on every OS.
    with rawpy.imread(io.BytesIO(data)) as raw:
        return _decode_raw(p, raw, flatten_on, always_develop)


def _decode_with_pillow(p: Probe, flatten_on: tuple[int, int, int]) -> Decoded:
    try:
        with p.path.open("rb"):
            pass
    except OSError as e:
        raise DecodeError(UNREADABLE) from e
    try:
        im = Image.open(p.path)
    except UnidentifiedImageError:
        is_video = (p.mime or "").startswith("video/")
        raise DecodeError("Video, not a photo" if is_video else UNKNOWN) from None
    with im:
        return _from_image(im, p, flatten_on, f"pillow {im.format}", orientation=None, raw_preview_used=False)


def _decode_raw(p: Probe, raw: rawpy.RawPy, flatten_on: tuple[int, int, int], always_develop: bool) -> Decoded:
    sizes = raw.sizes
    preview = _embedded_preview(raw)
    if (preview is not None and not always_develop
            and preview.width * preview.height >= PREVIEW_SHARE * sizes.width * sizes.height):
        try:
            return _from_preview(p, preview, sizes, flatten_on, raw_preview_used=False)
        except DecodeError:
            pass
    try:
        rgb = raw.postprocess(use_camera_wb=True, output_bps=16, output_color=rawpy.ColorSpace.sRGB,
                              gamma=(2.4, 12.92))
    except rawpy.LibRawError as e:
        if preview is None:
            raise DecodeError("The raw file is damaged and holds no preview") from e
        return _from_preview(p, preview, sizes, flatten_on, raw_preview_used=True)
    rgb.flags.writeable = False
    return Decoded(rgb, icc.SRGB_ICC, "raw developed", raw_preview_used=False)


def _embedded_preview(raw: rawpy.RawPy) -> Image.Image | None:
    try:
        thumb = raw.extract_thumb()
    except rawpy.LibRawError:
        return None
    if thumb.format == rawpy.ThumbFormat.BITMAP:
        return Image.fromarray(thumb.data)
    try:
        return Image.open(io.BytesIO(thumb.data))
    except UnidentifiedImageError:
        return None


def _preview_orientation(preview: Image.Image, sizes: rawpy.ImageSizes) -> int:
    """The preview follows the raw's orientation unless the raw has none or the preview is stored turned."""
    raw_orientation = _FLIP_TO_ORIENTATION.get(sizes.flip, 1)
    stored_turned = (preview.width > preview.height) != (sizes.width > sizes.height)
    if raw_orientation == 1 or (raw_orientation in _SIDEWAYS and stored_turned):
        return _orientation(preview)
    return raw_orientation


def _from_preview(p: Probe, preview: Image.Image, sizes: rawpy.ImageSizes, flatten_on: tuple[int, int, int],
                  raw_preview_used: bool) -> Decoded:
    orientation = _preview_orientation(preview, sizes)
    how = "raw preview (raw data unreadable)" if raw_preview_used else "raw preview"
    return _from_image(preview, p, flatten_on, how, orientation, raw_preview_used)


def small(path: Path, size: int) -> tuple[np.ndarray, bytes | None]:
    """Upright 8-bit pixels at most `size` on the long edge, and their profile, decoded the quickest way.

    A raw gives its embedded preview, or is developed at half size; a JPEG is decoded at a reduced scale.
    """
    try:
        if _libraw_opens(path):
            with rawpy.imread(str(path)) as raw:
                preview = _embedded_preview(raw)
                if preview is None:  # LibRaw turns the developed raw upright itself
                    rgb = raw.postprocess(half_size=True, use_camera_wb=True, output_bps=8,
                                          output_color=rawpy.ColorSpace.sRGB, gamma=(2.4, 12.92))
                    return _shrunk(Image.fromarray(rgb), size, 1)
                return _shrunk(preview, size, _preview_orientation(preview, raw.sizes))
        with Image.open(path) as im:
            im.draft("RGB", (size, size))
            return _shrunk(im, size, _orientation(im))
    except Exception as e:  # on damaged files the decoders raise errors of every kind
        raise DecodeError(UNKNOWN) from e


def _orientation(im: Image.Image) -> int:
    try:
        value = im.getexif().get(_ORIENTATION_TAG, 1)
    except Exception:  # damaged EXIF says nothing about the picture
        return 1
    return value if isinstance(value, int) else 1


def _profile(im: Image.Image) -> bytes | None:
    """The embedded colour profile; None when there is none, or it is damaged or for other pixels than these."""
    profile = im.info.get("icc_profile")
    mode = "CMYK" if im.mode == "CMYK" else "L" if im.mode[0] in "L1IF" and im.mode != "LAB" else "RGB"
    return profile if profile and icc.usable(profile, mode) else None


def _shrunk(im: Image.Image, size: int, orientation: int) -> tuple[np.ndarray, bytes | None]:
    profile = _profile(im)
    nclx = im.info.get("nclx_profile")
    im, profile = _to_output_mode(im, profile, (255, 255, 255))
    if im.mode not in ("RGB", "L"):
        im = Image.fromarray((np.clip(np.asarray(im), 0, 65535) >> 8).astype(np.uint8))
    if profile is None and nclx and im.mode == "RGB":
        profile = icc.nclx_profile(nclx["color_primaries"], nclx["transfer_characteristics"])
    im.thumbnail((size, size), Image.Resampling.LANCZOS)
    return np.ascontiguousarray(_upright(np.asarray(im), orientation)), profile


def _from_image(im: Image.Image, p: Probe, flatten_on: tuple[int, int, int], how: str,
                orientation: int | None, raw_preview_used: bool) -> Decoded:
    if orientation is None:
        orientation = _orientation(im)
    profile = _profile(im)
    nclx = im.info.get("nclx_profile")
    try:
        im.load()
    except MemoryError:
        raise
    except Exception as e:  # on damaged files the decoders raise errors of every kind
        raise DecodeError(DAMAGED) from e
    try:
        im, profile = _to_output_mode(im, profile, flatten_on)
    except ValueError as e:
        raise DecodeError(f"Unsupported colour format ({im.mode})") from e
    pixels = np.asarray(im)
    im.close()
    if pixels.dtype == np.int32:
        pixels = np.clip(pixels, 0, 65535).astype(np.uint16)
    elif pixels.dtype == np.uint16 and pixels.dtype.byteorder not in ("=", "|"):
        pixels = pixels.astype(np.uint16)
    if pixels.ndim == 2 and profile is not None and icc.is_rgb(profile):  # gray in the profile's own terms needs RGB
        pixels = np.repeat(pixels[..., None], 3, axis=2)
    if profile is None and nclx and pixels.ndim == 3:
        profile = icc.nclx_profile(nclx["color_primaries"], nclx["transfer_characteristics"])
    if profile is None and p.interop_index == "R03" and pixels.ndim == 3:
        profile = icc.ADOBE_RGB_ICC
    pixels = np.ascontiguousarray(_upright(pixels, orientation))
    pixels.flags.writeable = False
    return Decoded(pixels, profile, how, raw_preview_used)


def _to_output_mode(im: Image.Image, profile: bytes | None,
                    flatten_on: tuple[int, int, int]) -> tuple[Image.Image, bytes | None]:
    """RGB, L or 16-bit gray, with transparency flattened and CMYK converted."""
    if im.mode == "CMYK":
        if profile is None:
            return im.convert("RGB"), None
        source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
        target = ImageCms.ImageCmsProfile(io.BytesIO(icc.SRGB_ICC))
        return ImageCms.profileToProfile(im, source, target, outputMode="RGB"), icc.SRGB_ICC
    has_alpha = "A" in im.getbands() or "a" in im.getbands() or "transparency" in im.info
    if has_alpha:
        gray = im.mode in _GRAY_ALPHA or (im.mode == "L" and "transparency" in im.info)
        if gray:
            r, g, b = flatten_on
            la = im.convert("LA")
            background = Image.new("L", im.size, round((r * 299 + g * 587 + b * 114) / 1000))
            background.paste(la.getchannel("L"), mask=la.getchannel("A"))
            return background, profile
        rgba = im.convert("RGBA")
        background = Image.new("RGB", im.size, flatten_on)
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background, profile
    if im.mode in ("RGB", "L", "I") or im.mode in _SIXTEEN_BIT:
        return im, profile
    if im.mode in ("1", "F"):
        return im.convert("L"), profile
    return im.convert("RGB"), profile


def _upright(pixels: np.ndarray, orientation: int) -> np.ndarray:
    """View of `pixels` as shown after applying EXIF `orientation`."""
    match orientation:
        case 2:
            return pixels[:, ::-1]
        case 3:
            return pixels[::-1, ::-1]
        case 4:
            return pixels[::-1]
        case 5:
            return pixels.swapaxes(0, 1)
        case 6:
            return np.rot90(pixels, -1)
        case 7:
            return pixels[::-1, ::-1].swapaxes(0, 1)
        case 8:
            return np.rot90(pixels, 1)
        case _:
            return pixels
