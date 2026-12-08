import dataclasses
import hashlib
import io
import shutil
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import app.jobs.pipeline as pipeline_module
from app.core.dates import capture_date
from app.core.files import file_times
from app.core.fingerprint import Origin, image_hash, read_fingerprint
from app.core.places import content_hash, empty_overrides
from app.core.probe import probe
from app.core.settings import FrameStyle, Mode, Settings
from app.jobs.pipeline import (
    BELOW_PASS_MARK,
    GAIN_MAP_DROPPED,
    KEPT,
    RAW_PREVIEW_USED,
    SOURCE_GONE,
    STAMPED_BEFORE,
    process_photo,
)
from app.jobs.plan import plan_batch
from tests.test_plan import PLENTY, tree

UNTOUCHED = Settings(mode=Mode.UNCHANGED, template=(), frame=FrameStyle(kind="none"))
OWNER = "© RVM"


def owner_overrides():
    o = empty_overrides()
    o["owner"].session = OWNER
    return o


def run(et, tmp_path, inputs, settings=Settings(), overrides=None):
    batch = plan_batch(inputs, settings, overrides or owner_overrides(), et, tmp_path / "app", lambda _p: PLENTY)
    return [process_photo(job, settings, et) for job in batch.photos]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def size(path: Path) -> tuple[int, int]:
    with Image.open(path) as im:
        return im.size


@pytest.mark.slow
def test_b_to_b(et, tmp_path, raw):
    src = tmp_path / "in"
    src.mkdir()
    shutil.copy2(raw("pixel.dng"), src / "IMG_1.dng")
    settings = Settings(resize=("long", 1600))
    (first,) = run(et, tmp_path, [src], settings)
    assert first.status == "done", first.warnings
    assert first.dst == tmp_path / "in (processed)" / "IMG_1.jpg"

    (second,) = run(et, tmp_path, [first.dst.parent], settings)
    assert second.status == "passed", second.warnings
    assert sha(second.dst) == sha(first.dst)
    assert file_times(second.dst)[1] == file_times(first.dst)[1]


def test_b_to_b_with_written_back_place(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "metadata/gps_city.jpg"})
    settings = Settings(home_country="IN")
    (first,) = run(et, tmp_path, [root], settings)
    assert (first.status, first.place_source) == ("done", "auto")
    (second,) = run(et, tmp_path, [first.dst.parent], settings)
    assert second.status == "passed", second.warnings
    assert sha(second.dst) == sha(first.dst)


def test_already_stamped_not_restamped(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "metadata/date_dto.jpg"})
    (first,) = run(et, tmp_path, [root])
    assert first.status == "done"
    assert read_fingerprint(probe(et, first.dst).tags) is not None

    (again,) = run(et, tmp_path, [first.dst], Settings(frame=FrameStyle(kind="mat")))
    assert again.status == "done"
    assert STAMPED_BEFORE[Origin.OURS_OTHER] in again.warnings
    assert size(again.dst) == size(first.dst)


def test_unchanged_no_pixel_change_copies_bytes(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg"})
    (kept,) = run(et, tmp_path, [root], UNTOUCHED)
    assert (kept.status, kept.mode) == ("done", KEPT)
    assert image_hash(et, kept.dst) == image_hash(et, root / "a.jpg")
    assert read_fingerprint(probe(et, kept.dst).tags) is not None
    (again,) = run(et, tmp_path, [kept.dst], UNTOUCHED)
    assert again.status == "passed"

    shutil.rmtree(kept.dst.parent)
    o = owner_overrides()
    o["date"].photo[content_hash(root / "a.jpg")] = "2024-08-08 10:00:00"
    (dated,) = run(et, tmp_path, [root], UNTOUCHED, o)
    assert dated.dst.read_bytes() != (root / "a.jpg").read_bytes()
    assert image_hash(et, dated.dst) == image_hash(et, root / "a.jpg")
    found = capture_date(probe(et, dated.dst))
    assert found is not None and found.value == datetime(2024, 8, 8, 10, 0, 0)


def test_auto_guard_keeps_small_saving_original(et, tmp_path, fixtures_dir):
    root = (tmp_path / "in").resolve()
    root.mkdir()
    with Image.open(fixtures_dir / "formats" / "small.png") as im:
        im.convert("RGB").save(root / "a.jpg", quality=60)
    (r,) = run(et, tmp_path, [root], Settings(template=(), frame=FrameStyle(kind="none")))
    assert (r.status, r.mode) == ("done", KEPT)
    assert image_hash(et, r.dst) == image_hash(et, root / "a.jpg")


def test_no_date_no_place_still_done(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.png": "formats/small.png"})
    (r,) = run(et, tmp_path, [root], overrides=empty_overrides())
    assert (r.status, r.mode, r.date_source, r.place_source) == ("done", "auto", None, None)
    assert r.dst.suffix == ".jpg" and r.distance is not None
    assert size(r.dst)[0] > 1200  # framed


def test_source_removed_after_planning_fails_alone(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg", "b.jpg": "formats/gray.jpg"})
    settings = Settings()
    batch = plan_batch([root], settings, owner_overrides(), et, tmp_path / "app", lambda _p: PLENTY)
    (root / "b.jpg").unlink()
    a, b = (process_photo(job, settings, et) for job in batch.photos)
    assert a.status == "done"
    assert (b.status, b.dst, b.bytes_in, b.warnings) == ("failed", None, None, (SOURCE_GONE,))
    assert not (batch.out_root / "b.jpg").exists()


def test_original_untouched(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "metadata/gps_city.jpg"})
    before = (sha(root / "a.jpg"), (root / "a.jpg").stat().st_mtime_ns)
    (r,) = run(et, tmp_path, [root])
    assert r.status == "done"
    assert (sha(root / "a.jpg"), (root / "a.jpg").stat().st_mtime_ns) == before


def test_output_dated_by_capture(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "metadata/date_dto.jpg"})
    (r,) = run(et, tmp_path, [root])
    taken = capture_date(probe(et, root / "a.jpg"))
    assert taken is not None
    expected = round(taken.value.timestamp() * 1e9)
    created, modified = file_times(r.dst)
    assert modified == expected and abs(created - expected) < 1000


def no_part_files(folder: Path) -> bool:
    return not any(p.name.endswith(".part") for p in folder.rglob("*"))


def test_failure_leaves_no_part_file(et, tmp_path, fixtures_dir, monkeypatch):
    root = tree(tmp_path, fixtures_dir, {"bad.jpg": "formats/truncated.jpg", "good.jpg": "formats/small.jpg"})
    out = root.parent / "in (processed)"
    results = {r.src.name: r for r in run(et, tmp_path, [root])}
    bad = results["bad.jpg"]
    assert bad.status == "failed" and bad.warnings
    assert bad.dst == out / "bad.jpg" and bad.dst.read_bytes() == (root / "bad.jpg").read_bytes()
    assert no_part_files(out)

    shutil.rmtree(out)

    def broken(*_a, **_k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(pipeline_module, "write_metadata", broken)
    results = {r.src.name: r for r in run(et, tmp_path, [root])}
    good = results["good.jpg"]
    assert (good.status, good.dst) == ("failed", None)
    assert any("disk full" in w for w in good.warnings)
    assert no_part_files(out) and not (out / "good.jpg").exists()


def test_gain_map_dropped_and_reported(et, tmp_path, raw):
    root = (tmp_path / "in").resolve()
    root.mkdir()
    shutil.copy2(raw("apple_gainmap.jpg"), root / "hdr.jpg")
    (framed,) = run(et, tmp_path, [root])
    assert framed.status == "done" and GAIN_MAP_DROPPED in framed.warnings
    assert not probe(et, framed.dst).gain_map

    shutil.rmtree(framed.dst.parent)
    (kept,) = run(et, tmp_path, [root], UNTOUCHED)
    assert image_hash(et, kept.dst) == image_hash(et, root / "hdr.jpg")
    assert probe(et, kept.dst).gain_map
    assert GAIN_MAP_DROPPED not in kept.warnings


def test_motion_photo_keeps_video(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"m.jpg": "metadata/motion_photo.jpg"})
    (r,) = run(et, tmp_path, [root])
    assert r.status == "done", r.warnings
    assert r.dst.read_bytes().endswith((fixtures_dir / "metadata" / "motion_photo.mp4").read_bytes())
    assert probe(et, r.dst).motion_video


def test_unreadable_raw_uses_preview(et, tmp_path, raw):
    root = (tmp_path / "in").resolve()
    root.mkdir()
    data = raw("pixel.dng").read_bytes()
    (root / "cut.dng").write_bytes(data[: int(len(data) * 0.6)])
    (r,) = run(et, tmp_path, [root], Settings(resize=("long", 800)))
    assert r.status == "done", r.warnings
    assert RAW_PREVIEW_USED in r.warnings


def test_unicode_paths_end_to_end(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"Pune – दिवाळी/फोटो 1.jpg": "formats/small.jpg"})
    o = owner_overrides()
    o["place"].session = "पुणे"
    (r,) = run(et, tmp_path, [root / "Pune – दिवाळी"], overrides=o)
    assert r.status == "done", r.warnings
    assert r.dst == root / "Pune – दिवाळी (processed)" / "फोटो 1.jpg"
    tags = et.read(r.dst, "IPTC:City", "XMP-photoshop:City")
    assert (tags.get("IPTC:City"), tags.get("XMP-photoshop:City")) == ("पुणे", "पुणे")


def test_place_written_back_and_gps_removed(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "metadata/gps_city.jpg"})
    o = owner_overrides()
    o["place"].session = "Goa"
    for settings in (Settings(remove_gps=True), dataclasses.replace(UNTOUCHED, remove_gps=True)):
        (r,) = run(et, tmp_path, [root], settings, o)
        assert r.status == "done", r.warnings
        p = probe(et, r.dst)
        assert p.gps is None
        assert (p.tags.get("XMP-photoshop:City"), p.tags.get("XMP-photoshop:State")) == ("Goa", None)
        shutil.rmtree(r.dst.parent)


def test_lossless_png_output(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "metadata/date_dto.jpg"})
    settings = Settings(mode=Mode.UNCHANGED, lossless_png=True)
    (r,) = run(et, tmp_path, [root], settings)
    assert r.status == "done", r.warnings
    assert r.dst.suffix == ".png" and Image.open(r.dst).format == "PNG"
    assert not [w for w in r.warnings if w.startswith("metadata:")]
    assert capture_date(probe(et, r.dst)) == capture_date(probe(et, root / "a.jpg"))


def test_noise_below_pass_mark_reported(et, tmp_path):
    root = (tmp_path / "in").resolve()
    root.mkdir()
    noise = np.random.default_rng(1).integers(0, 256, (256, 256, 3), dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(noise).save(buf, "PNG")
    (root / "noise.png").write_bytes(buf.getvalue())
    (r,) = run(et, tmp_path, [root], Settings(pass_mark=99.9, template=(), frame=FrameStyle(kind="none")))
    assert r.status == "done" and BELOW_PASS_MARK in r.warnings
