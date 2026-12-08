import ctypes
import subprocess
import sys

import pytest

from app.tools import exiftool_cmd, font_dir, geo_dir, native_lib

FONTS = {
    "NotoSans-Regular.ttf",
    "NotoSans-Bold.ttf",
    "NotoSansDevanagari-Regular.ttf",
    "NotoSansDevanagari-Bold.ttf",
}


def test_exiftool_runs():
    out = subprocess.run([*exiftool_cmd(), "-ver"], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "13.66"


@pytest.mark.parametrize("name", ["jpegliwrap", "ssimu2"])
def test_native_libs_load(name):
    ctypes.CDLL(str(native_lib(name)))


def test_fonts_and_geo_present():
    assert FONTS <= {p.name for p in font_dir().glob("*.ttf")}
    assert (geo_dir() / "Geolocation.dat").is_file()


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows ships two ssimu2 builds")
def test_both_windows_ssimu2_builds_load():
    for name in ("ssimu2.dll", "ssimu2_v3.dll"):
        ctypes.CDLL(str(native_lib("ssimu2").with_name(name)))


def test_complex_script_shaping_available():
    from PIL import features

    assert features.check("raqm")
