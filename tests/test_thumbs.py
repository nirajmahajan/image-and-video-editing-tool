import io
import os
import shutil
import time

import numpy as np
import pytest
from PIL import Image, ImageCms

from app.core import thumbs
from app.core.decode import small
from app.core.icc import DISPLAY_P3_ICC, SRGB_ICC
from app.core.thumbs import THUMB_PX, ThumbCache, thumbnail
from tests.test_decode import ORIENTED, corner, is_colour


@pytest.mark.parametrize("name", ORIENTED)
def test_thumbnail_upright_every_orientation(fixtures_dir, name):
    t = thumbnail(fixtures_dir / name)
    assert t is not None and t.dtype == np.uint8 and t.shape[2] == 3
    portrait = name.startswith("orientation/portrait")
    assert (t.shape[0] > t.shape[1]) == portrait and max(t.shape[:2]) == THUMB_PX
    assert is_colour(corner(t, "tr"), (0, 255, 0))
    assert is_colour(corner(t, "br"), (255, 0, 0))
    assert not is_colour(corner(t, "tl"), (0, 255, 0))
    assert not is_colour(corner(t, "bl"), (255, 0, 0))


def test_raw_thumbnail_from_embedded_preview(raw):
    start = time.perf_counter()
    t = thumbnail(raw("nikon.nef"))
    assert time.perf_counter() - start < 1.0
    assert t is not None and max(t.shape[:2]) <= THUMB_PX and t.dtype == np.uint8


def test_wide_gamut_converted(tmp_path):
    """A Display P3 photo, tagged by an ICC profile or by nclx alone, comes out in sRGB."""
    srgb = (200, 60, 40)
    to_p3 = ImageCms.buildTransform(ImageCms.ImageCmsProfile(io.BytesIO(SRGB_ICC)),
                                    ImageCms.ImageCmsProfile(io.BytesIO(DISPLAY_P3_ICC)), "RGB", "RGB")
    p3 = ImageCms.applyTransform(Image.new("RGB", (400, 300), srgb), to_p3)
    p3.save(tmp_path / "p3.png", icc_profile=DISPLAY_P3_ICC)
    p3.save(tmp_path / "p3.heic", quality=95, color_primaries=12, transfer_characteristic=13,
            matrix_coefficients=6, full_range_flag=1)
    for name in ("p3.png", "p3.heic"):
        stored, _ = small(tmp_path / name, THUMB_PX)
        t = thumbnail(tmp_path / name)
        assert t is not None
        assert np.abs(stored[150, 200].astype(int) - srgb).max() >= 10
        assert np.abs(t[150, 200].astype(int) - srgb).max() <= 3, name


def test_gray_and_sixteen_bit_become_8bit_rgb(fixtures_dir):
    for name in ("formats/gray.jpg", "formats/small_16bit.png", "formats/small_16bit.tif", "formats/cmyk.jpg"):
        t = thumbnail(fixtures_dir / name)
        assert t is not None and t.dtype == np.uint8 and t.shape[2] == 3, name


def test_cache_hit_skips_decode(fixtures_dir, tmp_path, monkeypatch):
    photo = tmp_path / "a.jpg"
    shutil.copy(fixtures_dir / "orientation/landscape_o6.jpg", photo)
    cache = ThumbCache(tmp_path / "thumbs")
    assert cache.get(photo) is None
    t = thumbnail(photo)
    assert t is not None
    cache.put(photo, t)
    monkeypatch.setattr(thumbs, "small", lambda *a: pytest.fail("decoded again"))
    hit = cache.get(photo)
    assert hit is not None and hit.shape == t.shape
    assert np.abs(hit.astype(int) - t).mean() < 8
    assert [p.suffix for p in (tmp_path / "thumbs").iterdir()] == [".jpg"]


def test_changed_file_misses_cache(fixtures_dir, tmp_path):
    photo = tmp_path / "a.jpg"
    shutil.copy(fixtures_dir / "orientation/landscape_o1.jpg", photo)
    cache = ThumbCache(tmp_path / "thumbs")
    t = thumbnail(photo)
    assert t is not None
    cache.put(photo, t)
    shutil.copy(fixtures_dir / "orientation/portrait_o1.jpg", photo)
    stat = photo.stat()
    os.utime(photo, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    assert cache.get(photo) is None


def test_unreadable_gives_none(fixtures_dir, tmp_path):
    assert thumbnail(fixtures_dir / "formats/video.mov") is None
    assert thumbnail(tmp_path / "missing.jpg") is None
    empty = tmp_path / "empty.jpg"
    empty.write_bytes(b"")
    assert thumbnail(empty) is None
    assert ThumbCache(tmp_path / "thumbs").get(tmp_path / "missing.jpg") is None
