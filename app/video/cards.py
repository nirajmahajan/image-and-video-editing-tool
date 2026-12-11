"""Draws a title card: white text centred on near-black, at the video's frame size."""

from __future__ import annotations

import unicodedata
from functools import cache
from pathlib import Path

from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

from app.tools import font_dir
from app.video.model import TitleCard

BACKGROUND = 16
TITLE_PX = 0.085  # of the frame's height
SUBTITLE_PX = 0.045
SUBTITLE_SHADE = 0.8  # of the title's brightness
LINE_GAP = 0.9  # between the title's baseline and the subtitle's cap height, in subtitle sizes
WIDTH_USED = 0.9
_FONTS = {"Bold": ("NotoSans-Bold.ttf", "NotoSansDevanagari-Bold.ttf"),
          "Regular": ("NotoSans-Regular.ttf", "NotoSansDevanagari-Regular.ttf")}
_CAP_HEIGHT = 0.71  # Noto Sans, in font sizes


@cache
def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(font_dir() / name), size, layout_engine=ImageFont.Layout.RAQM)


@cache
def _coverage(name: str) -> frozenset[int]:
    with TTFont(font_dir() / name, lazy=True) as f:
        return frozenset(f.getBestCmap())


def _runs(text: str, fonts: tuple[str, ...]) -> list[tuple[str, str]]:
    """(font, text) runs; spaces, punctuation, digits and marks stay with the run they are in."""
    runs: list[tuple[str, str]] = []
    for ch in text:
        current = runs[-1][0] if runs else None
        if current and unicodedata.category(ch)[0] in "ZPNM" and ord(ch) in _coverage(current):
            font = current
        else:
            font = next((f for f in fonts if ord(ch) in _coverage(f)), fonts[0])
        if runs and runs[-1][0] == font:
            runs[-1] = (font, runs[-1][1] + ch)
        else:
            runs.append((font, ch))
    return runs


def _line(draw: ImageDraw.ImageDraw, text: str, weight: str, px: int, baseline: float, width: int,
          shade: int) -> None:
    runs = _runs(text, _FONTS[weight])
    length = sum(_font(f, px).getlength(t) for f, t in runs)
    if length > width * WIDTH_USED:
        px = max(6, int(px * width * WIDTH_USED / length))
        length = sum(_font(f, px).getlength(t) for f, t in runs)
    x = (width - length) / 2
    for name, part in runs:
        font = _font(name, px)
        draw.text((x, baseline), part, font=font, fill=(shade, shade, shade), anchor="ls")
        x += font.getlength(part)


def write_card(card: TitleCard, width: int, height: int, dst: Path, white: int = 255) -> None:
    """Saves the card as a PNG; `white` is the title's level, lower for HDR videos so it isn't glaring."""
    draw_card(card, width, height, white).save(dst, "PNG")


def draw_card(card: TitleCard, width: int, height: int, white: int = 255) -> Image.Image:
    image = Image.new("RGB", (width, height), (BACKGROUND,) * 3)
    draw = ImageDraw.Draw(image)
    title_px, sub_px = max(8, round(height * TITLE_PX)), max(6, round(height * SUBTITLE_PX))
    title, subtitle = (" ".join(text.split()) for text in (card.title, card.subtitle))  # tabs can't be drawn
    block = title_px * _CAP_HEIGHT + (sub_px * (LINE_GAP + _CAP_HEIGHT) if subtitle else 0)
    baseline = (height - block) / 2 + title_px * _CAP_HEIGHT
    _line(draw, title, "Bold", title_px, baseline, width, white)
    if subtitle:
        _line(draw, subtitle, "Regular", sub_px, baseline + sub_px * (LINE_GAP + _CAP_HEIGHT), width,
              round(white * SUBTITLE_SHADE))
    return image
