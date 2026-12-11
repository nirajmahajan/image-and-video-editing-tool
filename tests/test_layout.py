import io
import os
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageCms, ImageFont

from app.core.icc import DISPLAY_P3_ICC, SRGB_ICC
from app.core.layout import FONTS, _font, compose, render_lines, resize, stamp_fields
from app.core.probe import probe
from app.core.settings import FrameStyle, StampStyle
from app.tools import font_dir

GOLDEN = Path(__file__).parent / "golden"
LINES = ("© RVM", "Shaniwar Wada, Pune", "8 Aug 2024")


def scene(w: int, h: int) -> np.ndarray:
    """Smooth synthetic photo: dark at the bottom, light at the top, so both text colours appear."""
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    r = 230 - 200 * y / h
    g = 200 - 150 * y / h + 20 * np.sin(x / 40)
    b = 120 + 100 * x / w
    return np.clip(np.stack([r, g, b], -1), 0, 255).astype(np.uint8)


def assert_matches_golden(pixels: np.ndarray, name: str) -> None:
    path = GOLDEN / f"{name}.png"
    if os.environ.get("UPDATE_GOLDENS"):
        GOLDEN.mkdir(exist_ok=True)
        Image.fromarray(pixels).save(path, optimize=True)
    expected = np.asarray(Image.open(path))
    assert pixels.shape == expected.shape
    differs = np.abs(pixels.astype(int) - expected.astype(int)).max(axis=-1) > 8
    assert differs.mean() < 0.001, f"{name}: {differs.sum()} pixels differ"


def test_missing_field_drops_separator():
    fields = {"owner": None, "place": None, "date": "8 Aug 2024"}
    assert render_lines(("{place}, {date}",), fields) == ("8 Aug 2024",)
    assert render_lines(("© {owner}", "{place}"), fields) == ()
    assert render_lines(("Taken {date} at {place}",), fields) == ("Taken 8 Aug 2024",)
    assert render_lines(("{date}, {place}",), {"date": None, "place": "Pune"}) == ("Pune",)
    assert render_lines(("Family trip", "{unknown}"), fields) == ("Family trip",)


@pytest.mark.parametrize(("kind", "w", "h"), [(k, w, h) for k in ("none", "classic", "mat", "band")
                                              for w, h in ((960, 640), (640, 960))])
def test_golden_layouts(kind, w, h):
    corner = "br" if w > h else "bl"
    out, icc = compose(scene(w, h), None, LINES, StampStyle(corner=corner), FrameStyle(kind))
    assert icc is None
    assert_matches_golden(out, f"{kind}_{w}x{h}")


@pytest.mark.parametrize("kind", ["classic", "mat", "band"])
@pytest.mark.parametrize(("w", "h"), [(640, 960), (960, 640), (1600, 1250), (3213, 5712), (333, 500)])
def test_frames_keep_the_photo_on_the_8_px_jpeg_block_grid(kind, w, h):
    # A JPEG photo moved off its 8 px blocks re-encodes far bigger at the same quality.
    out, _ = compose(np.full((h, w, 3), 77, np.uint8), None, (), StampStyle(), FrameStyle(kind))
    rows, cols = np.nonzero((out == 77).all(axis=-1))
    assert rows.min() % 8 == 0 and cols.min() % 8 == 0
    assert (rows.max() - rows.min() + 1, cols.max() - cols.min() + 1) == (h, w)


def test_devanagari_shaped():
    assert font_dir().joinpath(FONTS[1]).exists()
    shaped = _font(FONTS[1], 60)
    basic = ImageFont.truetype(str(font_dir() / FONTS[1]), 60, layout_engine=ImageFont.Layout.BASIC)
    assert shaped.getlength("क्ष") < basic.getlength("क्ष")
    out, _ = compose(np.full((400, 600, 3), 40, np.uint8), None, ("पुणे, महाराष्ट्र",), StampStyle(size_pct=8),
                     FrameStyle("none"))
    assert_matches_golden(out, "devanagari")


def ink_box(a: np.ndarray, b: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(np.abs(a.astype(int) - b.astype(int)).max(axis=-1))
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def run_length(row: np.ndarray, start: int = 0) -> int:
    n = start
    while n < len(row) and (row[n] == row[start]).all():
        n += 1
    return n - start


def test_sizes_proportional():
    measured = []
    for w, h in ((1200, 800), (6000, 4000), (4000, 6000)):
        grey = np.full((h, w, 3), 128, np.uint8)
        framed, _ = compose(grey, None, (), StampStyle(), FrameStyle("classic"))
        stamped, _ = compose(grey, None, LINES, StampStyle(), FrameStyle("classic"))
        x0, y0, x1, y1 = ink_box(framed, stamped)
        row = framed[framed.shape[0] // 2]
        outer = run_length(row)
        inner = run_length(row, outer)
        short = min(w, h)
        assert outer == inner and outer % 4 == 0 and abs(outer - short * 0.004) <= 2  # on the JPEG block grid
        measured.append((short, y1 - y0, x1 - x0, framed.shape[1] - 1 - x1 - outer - inner))
    base = measured[0][0]
    for short, *values in measured[1:]:
        for got, ref in zip(values, measured[0][1:], strict=True):
            assert abs(got * base / short - ref) <= 1.5, (short, values, measured[0])


@pytest.mark.parametrize("kind", ["none", "classic", "band"])
def test_a_small_copy_shows_the_stamp_as_the_output_shrunk(kind):
    """On a screen at 100% the preview is a few hundred pixels: its stamp must not be redrawn at a few pixels."""
    grey = np.full((3000, 4000, 3), 128, np.uint8)
    output, _ = compose(grey, None, LINES, StampStyle(), FrameStyle(kind))
    small, _ = compose(grey[:225, :300], None, LINES, StampStyle(), FrameStyle(kind), full_short=3000)
    shrunk = np.asarray(Image.fromarray(output).resize(small.shape[1::-1], Image.Resampling.LANCZOS))
    corner = (slice(-40, None), slice(-120, None))
    diff = np.abs(small[corner].astype(int) - shrunk[corner].astype(int)).mean()
    assert diff < 5, diff  # redrawn at 6 px it was 9 to 37 off, and its lines ran into each other


def test_auto_colour():
    for level, expect_light in ((20, True), (235, False)):
        flat = np.full((800, 1200, 3), level, np.uint8)
        out, _ = compose(flat, None, ("WWWW",), StampStyle(size_pct=10), FrameStyle("none"))
        x0, y0, x1, y1 = ink_box(flat, out)
        text = out[y0:y1, x0:x1].reshape(-1, 3).astype(int)
        extreme = text.max() if expect_light else text.min()
        assert (extreme > 240) if expect_light else (extreme < 40), level


def test_band_text_below_photo():
    photo = scene(900, 600)
    edge = 8  # 1.5% of 600, on the 8 px JPEG block grid
    empty, _ = compose(photo, None, (), StampStyle(), FrameStyle("band"))
    assert empty.shape == (600 + 2 * edge, 900 + 2 * edge, 3)
    out, _ = compose(photo, None, LINES, StampStyle(), FrameStyle("band"))
    np.testing.assert_array_equal(out[edge:edge + 600, edge:edge + 900], photo)
    assert (out[:edge] == 255).all() and (out[:, :edge] == 255).all()
    band = out[edge + 600:]
    assert band.shape[0] > 3 * round(600 * 0.022) and (band < 100).any()


def test_long_text_fits_narrow_photo():
    narrow = np.full((1200, 300, 3), 60, np.uint8)
    out, _ = compose(narrow, None, ("A very long place name that cannot fit, Maharashtra",), StampStyle(),
                     FrameStyle("none"))
    x0, _, x1, _ = ink_box(narrow, out)
    assert x0 > 0 and x1 < 299


def test_wide_gamut_frame_colour_converted():
    out, icc = compose(np.zeros((400, 600, 3), np.uint8), DISPLAY_P3_ICC, (), StampStyle(),
                       FrameStyle("mat", colour=(255, 0, 0)))
    assert icc == DISPLAY_P3_ICC
    srgb = ImageCms.ImageCmsProfile(io.BytesIO(SRGB_ICC))
    p3 = ImageCms.ImageCmsProfile(io.BytesIO(DISPLAY_P3_ICC))
    expected = ImageCms.profileToProfile(Image.new("RGB", (1, 1), (255, 0, 0)), srgb, p3).getpixel((0, 0))
    assert tuple(out[0, 0]) == expected
    assert expected != (255, 0, 0)


def test_gray_stays_gray_unless_colour_needed():
    gray = np.full((400, 600), 100, np.uint8)
    out, _ = compose(gray, None, LINES, StampStyle(), FrameStyle("classic"))
    assert out.ndim == 2
    out, _ = compose(gray, None, LINES, StampStyle(), FrameStyle("mat", colour=(200, 30, 30)))
    assert out.ndim == 3 and tuple(out[0, 0]) == (200, 30, 30)


def test_sixteen_bit_kept():
    deep = np.full((400, 600, 3), 30000, np.uint16)
    out, _ = compose(deep, None, LINES, StampStyle(), FrameStyle("classic"))
    assert out.dtype == np.uint16 and tuple(out[0, 0]) == (65535, 65535, 65535)
    assert out.max() == 65535 and out[out.shape[0] // 2, out.shape[1] // 2, 0] == 30000


def test_resize():
    photo = np.zeros((4000, 6000, 3), np.uint8)
    assert resize(photo, ("long", 2048)).shape == (1365, 2048, 3)
    assert resize(photo, ("pct", 50)).shape == (2000, 3000, 3)
    assert resize(photo, ("long", 8000)) is photo
    assert resize(photo, "none") is photo
    deep = np.full((400, 600, 3), 40000, np.uint16)
    small = resize(deep, ("pct", 50))
    assert small.dtype == np.uint16 and small.shape == (200, 300, 3) and abs(int(small[100, 150, 0]) - 40000) <= 1


def test_stamp_fields_from_metadata(raw, et):
    fields = stamp_fields(probe(et, raw("nikon.nef")), None, None, " ", None, "8 Aug 2024")
    assert fields["camera"] == "NIKON D850"
    assert fields["exposure"] == "1/160 s · f/9 · ISO 64 · 35 mm"
    assert fields["lens"] is None and fields["owner"] is None and fields["date"] is None
    assert stamp_fields(probe(et, raw("pixel.dng")), None, None, None, None, "8 Aug 2024")["camera"] == \
        "Google Pixel 7 Pro"
