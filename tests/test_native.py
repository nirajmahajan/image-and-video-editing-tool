from io import BytesIO

import numpy as np
import pytest
from PIL import Image, ImageCms

from app.core.native import NativeError, jpegli_encode, ssimulacra2


def photo_like(w: int = 1200, h: int = 800, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    base = np.stack([x / w * 255, y / h * 255, (x + y) / (w + h) * 255], axis=2)
    texture = rng.normal(0, 12, (h, w, 3)).astype(np.float32)
    return np.clip(base + texture, 0, 255).astype(np.uint8)


def decode(data: bytes) -> np.ndarray:
    return np.asarray(Image.open(BytesIO(data)).convert("RGB"))


def srgb_icc() -> bytes:
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def test_encode_deterministic():
    img = photo_like()
    outs = {jpegli_encode(img, 1.0, None) for _ in range(3)}
    assert len(outs) == 1


def test_encode_embeds_icc():
    icc = srgb_icc()
    out = jpegli_encode(photo_like(), 1.0, icc)
    assert Image.open(BytesIO(out)).info["icc_profile"] == icc


def test_encode_is_444_baseline():
    im = Image.open(BytesIO(jpegli_encode(photo_like(), 1.0, None)))
    assert im.layers == 3
    assert all(h == 1 and v == 1 for _, h, v, _ in im.layer)
    assert not im.info.get("progressive") and not im.info.get("progression")


def test_encode_accepts_uint16_and_gray():
    img16 = photo_like().astype(np.uint16) * 257
    rgb = Image.open(BytesIO(jpegli_encode(img16, 1.0, None)))
    assert (rgb.size, rgb.mode) == ((1200, 800), "RGB")
    gray = Image.open(BytesIO(jpegli_encode(photo_like()[:, :, 0], 1.0, None)))
    assert (gray.size, gray.mode) == ((1200, 800), "L")


def test_encode_follows_row_stride():
    img = photo_like()
    cropped = img[:, 100:900]
    assert jpegli_encode(cropped, 1.0, None) == jpegli_encode(cropped.copy(), 1.0, None)


@pytest.mark.parametrize(
    "bad",
    [np.zeros((8, 8, 4), np.uint8), np.zeros((8, 8, 3), np.float32), np.zeros((0, 8, 3), np.uint8)],
    ids=["four-channels", "float", "empty"],
)
def test_encode_rejects_bad_input(bad):
    with pytest.raises(NativeError):
        jpegli_encode(bad, 1.0, None)


def test_ssimulacra2_identical_is_100():
    img = photo_like()
    assert ssimulacra2(img, img) == pytest.approx(100.0)


def test_ssimulacra2_orders_quality():
    img = photo_like()
    fine = ssimulacra2(img, decode(jpegli_encode(img, 0.5, None)))
    coarse = ssimulacra2(img, decode(jpegli_encode(img, 3.0, None)))
    assert 100 > fine > coarse


@pytest.mark.parametrize("size", [(1, 1), (7, 5), (16, 16)])
def test_ssimulacra2_tiny_images(size):
    img = photo_like(*size)
    assert ssimulacra2(img, img) == pytest.approx(100.0)


def test_ssimulacra2_rejects_mismatch():
    with pytest.raises(NativeError):
        ssimulacra2(photo_like(), photo_like(1200, 801))
