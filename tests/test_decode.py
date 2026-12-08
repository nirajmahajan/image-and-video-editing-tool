import shutil

import numpy as np
import pytest
from PIL import Image

from app.core import decode as decode_module
from app.core.decode import DecodeError, decode
from app.core.icc import ADOBE_RGB_ICC, DISPLAY_P3_ICC, SRGB_ICC
from app.core.probe import Probe, probe

WHITE = (255, 255, 255)
RAWS = ["nikon.nef", "canon.cr3", "sony.arw", "fujifilm.raf", "panasonic.rw2", "iphone.dng", "pixel.dng"]
ORIENTED = [f"orientation/landscape_o{o}.jpg" for o in range(1, 9)] + [
    f"orientation/portrait_o{o}.{ext}" for o in (1, 3, 6, 8) for ext in ("jpg", "heic")
]


def corner(px: np.ndarray, where: str) -> np.ndarray:
    h, w = px.shape[:2]
    m = max(12, min(w, h) // 14) // 2
    y = m if where[0] == "t" else h - 1 - m
    x = m if where[1] == "l" else w - 1 - m
    return px[y, x, :3].astype(int)


def is_colour(rgb: np.ndarray, target: tuple[int, int, int]) -> bool:
    return bool(np.abs(rgb - np.array(target)).max() < 60)


@pytest.mark.parametrize("name", ORIENTED)
def test_orientation_upright(fixtures_dir, et, name):
    d = decode(probe(et, fixtures_dir / name), WHITE)
    portrait = name.startswith("orientation/portrait")
    assert d.pixels.shape[:2] == ((1200, 800) if portrait else (800, 1200))
    assert is_colour(corner(d.pixels, "tr"), (0, 255, 0))
    assert is_colour(corner(d.pixels, "br"), (255, 0, 0))
    assert not is_colour(corner(d.pixels, "tl"), (0, 255, 0))
    assert not is_colour(corner(d.pixels, "bl"), (255, 0, 0))


def thumbnail(px: np.ndarray, side: int = 48) -> np.ndarray:
    im = Image.fromarray((px >> 8).astype(np.uint8) if px.dtype == np.uint16 else px).convert("L")
    return np.asarray(im.resize((side, side), Image.Resampling.BOX), dtype=float)


PREVIEWED = ("nikon.nef", "canon.cr3", "iphone.dng")


@pytest.mark.parametrize("name", RAWS)
def test_raw_preview_rule_and_orientation(raw, et, monkeypatch, name):
    """Large previews are used, small ones developed; a preview turns the same way as the development."""
    p = probe(et, raw(name))
    d = decode(p, WHITE)
    expected = "raw preview" if name in PREVIEWED else "raw developed"
    assert (d.how, d.raw_preview_used) == (expected, False)
    developed = decode(p, WHITE, always_develop=True) if name in PREVIEWED else d
    assert developed.how == "raw developed"
    assert developed.pixels.dtype == np.uint16 and developed.icc == SRGB_ICC
    monkeypatch.setattr(decode_module, "PREVIEW_SHARE", 0.0)
    preview = d.pixels if name in PREVIEWED else decode(p, WHITE).pixels
    assert (preview.shape[0] > preview.shape[1]) == (developed.pixels.shape[0] > developed.pixels.shape[1])
    a, b = thumbnail(developed.pixels), thumbnail(preview)
    turns = [np.rot90(b, k) for k in range(4)] + [np.rot90(b[:, ::-1], k) for k in range(4)]
    scores = [np.corrcoef(a.ravel(), t.ravel())[0, 1] for t in turns]
    assert int(np.argmax(scores)) == 0, scores


def test_unreadable_raw_data_falls_back_to_preview(raw, et, tmp_path):
    cut = tmp_path / "cut.dng"
    data = raw("pixel.dng").read_bytes()
    cut.write_bytes(data[: int(len(data) * 0.6)])
    d = decode(probe(et, cut), WHITE)
    assert (d.how, d.raw_preview_used) == ("raw preview (raw data unreadable)", True)
    assert d.pixels.shape[:2] == (964, 1280)


def test_unicode_path_raw(raw, et, tmp_path):
    folder = tmp_path / "Pune – दिवाळी"
    folder.mkdir()
    target = folder / "IMG 1.dng"
    shutil.copy(raw("pixel.dng"), target)
    assert decode(probe(et, target), WHITE).how == "raw developed"


def test_p3_profile_kept(fixtures_dir, et):
    for name in ("color/p3.jpg", "color/p3.heic"):
        assert decode(probe(et, fixtures_dir / name), WHITE).icc == DISPLAY_P3_ICC


def test_nclx_gets_icc(fixtures_dir, et):
    assert decode(probe(et, fixtures_dir / "color/p3_nclx.heic"), WHITE).icc == DISPLAY_P3_ICC


def test_r03_gets_adobe_rgb(fixtures_dir, et):
    assert decode(probe(et, fixtures_dir / "color/r03.jpg"), WHITE).icc == ADOBE_RGB_ICC


def test_untagged_stays_untagged(fixtures_dir, et):
    d = decode(probe(et, fixtures_dir / "formats/small.jpg"), WHITE)
    assert d.icc is None and d.pixels.dtype == np.uint8 and d.pixels.shape == (800, 1200, 3)


def test_cmyk_converted(fixtures_dir, et):
    cmyk = decode(probe(et, fixtures_dir / "formats/cmyk.jpg"), WHITE)
    rgb = decode(probe(et, fixtures_dir / "formats/small.jpg"), WHITE)
    assert cmyk.pixels.shape == rgb.pixels.shape
    assert np.abs(cmyk.pixels.astype(int) - rgb.pixels.astype(int)).mean() < 4


def test_alpha_flattened_on_frame_colour(fixtures_dir, et):
    d = decode(probe(et, fixtures_dir / "formats/alpha.png"), (10, 200, 30))
    assert d.pixels.shape == (800, 1200, 3)
    assert tuple(d.pixels[400, 600]) == (10, 200, 30)
    assert tuple(d.pixels[20, 20]) != (10, 200, 30)


def test_gray_stays_gray(fixtures_dir, et):
    assert decode(probe(et, fixtures_dir / "formats/gray.jpg"), WHITE).pixels.ndim == 2


def test_16_bit_gray_kept_16_bit(et, tmp_path):
    path = tmp_path / "gray16.png"
    Image.fromarray(np.arange(0, 65536, 16, dtype=np.uint16).reshape(64, 64)).save(path)
    d = decode(probe(et, path), WHITE)
    assert d.pixels.dtype == np.uint16 and d.pixels.max() == 65520


def test_first_frame_of_animations_and_pages(fixtures_dir, et):
    for name in ("formats/animated.gif", "formats/animated.webp", "formats/multipage.tif"):
        assert decode(probe(et, fixtures_dir / name), WHITE).pixels.shape == (800, 1200, 3), name


def test_pixels_read_only(fixtures_dir, et):
    d = decode(probe(et, fixtures_dir / "orientation/landscape_o6.jpg"), WHITE)
    with pytest.raises(ValueError):
        d.pixels[0, 0] = 0


def test_unreadable_reason(fixtures_dir, et):
    reasons = []
    for name in ("formats/not_an_image.jpg", "formats/truncated.jpg", "formats/video.mov"):
        with pytest.raises(DecodeError) as e:
            decode(probe(et, fixtures_dir / name), WHITE)
        reasons.append(e.value.reason)
    assert len(set(reasons)) == 3
    assert "video" in reasons[2].lower()


def test_damaged_heic_reason(fixtures_dir, et, tmp_path):
    data = (fixtures_dir / "formats/small.heic").read_bytes()
    cut = tmp_path / "cut.heic"
    cut.write_bytes(data[: len(data) // 2])
    with pytest.raises(DecodeError):
        decode(probe(et, cut), WHITE)


def test_file_gone_before_decoding(tmp_path):
    with pytest.raises(DecodeError):
        decode(Probe.from_tags(tmp_path / "gone.jpg", {}), WHITE)
