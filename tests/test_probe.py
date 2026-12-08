import pytest

from app.core.probe import probe, probe_many


def test_probe_types_by_content(fixtures_dir, et):
    assert probe(et, fixtures_dir / "formats/not_an_image.jpg").file_type == "TXT"
    p = probe(et, fixtures_dir / "formats/no_extension")
    assert (p.file_type, p.mime) == ("JPEG", "image/jpeg")


def test_probe_size_and_orientation(fixtures_dir, et):
    p = probe(et, fixtures_dir / "orientation/portrait_o6.jpg")
    assert (p.width, p.height, p.orientation) == (1200, 800, 6)
    assert probe(et, fixtures_dir / "photo/photo_24mp.jpg").pixels == 24_000_000


def test_probe_gps_signs(fixtures_dir, et):
    assert probe(et, fixtures_dir / "metadata/gps_city.jpg").gps == pytest.approx((18.5204, 73.8567))
    assert probe(et, fixtures_dir / "metadata/gps_ocean.jpg").gps == pytest.approx((-0.5, -30.0))
    assert probe(et, fixtures_dir / "formats/small.jpg").gps is None


@pytest.mark.parametrize(
    ("name", "motion", "gain_map"),
    [
        ("formats/small.jpg", False, False),
        ("metadata/motion_photo.jpg", True, False),
        ("ultrahdr_motion.jpg", True, True),
        ("apple_gainmap.jpg", False, True),
    ],
)
def test_probe_motion_and_gain_map(fixtures_dir, raw, et, name, motion, gain_map):
    path = fixtures_dir / name if "/" in name else raw(name)
    p = probe(et, path)
    assert (p.motion_video, p.gain_map) == (motion, gain_map)


@pytest.mark.parametrize(
    ("name", "animated"),
    [("formats/animated.gif", True), ("formats/animated.webp", True), ("formats/small.webp", False),
     ("formats/multipage.tif", False), ("formats/small.png", False)],
)
def test_probe_animated(fixtures_dir, et, name, animated):
    assert probe(et, fixtures_dir / name).animated is animated


def test_probe_colour_and_iptc(fixtures_dir, et):
    p3, r03, plain, iptc = probe_many(et, [fixtures_dir / n for n in (
        "color/p3.jpg", "color/r03.jpg", "formats/small.jpg", "metadata/keywords_caption.jpg")])
    assert (p3.has_icc, r03.has_icc, plain.has_icc) == (True, False, False)
    assert r03.interop_index == "R03"
    assert (iptc.has_iptc, plain.has_iptc) == (True, False)


def test_probe_many_in_batches_keeps_order(fixtures_dir, et):
    names = ["formats/small.png", "formats/small.jpg", "formats/not_an_image.jpg"] * 150
    found = probe_many(et, [fixtures_dir / n for n in names])
    assert [p.file_type for p in found] == ["PNG", "JPEG", "TXT"] * 150
