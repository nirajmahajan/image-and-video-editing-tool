"""Stamp text, frames and resizing, drawn at the final size so every proportion follows the photo."""

from __future__ import annotations

import io
import math
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache

import numpy as np
from fontTools.ttLib import TTFont
from PIL import Image, ImageCms, ImageDraw, ImageFilter, ImageFont, features

from app.core import icc as icc_profiles
from app.core.dates import CaptureDate, format_date
from app.core.places import Place
from app.core.probe import Probe
from app.core.settings import RGB, FrameStyle, Resize, StampStyle
from app.tools import font_dir

if not features.check("raqm"):
    raise RuntimeError("Pillow cannot shape complex scripts: the bundled FriBiDi was not loaded")

FONTS = ("NotoSans-Bold.ttf", "NotoSansDevanagari-Bold.ttf")
DEFAULT_THICKNESS_PCT = {"classic": 0.4, "mat": 3.0, "band": 1.5}
# A JPEG photo moved off its 8 px blocks re-encodes far bigger at the same quality, so a frame moves it by whole blocks.
JPEG_BLOCK = 8
LINE_PITCH = 1.25  # baseline to baseline, in font sizes
MARGIN = 1.0  # from the photo's edges to the text, in font sizes
BAND_PADDING = 0.8  # above and below the text in the caption band, in font sizes
LIGHT_TEXT, DARK_TEXT = (255, 255, 255), (24, 24, 24)
DARK_BACKGROUND_BELOW = 0.62  # mean luma under the text, 0..1
_FIELD = re.compile(r"\{(\w+)\}")


def stamp_fields(p: Probe, date: CaptureDate | None, place: Place | None, owner: str | None,
                 caption: str | None, date_fmt: str) -> dict[str, str | None]:
    t = p.tags
    return {
        "owner": _text(owner),
        "place": _text(place.text if place else None),
        "date": format_date(date, date_fmt) if date else None,
        "caption": _text(caption),
        "camera": _camera(t.get("IFD0:Make"), t.get("IFD0:Model")),
        "lens": _text(t.get("ExifIFD:LensModel")),
        "exposure": _exposure(t.get("ExifIFD:ExposureTime"), t.get("ExifIFD:FNumber"), t.get("ExifIFD:ISO"),
                              t.get("ExifIFD:FocalLength")),
    }


def _text(value: object) -> str | None:
    """On one line: a place or caption written into a file by another program can hold line breaks."""
    text = " ".join(str(value).split()) if value is not None else ""
    return text or None


def _camera(make: object, model: object) -> str | None:
    make_text, model_text = _text(make), _text(model)
    if not model_text:
        return make_text
    if make_text and not model_text.lower().startswith(make_text.split()[0].lower()):
        return f"{make_text} {model_text}"
    return model_text


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) and value > 0 else None


def _exposure(time: object, f_number: object, iso: object, focal: object) -> str | None:
    parts = []
    if (t := _number(time)) is not None:
        parts.append(f"1/{round(1 / t)} s" if t < 1 else f"{round(t, 1):g} s")
    if (f := _number(f_number)) is not None:
        parts.append(f"f/{round(f, 1):g}")
    if (i := _number(iso)) is not None:
        parts.append(f"ISO {round(i)}")
    if (mm := _number(focal)) is not None:
        parts.append(f"{round(mm, 1):g} mm")
    return " · ".join(parts) or None


def render_lines(template: tuple[str, ...], fields: Mapping[str, str | None]) -> tuple[str, ...]:
    """Fills each template line; a missing field goes with the separator before it (after it, if first)."""
    lines = []
    for line in template:
        pieces = _FIELD.split(line)  # literal, field, literal, field, ..., literal
        literals, names = pieces[0::2], pieces[1::2]
        if not names:
            if line.strip():
                lines.append(line.strip())
            continue
        kept = [(i, fields.get(n)) for i, n in enumerate(names) if fields.get(n)]
        if not kept:
            continue
        text = literals[0]
        for k, (i, value) in enumerate(kept):
            if k:
                text += literals[i]
            text += value or ""
        text += literals[-1]
        lines.append(text.strip())
    return tuple(lines)


def resized_size(w: int, h: int, spec: Resize) -> tuple[int, int]:
    """The width and height `resize` gives; it never enlarges."""
    if spec == "none":
        return w, h
    kind, value = spec
    scale = value / max(h, w) if kind == "long" else value / 100
    return (w, h) if scale >= 1 else (max(1, round(w * scale)), max(1, round(h * scale)))


def resize(pixels: np.ndarray, spec: Resize) -> np.ndarray:
    """Lanczos; never enlarges."""
    h, w = pixels.shape[:2]
    size = resized_size(w, h, spec)
    if size == (w, h):
        return pixels
    if pixels.dtype == np.uint8:
        return np.asarray(Image.fromarray(pixels).resize(size, Image.Resampling.LANCZOS))
    channels = pixels[..., None] if pixels.ndim == 2 else pixels
    out = np.stack([
        np.asarray(Image.fromarray(channels[..., c].astype(np.float32)).resize(size, Image.Resampling.LANCZOS))
        for c in range(channels.shape[2])
    ], axis=-1)
    out = np.clip(np.rint(out), 0, 65535).astype(np.uint16)
    return out[..., 0] if pixels.ndim == 2 else out


@dataclass(frozen=True)
class _Box:
    x0: int
    y0: int
    x1: int
    y1: int


def frame_edge(short: int, frame: FrameStyle) -> int:
    """The frame's edge in pixels on a photo whose short side is `short`, moving the photo by whole JPEG blocks."""
    if frame.kind == "none":
        return 0
    pct = frame.thickness_pct if frame.thickness_pct is not None else DEFAULT_THICKNESS_PCT.get(frame.kind, 0)
    step = JPEG_BLOCK // 2 if frame.kind == "classic" else JPEG_BLOCK  # classic puts the photo two edges in
    return max(1, round(short * pct / 100 / step)) * step


def compose(pixels: np.ndarray, icc: bytes | None, lines: tuple[str, ...], stamp: StampStyle,
            frame: FrameStyle, full_short: int | None = None) -> tuple[np.ndarray, bytes | None]:
    """The framed and stamped picture, and the colour profile its pixels are in.

    `full_short` is the short side of the output a small copy stands for: its frame and stamp are the output's, drawn
    at the output's size and shrunk with the photo, so the small copy shows them as the output does.
    """
    colours = [frame.colour] + ([stamp.colour] if stamp.colour != "auto" else [])
    if pixels.ndim == 2 and any(len(set(c)) > 1 for c in colours):
        pixels, icc = _gray_to_rgb(pixels, icc)
    h, w = pixels.shape[:2]
    short = min(h, w)
    scale = short / full_short if full_short else 1.0
    font_px = max(6.0, (full_short or short) * stamp.size_pct / 100)
    edge = frame_edge(full_short or short, frame)
    if full_short and edge:
        edge = max(1, round(edge * scale))
    text = _TextBlock(lines, font_px, stamp.corner[1] == "l") if lines else None
    room = round(w / scale) - 2 * round(font_px * MARGIN)
    if text and text.width > room:
        text = text.fitted(room)

    band = 0
    if frame.kind == "band":
        band = max(edge, round((text.height + 2 * round(text.font_px * BAND_PADDING)) * scale)) if text else edge
    border = 2 * edge if frame.kind == "classic" else edge
    canvas = np.empty((h + 2 * border + (band - edge if frame.kind == "band" else 0), w + 2 * border,
                       *pixels.shape[2:]), dtype=pixels.dtype)
    canvas[...] = np.rint(_colour_value(frame.colour, icc, pixels)).astype(pixels.dtype)
    if frame.kind == "classic":
        canvas[edge:-edge, edge:-edge] = 0
    canvas[border:border + h, border:border + w] = pixels
    photo = _Box(border, border, border + w, border + h)

    if text:
        if frame.kind == "band":
            colour = stamp.colour if stamp.colour != "auto" else _contrasting(frame.colour)
            ink = _scaled(text.mask, scale)
            x = photo.x0 if stamp.corner[1] == "l" else photo.x1 - ink.shape[1]
            y = photo.y1 + (canvas.shape[0] - photo.y1 - ink.shape[0]) // 2
            _paint(canvas, ink, x, y, _colour_value(colour, icc, canvas), 1.0)
        else:
            _stamp_on_photo(canvas, photo, text, stamp, icc, scale)
    return canvas, icc


def _stamp_on_photo(canvas: np.ndarray, photo: _Box, text: _TextBlock, stamp: StampStyle, icc: bytes | None,
                    scale: float) -> None:
    """Draws the text and its shadow at `text`'s own size, shrunk by `scale` onto a small copy of the output."""
    radius = text.font_px * 0.08
    spread = math.ceil(radius * 3)
    offset = max(1, round(text.font_px * 0.04))
    size = (text.height + 2 * spread + offset, text.width + 2 * spread + offset)
    ink, shadow = np.zeros(size, np.uint8), np.zeros(size, np.uint8)
    ink[spread:spread + text.height, spread:spread + text.width] = text.mask
    shadow[spread + offset:spread + offset + text.height, spread + offset:spread + offset + text.width] = text.mask
    shadow = np.asarray(Image.fromarray(shadow).filter(ImageFilter.GaussianBlur(radius)))
    ink, shadow = _scaled(ink, scale), _scaled(shadow, scale)
    width, height, spread = round(text.width * scale), round(text.height * scale), round(spread * scale)

    margin = round(text.font_px * MARGIN * scale)
    x = photo.x0 + margin if stamp.corner[1] == "l" else photo.x1 - margin - width
    y = photo.y0 + margin if stamp.corner[0] == "t" else photo.y1 - margin - height
    pad = math.ceil(text.font_px * 0.4 * scale)
    behind = canvas[max(0, y - pad):y + height + pad, max(0, x - pad):x + width + pad]
    light = stamp.colour == "auto" and _luma(behind) < DARK_BACKGROUND_BELOW
    colour = stamp.colour if stamp.colour != "auto" else (LIGHT_TEXT if light else DARK_TEXT)
    halo = _contrasting(colour)
    if stamp.backing:
        box = Image.new("L", (width + 2 * pad, height + 2 * pad), 0)
        ImageDraw.Draw(box).rounded_rectangle([0, 0, box.width - 1, box.height - 1], radius=pad, fill=255)
        _paint(canvas, np.asarray(box), x - pad, y - pad, _colour_value(halo, icc, canvas), 0.4)
    _paint(canvas, shadow, x - spread, y - spread, _colour_value(halo, icc, canvas), 0.45)
    _paint(canvas, ink, x - spread, y - spread, _colour_value(colour, icc, canvas), 1.0)


def _scaled(mask: np.ndarray, scale: float) -> np.ndarray:
    if scale == 1:
        return mask
    h, w = mask.shape
    size = (max(1, round(w * scale)), max(1, round(h * scale)))
    return np.asarray(Image.fromarray(mask).resize(size, Image.Resampling.LANCZOS))


def _paint(canvas: np.ndarray, mask: np.ndarray, x: int, y: int, colour: np.ndarray, opacity: float) -> None:
    """Blends `colour` into `canvas` through an 8-bit coverage mask placed at (x, y), clipped to the canvas."""
    h, w = canvas.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(w, x + mask.shape[1]), min(h, y + mask.shape[0])
    if x0 >= x1 or y0 >= y1:
        return
    alpha = mask[y0 - y:y1 - y, x0 - x:x1 - x].astype(np.float32) * (opacity / 255)
    region = canvas[y0:y1, x0:x1].astype(np.float32)
    if region.ndim == 3:
        alpha = alpha[..., None]
    region += alpha * (colour - region)
    canvas[y0:y1, x0:x1] = np.clip(np.rint(region), 0, np.iinfo(canvas.dtype).max)


def _luma(region: np.ndarray) -> float:
    if region.size == 0:
        return 0.0
    values = region.astype(np.float32) / np.iinfo(region.dtype).max
    if values.ndim == 3:
        values = values @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
    return float(values.mean())


def _contrasting(colour: RGB) -> RGB:
    r, g, b = colour
    return DARK_TEXT if 0.2126 * r + 0.7152 * g + 0.0722 * b >= 255 * DARK_BACKGROUND_BELOW else LIGHT_TEXT


def _colour_value(colour: RGB, icc: bytes | None, like: np.ndarray) -> np.ndarray:
    """`colour` (sRGB) in the picture's own colour space and bit depth."""
    gray = like.ndim == 2
    converted = _convert_colour(colour, icc, gray)
    scale = np.iinfo(like.dtype).max / 255
    return np.array(converted, dtype=np.float32) * scale


@cache
def _convert_colour(colour: RGB, icc: bytes | None, gray: bool) -> tuple[float, ...]:
    if icc is None:
        r, g, b = colour
        return ((r * 299 + g * 587 + b * 114) / 1000,) if gray else colour
    src = ImageCms.ImageCmsProfile(io.BytesIO(icc_profiles.SRGB_ICC))
    dst = ImageCms.ImageCmsProfile(io.BytesIO(icc))
    out = ImageCms.profileToProfile(Image.new("RGB", (1, 1), colour), src, dst, outputMode="L" if gray else "RGB")
    value = out.getpixel((0, 0))
    return (float(value),) if gray else tuple(float(v) for v in value)


def _gray_to_rgb(pixels: np.ndarray, icc: bytes | None) -> tuple[np.ndarray, bytes | None]:
    if icc is not None and icc[16:20] == b"GRAY" and pixels.dtype == np.uint8:
        src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        dst = ImageCms.ImageCmsProfile(io.BytesIO(icc_profiles.SRGB_ICC))
        rgb = ImageCms.profileToProfile(Image.fromarray(pixels), src, dst, outputMode="RGB")
        return np.asarray(rgb), icc_profiles.SRGB_ICC
    keep = icc if icc is not None and icc_profiles.is_rgb(icc) else None
    return np.repeat(pixels[..., None], 3, axis=2), keep


@cache
def _font(name: str, size: float) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(font_dir() / name), size, layout_engine=ImageFont.Layout.RAQM)


@cache
def _coverage(name: str) -> frozenset[int]:
    with TTFont(font_dir() / name, lazy=True) as f:
        return frozenset(f.getBestCmap())


def _runs(line: str) -> list[tuple[str, str]]:
    """Splits a line into (font, text) runs; spaces, punctuation, digits and marks stay with the run they are in."""
    runs: list[tuple[str, str]] = []
    for ch in line:
        current = runs[-1][0] if runs else None
        neutral = unicodedata.category(ch)[0] in "ZPNM"
        if current and neutral and ord(ch) in _coverage(current):
            font = current
        else:
            font = next((f for f in FONTS if ord(ch) in _coverage(f)), FONTS[0])
        if runs and runs[-1][0] == font:
            runs[-1] = (font, runs[-1][1] + ch)
        else:
            runs.append((font, ch))
    return runs


class _TextBlock:
    """The stamp's lines as an 8-bit coverage mask cropped to the ink."""

    def __init__(self, lines: tuple[str, ...], font_px: float, align_left: bool) -> None:
        self.lines, self.font_px, self.align_left = lines, font_px, align_left
        pitch = font_px * LINE_PITCH
        runs = [_runs(line) for line in lines]
        widths = [sum(_font(f, font_px).getlength(t) for f, t in r) for r in runs]
        pad = math.ceil(font_px)
        canvas_w = math.ceil(max(widths)) + 2 * pad
        canvas_h = math.ceil(pitch * (len(lines) - 1) + 3 * font_px) + 2 * pad
        mask = Image.new("L", (canvas_w, canvas_h), 0)
        draw = ImageDraw.Draw(mask)
        for i, (r, width) in enumerate(zip(runs, widths, strict=True)):
            x = pad if align_left else pad + max(widths) - width
            baseline = round(pad + 2 * font_px + i * pitch)
            for font, text in r:
                f = _font(font, font_px)
                draw.text((x, baseline), text, font=f, fill=255, anchor="ls")
                x += f.getlength(text)
        box = mask.getbbox() or (0, 0, 1, 1)
        self.mask = np.asarray(mask.crop(box))
        self.height, self.width = self.mask.shape

    def fitted(self, max_width: int) -> _TextBlock:
        size = max(6.0, self.font_px * max_width / self.width * 0.98)
        return _TextBlock(self.lines, size, self.align_left)

