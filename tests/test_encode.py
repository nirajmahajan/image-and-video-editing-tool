import hashlib
import io
import subprocess
import sys

import imagecodecs
import numpy as np
import pytest
import rawpy
from PIL import Image

from app.core.encode import GRID, ONE, Mode, _scoring_space, encode, png, tiles
from app.core.icc import differs_from_srgb
from app.core.settings import DEFAULT_PASS_MARK
from tests.conftest import allocated_peak
from app.core.icc import ADOBE_RGB_ICC, DISPLAY_P3_ICC, SRGB_ICC


def scene(w: int, h: int, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    base = np.stack([128 + 100 * np.sin(x / 70), 128 + 90 * np.cos(y / 50), 128 + 60 * np.sin((x + y) / 90)], -1)
    return np.clip(base + rng.normal(0, 6, base.shape), 0, 255).astype(np.uint8)


def test_a_frame_costs_auto_no_finer_step_on_a_jpeg_photo():
    from app.core.layout import compose
    from app.core.settings import FrameStyle, StampStyle

    buf = io.BytesIO()
    Image.fromarray(scene(1600, 1250)).save(buf, "JPEG", quality=92, subsampling=2)
    photo = np.asarray(Image.open(buf).convert("RGB"))
    plain = encode(photo, None, Mode.AUTO)
    framed = encode(compose(photo, None, (), StampStyle(), FrameStyle("classic"))[0], None, Mode.AUTO)
    assert GRID.index(framed.distance) >= GRID.index(plain.distance) - 1
    assert len(framed.data) < len(plain.data) * 1.05


def test_grid():
    assert len(GRID) == 59 and GRID[0] == 0.308319 and GRID[-1] == 2.998703 and 1.0 in GRID


@pytest.mark.parametrize("n", [1000, 1024, 2050, 6000])
def test_tiles_cover_without_duplicates(n):
    ts = tiles(n, n)
    xs = sorted({x for x, _, _, _ in ts})
    assert len(xs) == len(set(xs)) and all(x % 16 == 0 for x in xs)
    covered = np.zeros(n, bool)
    for x, _, w, _ in ts:
        covered[x:x + w] = True
        assert w <= 2047
    assert covered.all()
    assert max(x + w for x, _, w, _ in ts) == n


def test_auto_matches_phase0(raw):
    with rawpy.imread(str(raw("pixel.dng"))) as r:
        pixels = r.postprocess(use_camera_wb=True, output_bps=8, output_color=rawpy.ColorSpace.sRGB)
    out = encode(pixels, None, Mode.AUTO, pass_mark=90.0)
    assert out.distance == 0.474642
    assert out.worst is not None and out.worst >= 90 and not out.below_pass_mark


def test_auto_uses_finest_step_when_nothing_passes():
    out = encode(scene(1100, 700), None, Mode.AUTO, pass_mark=99.5)
    assert out.distance == GRID[0] and out.below_pass_mark and out.worst is not None and out.worst < 99.5


def test_auto_deterministic_across_processes():
    pixels = scene(1300, 900)
    here = hashlib.sha256(encode(pixels, None, Mode.AUTO).data).hexdigest()
    code = (
        "import hashlib, sys; import numpy as np; import app;"
        "from tests.test_encode import scene; from app.core.encode import encode, Mode;"
        "print(hashlib.sha256(encode(scene(1300, 900), None, Mode.AUTO).data).hexdigest())"
    )
    there = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.strip()
    assert here == there


def test_unchanged_is_finest_step():
    out = encode(scene(400, 300), None, Mode.UNCHANGED)
    assert out.distance == GRID[0] and out.worst is None


def test_manual_step_maps_to_grid():
    pixels = scene(400, 300)
    sizes = [len(encode(pixels, None, Mode.MANUAL, manual_step=i).data) for i in (0, ONE, len(GRID) - 1)]
    assert ONE == 30 and encode(pixels, None, Mode.MANUAL, manual_step=ONE).distance == 1.0
    assert sizes[0] > sizes[1] > sizes[2]
    with pytest.raises(ValueError):
        encode(pixels, None, Mode.MANUAL, manual_step=59)


def test_target_size_fits():
    pixels = scene(800, 600)
    middle = len(encode(pixels, None, Mode.MANUAL, manual_step=20).data)
    out = encode(pixels, None, Mode.TARGET, target_bytes=middle + 1)
    i = GRID.index(out.distance)
    assert len(out.data) <= middle + 1
    assert len(encode(pixels, None, Mode.MANUAL, manual_step=i - 1).data) > middle + 1


def test_wide_gamut_scored_in_srgb():
    assert differs_from_srgb(DISPLAY_P3_ICC) and differs_from_srgb(ADOBE_RGB_ICC)
    assert not differs_from_srgb(SRGB_ICC)
    out = encode(scene(1100, 800), DISPLAY_P3_ICC, Mode.AUTO)
    with Image.open(io.BytesIO(out.data)) as im:
        assert im.info["icc_profile"] == DISPLAY_P3_ICC
    assert out.worst is not None and out.worst >= DEFAULT_PASS_MARK


def test_untagged_output_has_no_profile():
    with Image.open(io.BytesIO(encode(scene(300, 200), None, Mode.UNCHANGED).data)) as im:
        assert "icc_profile" not in im.info


@pytest.mark.parametrize("dtype", [np.uint8, np.uint16])
@pytest.mark.parametrize("gray", [False, True])
def test_lossless_png(dtype, gray):
    rng = np.random.default_rng(3)
    top = 255 if dtype == np.uint8 else 65535
    pixels = rng.integers(0, top + 1, (37, 53) if gray else (37, 53, 3), dtype=dtype)
    out = encode(pixels, DISPLAY_P3_ICC if not gray else None, Mode.UNCHANGED, lossless_png=True)
    assert out.distance == 0.0
    np.testing.assert_array_equal(imagecodecs.png_decode(out.data), pixels)
    with Image.open(io.BytesIO(out.data)) as im:
        assert im.info.get("icc_profile") == (None if gray else DISPLAY_P3_ICC)


def test_png_helper_matches_encode():
    pixels = scene(64, 48)
    assert png(pixels, None) == encode(pixels, None, Mode.UNCHANGED, lossless_png=True).data


def test_gray_and_sixteen_bit_auto():
    gray = scene(1100, 700)[..., 0].copy()
    out = encode(gray, None, Mode.AUTO)
    with Image.open(io.BytesIO(out.data)) as im:
        assert im.mode == "L"
    deep = (scene(1100, 700).astype(np.uint16) * 257)
    assert encode(deep, None, Mode.AUTO).worst >= DEFAULT_PASS_MARK


def test_scoring_space_makes_no_whole_image_temporaries():
    deep = np.full((3000, 4000, 3), 40000, np.uint16)
    reference = _scoring_space(deep, DISPLAY_P3_ICC)[0]
    assert reference.dtype == np.uint8 and reference.shape == deep.shape
    assert allocated_peak(lambda: _scoring_space(deep, DISPLAY_P3_ICC)) < 2 * reference.nbytes


def test_scoring_space_rounds_sixteen_bit_to_nearest():
    deep = np.array([[[0, 128, 129], [257, 32896, 65535]]], np.uint16)
    np.testing.assert_array_equal(_scoring_space(deep, None)[0], [[[0, 0, 1], [1, 128, 255]]])

