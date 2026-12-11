import dataclasses
from types import SimpleNamespace

import numpy as np
import pytest

from app.core.decode import Decoded
from app.core.layout import compose
from app.core.settings import FrameStyle, Settings, StampStyle
from app.workspace.prefs import Prefs
from app.workspace.preview import Previewer
from app.workspace.session import Session
from tests.test_plan import tree

LINES = ("© RVM", "Pune, Maharashtra", "2 Nov 2024")
GRAY = 128


@pytest.fixture
def photo(tmp_path):
    """A flat gray 3000×2000 photo behind a decoder that counts its calls."""
    path = tmp_path / "flat.jpg"
    path.write_bytes(b"stand-in")
    pixels = np.full((2000, 3000, 3), GRAY, np.uint8)
    calls = []

    def decoder(probe, flatten_on, always_develop):
        calls.append((probe.path, flatten_on, always_develop))
        return Decoded(pixels.copy(), None, "test", False)

    info = SimpleNamespace(probe=SimpleNamespace(path=path), stamp_lines=LINES)
    return SimpleNamespace(info=info, pixels=pixels, calls=calls, previewer=Previewer(decoder))


def text_box(out: np.ndarray, base: np.ndarray | None = None) -> tuple[float, float, float, float]:
    """The drawn text as shares of the picture: left, top, right, bottom. The outer 1.5% (the frame) is left out."""
    h, w = out.shape[:2]
    m = round(min(h, w) * 0.015)
    inner = out[m:h - m, m:w - m].astype(int)
    ref = GRAY if base is None else base[m:h - m, m:w - m].astype(int)
    ys, xs = np.nonzero(np.abs(inner - ref).max(axis=2) > 40)
    return ((xs.min() + m) / w, (ys.min() + m) / h, (xs.max() + m) / w, (ys.max() + m) / h)


def test_whole_matches_full_compose_proportions(photo):
    for frame in ("classic", "mat", "none"):
        settings = Settings(frame=FrameStyle(kind=frame))
        full, _ = compose(photo.pixels, None, LINES, settings.stamp, settings.frame)
        small = photo.previewer.whole(photo.info, settings, 600)
        assert max(small.shape[:2]) <= 600 * 1.05 and small.dtype == np.uint8 and small.shape[2] == 3
        assert small.shape[1] / small.shape[0] == pytest.approx(full.shape[1] / full.shape[0], abs=0.01)
        for a, b in zip(text_box(small), text_box(full), strict=True):
            assert a == pytest.approx(b, abs=0.01)


def test_settings_change_reuses_decode(photo):
    s = Settings()
    for changed in (s, dataclasses.replace(s, frame=FrameStyle(kind="mat")),
                    dataclasses.replace(s, stamp=StampStyle(corner="tl", size_pct=3.0))):
        photo.previewer.whole(photo.info, changed, 600)
    photo.previewer.close_up(photo.info, s, 400, 300)
    assert len(photo.calls) == 1
    photo.previewer.whole(photo.info, dataclasses.replace(s, frame=FrameStyle(colour=(0, 0, 0))), 600)
    assert len(photo.calls) == 2 and photo.calls[1][1] == (0, 0, 0)


def test_close_up_is_full_size_corner(photo):
    for corner, frame in (("br", "classic"), ("tl", "classic"), ("tl", "band")):
        settings = Settings(stamp=StampStyle(corner=corner), frame=FrameStyle(kind=frame))
        full, _ = compose(photo.pixels, None, LINES, settings.stamp, settings.frame)
        crop = photo.previewer.close_up(photo.info, settings, 400, 300)
        h, w = full.shape[:2]
        y0 = h - 300 if corner[0] == "b" or frame == "band" else 0
        x0 = w - 400 if corner[1] == "r" else 0
        assert crop.shape == (300, 400, 3)
        assert np.array_equal(crop, full[y0:y0 + 300, x0:x0 + 400])
        assert (np.abs(crop.astype(int) - GRAY).max(axis=2) > 40).any()


def test_close_up_follows_resize(photo):
    settings = Settings(resize=("long", 1500))
    crop = photo.previewer.close_up(photo.info, settings, 2000, 2000)
    assert crop.shape[1] <= 1500 * 1.02


def test_no_place_photo_has_no_place_line(tmp_path, fixtures_dir, et):
    root = tree(tmp_path, fixtures_dir, {"pune.jpg": "metadata/gps_city.jpg", "near.jpg": "formats/small.jpg"})
    for name, day in (("pune.jpg", 2), ("near.jpg", 9)):  # a week apart, so the second borrows no place
        et.run("-overwrite_original", f"-DateTimeOriginal=2024:11:0{day} 09:14:00", str(root / name))
    session = Session(et, tmp_path / "app", Prefs(owner="© RVM"))
    session.set_inputs([root])
    infos = {p.src.name: p for p in session.snapshot().photos}
    pune, near = infos["pune.jpg"], infos["near.jpg"]
    assert pune.place is not None and near.place is None
    assert len(pune.stamp_lines) == 3 and len(near.stamp_lines) == 2
    assert not any(pune.place.text in line for line in near.stamp_lines)
    previewer, settings = Previewer(), session.settings
    heights = {}
    for name, info in (("pune", pune), ("near", near)):
        plain = previewer.whole(dataclasses.replace(info, stamp_lines=()), settings, 600)
        shown = previewer.whole(info, settings, 600)
        _, top, _, bottom = text_box(shown, plain)
        heights[name] = (bottom - top) * shown.shape[0] / min(shown.shape[:2])
    assert heights["near"] < 0.75 * heights["pune"]
