from io import BytesIO
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageCms

from app.core.icc import ADOBE_RGB_ICC, DISPLAY_P3_ICC, SRGB_ICC, nclx_profile

SYSTEM_PROFILES = Path("/System/Library/ColorSync/Profiles")


def all_colours() -> Image.Image:
    levels = np.linspace(0, 255, 16).round().astype(np.uint8)
    r, g, b = np.meshgrid(levels, levels, levels, indexing="ij")
    return Image.fromarray(np.stack([r, g, b], -1).reshape(64, 64, 3))


def convert(im: Image.Image, src, dst) -> np.ndarray:
    return np.asarray(ImageCms.profileToProfile(im, src, dst, outputMode="RGB")).astype(int)


def profile(data: bytes) -> ImageCms.ImageCmsProfile:
    return ImageCms.ImageCmsProfile(BytesIO(data))


def test_profiles_load_and_describe():
    for data, name in ((SRGB_ICC, "sRGB"), (DISPLAY_P3_ICC, "Display P3"), (ADOBE_RGB_ICC, "Adobe RGB")):
        assert name in ImageCms.getProfileDescription(profile(data))


def test_srgb_matches_littlecms_srgb():
    out = convert(all_colours(), ImageCms.createProfile("sRGB"), profile(SRGB_ICC))
    assert np.abs(out - np.asarray(all_colours()).astype(int)).max() <= 1


@pytest.mark.parametrize(
    ("ours", "system"),
    [(DISPLAY_P3_ICC, "Display P3.icc"), (ADOBE_RGB_ICC, "AdobeRGB1998.icc")],
)
def test_matches_system_profile(ours, system):
    reference = SYSTEM_PROFILES / system
    if not reference.exists():
        pytest.skip("reference profile only on macOS")
    srgb = ImageCms.createProfile("sRGB")
    expected = convert(all_colours(), ImageCms.ImageCmsProfile(str(reference)), srgb)
    got = convert(all_colours(), profile(ours), srgb)
    assert np.abs(got - expected).max() <= 1


def test_profiles_are_deterministic():
    from app.core.icc import DISPLAY_P3, SRGB_CURVE, rgb_profile

    assert rgb_profile("Display P3 (built in)", DISPLAY_P3, SRGB_CURVE) == DISPLAY_P3_ICC


def test_nclx_profiles():
    assert nclx_profile(1, 13) is None
    assert nclx_profile(2, 2) is None
    assert nclx_profile(12, 13) == DISPLAY_P3_ICC
    for primaries, transfer, name in ((9, 8, "BT.2020, linear"), (1, 1, "BT.709, BT.709"), (11, 4, "DCI-P3")):
        data = nclx_profile(primaries, transfer)
        assert name in ImageCms.getProfileDescription(profile(data))
        convert(all_colours(), profile(data), ImageCms.createProfile("sRGB"))


def test_bt709_transfer_follows_the_bt709_curve():
    linear = ((40 / 255 + 0.099) / 1.099) ** (1 / 0.45)
    expected = 255 * (1.055 * linear ** (1 / 2.4) - 0.055)
    grey = Image.new("RGB", (1, 1), (40, 40, 40))
    got = convert(grey, profile(nclx_profile(1, 1)), ImageCms.createProfile("sRGB"))[0, 0, 0]
    assert abs(got - expected) <= 1
