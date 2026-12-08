import shutil

import numpy as np
import pytest
from PIL import Image

from app.core.encode import GRID, ONE
from app.core.fingerprint import (
    Fingerprint, Origin, _grid_tables, _tables, grid_step, image_hash, old_tool_frame, origin, read_fingerprint,
)
from app.core.native import jpegli_encode
from app.core.probe import probe
from tests.conftest import allocated_peak


def scene(w: int = 320, h: int = 240, seed: int = 0) -> np.ndarray:
    y, x = np.mgrid[0:h, 0:w]
    rng = np.random.default_rng(seed)
    base = np.stack([128 + 90 * np.sin(x / 23), 128 + 80 * np.cos(y / 17), 128 + 60 * np.sin((x + y) / 31)], -1)
    return np.clip(base + rng.normal(0, 8, base.shape), 0, 255).astype(np.uint8)


def tag(et, path, fp: Fingerprint) -> None:
    et.run("-overwrite_original", *(f"-{k}={v}" for k, v in fp.tag_values().items()), str(path))


def test_tag_roundtrip(fixtures_dir, et, tmp_path):
    path = shutil.copy(fixtures_dir / "formats/small.jpg", tmp_path / "a.jpg")
    fp = Fingerprint("0.1.0", "abc123", ("stamp", "frame", "auto"), "deadbeef")
    tag(et, path, fp)
    assert read_fingerprint(probe(et, path).tags) == fp
    assert read_fingerprint(probe(et, fixtures_dir / "formats/small.jpg").tags) is None


def test_image_hash_ignores_metadata_edits(fixtures_dir, et, tmp_path):
    path = shutil.copy(fixtures_dir / "formats/small.jpg", tmp_path / "a.jpg")
    before = image_hash(et, path)
    et.run("-overwrite_original", "-XMP-dc:Subject+=later", "-IPTC:Keywords+=later", "-IFD0:Artist=someone", str(path))
    assert image_hash(et, path) == before and len(before) == 64
    path.write_bytes(jpegli_encode(scene(), 1.0, None))
    assert image_hash(et, path) != before


def test_ours_same_passes_through(et, tmp_path):
    path = tmp_path / "ours.jpg"
    path.write_bytes(jpegli_encode(scene(), GRID[ONE], None))
    tag(et, path, Fingerprint("0.1.0", "S1", ("auto",), image_hash(et, path)))
    p = probe(et, path)
    assert origin(et, p, "S1") == Origin.OURS_SAME
    assert origin(et, p, "S2") == Origin.OURS_OTHER

    edited = tmp_path / "edited.jpg"
    Image.fromarray(scene()[::-1].copy()).save(edited, quality=92)
    et.run("-overwrite_original", "-tagsFromFile", str(path), "-XMP-ivet:all", str(edited))
    assert origin(et, probe(et, edited), "S1") == Origin.OURS_OTHER


@pytest.mark.parametrize("step", [0, ONE, len(GRID) - 1])
@pytest.mark.parametrize("gray", [False, True])
def test_untagged_detected_by_tables(et, tmp_path, step, gray):
    pixels = scene()[..., 1].copy() if gray else scene()
    path = tmp_path / "untagged.jpg"
    path.write_bytes(jpegli_encode(pixels, GRID[step], None))
    assert grid_step(path) == step
    assert origin(et, probe(et, path), "any") == Origin.OURS_UNTAGGED


def test_other_files_are_new(fixtures_dir, et):
    for name in ("formats/small.jpg", "formats/small.png", "photo/photo_24mp.jpg"):
        assert origin(et, probe(et, fixtures_dir / name), "any") == Origin.NEW


def test_grid_tables_distinct_and_independent_of_the_image():
    assert len(_grid_tables()) == 2 * len(GRID)
    for step in (0, 17, ONE, 45, len(GRID) - 1):
        for seed in (1, 2):
            assert _grid_tables()[_tables(jpegli_encode(scene(seed=seed), GRID[step], None))] == step


def test_old_tool_frame_detected(fixtures_dir):
    with Image.open(fixtures_dir / "old_tool/classic.jpg") as im:
        framed = np.asarray(im.convert("RGB"))
    assert old_tool_frame(framed)
    assert old_tool_frame(framed.astype(np.uint16) * 257)


def test_old_tool_frame_reads_only_the_borders():
    old_tool_frame(np.full((300, 400, 3), 30000, np.uint16))  # numpy imports numpy.ma on the first percentile
    deep = np.full((4000, 6000, 3), 30000, np.uint16)
    assert allocated_peak(lambda: old_tool_frame(deep)) < deep.nbytes / 20


def test_plain_photo_not_old_tool(fixtures_dir):
    with Image.open(fixtures_dir / "formats/small.jpg") as im:
        plain = np.asarray(im.convert("RGB"))
    assert not old_tool_frame(plain)
    white_only = np.full((plain.shape[0] + 40, plain.shape[1] + 40, 3), 255, np.uint8)
    white_only[20:-20, 20:-20] = plain
    assert not old_tool_frame(white_only)
