import dataclasses
import shutil
import sys
from datetime import datetime
from pathlib import Path

import pytest

from app.core.dates import capture_date
from app.core.files import file_times, set_file_times
from app.core.fingerprint import Fingerprint
from app.core.places import PlaceSource, content_hash, empty_overrides
from app.core.probe import probe
from app.core.settings import FrameStyle, Mode, Settings, settings_hash
from app.jobs.plan import (
    ALREADY_COPIED,
    ALREADY_PROCESSED,
    ANIMATED,
    RAW_HALF,
    VIDEO,
    PlanError,
    _out_root,
    unwritable,
    plan_batch,
    plan_scan,
    scan_inputs,
)

PLENTY = 10**15


def tree(tmp_path: Path, fixtures_dir: Path, files: dict[str, str]) -> Path:
    """Copies fixtures (value) to paths under `tmp/in` (key)."""
    root = (tmp_path / "in").resolve()
    for rel, fixture in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(fixtures_dir / fixture, root / rel)
    return root


def plan(et, tmp_path, inputs, settings=Settings(), overrides=None, disk_free=lambda _p: PLENTY):
    return plan_batch(inputs, settings, overrides or empty_overrides(), et, tmp_path / "app", disk_free)


def by_name(jobs):
    return {j.src.name: j for j in jobs}


def test_default_out_root(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg", "trip/day 1/b.png": "formats/small.png"})
    batch = plan(et, tmp_path, [root])
    out = root.parent / "in (processed)"
    assert batch.out_root == out
    jobs = by_name(batch.photos)
    assert jobs["a.jpg"].dst == out / "a.jpg"
    assert jobs["b.png"].dst == out / "trip" / "day 1" / "b.jpg"
    assert not batch.copies and not batch.skipped

    files_only = plan(et, tmp_path, [root / "trip" / "day 1" / "b.png"])
    assert files_only.photos[0].dst == root / "trip" / "day 1 (processed)" / "b.jpg"


def test_files_removed_after_scan_keep_their_kind(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg", "b.jpg": "formats/gray.jpg",
                                         "ours.jpg": "formats/small.jpg", "clip.mov": "pair/IMG_1.MOV"})
    fp = Fingerprint("0.1.0", "x", ("frame",), "x")
    et.run("-overwrite_original", *(f"-{k}={v}" for k, v in fp.tag_values().items()), str(root / "ours.jpg"))
    scan = scan_inputs([root], None, et)
    for name in ("b.jpg", "ours.jpg", "clip.mov"):
        (root / name).unlink()
    batch = plan_scan(scan, Settings(), empty_overrides(), et, tmp_path / "app", disk_free=lambda _p: PLENTY)
    assert sorted(by_name(batch.photos)) == ["a.jpg", "b.jpg", "ours.jpg"]
    assert [(c.src.name, c.reason) for c in batch.copies] == [("clip.mov", VIDEO)]


def test_raw_processed_pair_one_output(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {n: f"pair/{n}" for n in ("IMG_1.dng", "IMG_1.jpg", "IMG_1.MOV")})
    out = root.parent / "in (processed)"

    batch = plan(et, tmp_path, [root])
    assert len(batch.photos) == 1
    job = batch.photos[0]
    assert job.src == root / "IMG_1.jpg"
    assert job.metadata_from == (root / "IMG_1.dng", root / "IMG_1.jpg")
    assert job.dst == out / "IMG_1.jpg"
    assert {c.src.name: c.reason for c in batch.copies} == {"IMG_1.dng": RAW_HALF, "IMG_1.MOV": VIDEO}

    raw = plan(et, tmp_path, [root], Settings(use_raw=True))
    assert [j.src for j in raw.photos] == [root / "IMG_1.dng"]
    assert raw.photos[0].metadata_from == job.metadata_from
    assert raw.photos[0].dst == out / "IMG_1.jpg"
    assert {c.src.name for c in raw.copies} == {"IMG_1.MOV"}


def test_pair_needs_same_capture_time(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {n: f"pair/{n}" for n in ("IMG_1.dng", "IMG_1.jpg")})
    assert capture_date(probe(et, root / "IMG_1.dng")) is not None
    et.run("-overwrite_original", "-ExifIFD:DateTimeOriginal=2001:01:01 00:00:00", str(root / "IMG_1.jpg"))
    batch = plan(et, tmp_path, [root])
    assert {j.src.name for j in batch.photos} == {"IMG_1.dng", "IMG_1.jpg"}
    assert len({j.dst for j in batch.photos}) == 2
    assert not batch.copies


def test_animated_and_multipage(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {n: f"formats/{n}" for n in ("animated.gif", "animated.webp", "multipage.tif")})
    batch = plan(et, tmp_path, [root])
    assert {c.src.name: c.reason for c in batch.copies} == {"animated.gif": ANIMATED, "animated.webp": ANIMATED}
    assert [j.src.name for j in batch.photos] == ["multipage.tif"]


def test_copies_keep_file_times(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"clip.mov": "formats/video.mov"})
    created = round(datetime(2014, 3, 1, 9, 30).timestamp() * 1e9)
    modified = round(datetime(2015, 6, 2, 18, 45, 10).timestamp() * 1e9) + 123_456_700
    set_file_times(root / "clip.mov", created, modified)
    batch = plan(et, tmp_path, [root])
    (job,) = batch.copies
    job.copy()
    assert job.dst.read_bytes() == job.src.read_bytes()
    got_created, got_modified = file_times(job.dst)
    assert got_modified == modified
    assert abs(got_created - created) < 1000
    assert not job.dst.with_name(job.dst.name + ".part").exists()


def test_videos_copied_and_documents_left_out(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {n: f"formats/{n}" for n in
                                        ("not_an_image.jpg", "document.pdf", "video.mov", "truncated.jpg")})
    batch = plan(et, tmp_path, [root])
    assert {c.src.name: c.reason for c in batch.copies} == {"video.mov": VIDEO}
    assert {p.name: r for p, r in batch.skipped} == {
        "not_an_image.jpg": "not a photo or video (TXT)", "document.pdf": "not a photo or video (PDF)",
    }
    # Its header reads, so it is planned; the pipeline reports the decode failure and copies it.
    assert [j.src.name for j in batch.photos] == ["truncated.jpg"]

    kept = plan(et, tmp_path, [root], Settings(copy_other_files=False))
    assert not kept.copies
    assert dict((p.name, r) for p, r in kept.skipped)["video.mov"] == VIDEO


def test_out_root_inside_input_ignored(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg", "out/old.jpg": "formats/small.jpg"})
    batch = plan(et, tmp_path, [root], Settings(out_root=root / "out"))
    assert [j.src.name for j in batch.photos] == ["a.jpg"]
    assert batch.photos[0].dst == root / "out" / "a.jpg"

    for containing in (root, root.parent):
        with pytest.raises(PlanError):
            plan(et, tmp_path, [root], Settings(out_root=containing))


def test_collision_identical_skipped_else_numbered(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"clip.mov": "formats/video.mov", "a.jpg": "formats/small.jpg",
                                         "a.png": "formats/small.png"})
    out = root.parent / "in (processed)"
    batch = plan(et, tmp_path, [root])
    assert {j.src.name: j.dst.name for j in batch.photos} == {"a.jpg": "a.jpg", "a.png": "a (2).jpg"}

    out.mkdir()
    shutil.copy2(root / "clip.mov", out / "clip.mov")
    shutil.copy2(fixtures_dir / "formats" / "gray.jpg", out / "a.jpg")
    batch = plan(et, tmp_path, [root])
    assert (root / "clip.mov", ALREADY_COPIED) in batch.skipped
    assert {j.src.name: j.dst.name for j in batch.photos} == {"a.jpg": "a (2).jpg", "a.png": "a (3).jpg"}

    (out / "clip.mov").write_bytes(b"something else")
    assert [c.dst.name for c in plan(et, tmp_path, [root]).copies] == ["clip (2).mov"]


def test_finished_output_skipped_on_rerun(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg"})
    (job,) = plan(et, tmp_path, [root]).photos
    job.dst.parent.mkdir(parents=True)
    shutil.copy2(root / "a.jpg", job.dst)
    fp = Fingerprint("0.1.0", settings_hash(Settings(), job.stamp_lines), ("frame",), "x")
    et.run("-overwrite_original", *(f"-{k}={v}" for k, v in fp.tag_values().items()), str(job.dst))
    batch = plan(et, tmp_path, [root])
    assert not batch.photos
    assert batch.skipped == ((root / "a.jpg", ALREADY_PROCESSED),)
    # Other settings: the earlier output is kept and the new one is numbered.
    other = plan(et, tmp_path, [root], Settings(frame=FrameStyle(kind="mat")))
    assert [j.dst.name for j in other.photos] == ["a (2).jpg"]


def test_disk_estimate_warns(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg", "clip.mov": "formats/video.mov"})
    tight = plan(et, tmp_path, [root], disk_free=lambda _p: 1000)
    assert tight.bytes_needed > 1000 and tight.short_of_space
    assert tight.bytes_needed >= (root / "clip.mov").stat().st_size
    assert not plan(et, tmp_path, [root]).short_of_space


def test_sidecar_merged_not_copied(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {n: f"metadata/sidecar/{n}" for n in ("IMG_0001.jpg", "IMG_0001.xmp")})
    batch = plan(et, tmp_path, [root])
    (job,) = batch.photos
    assert job.sidecar == root / "IMG_0001.xmp"
    assert not batch.copies
    assert job.date is not None and job.date.value == datetime(2011, 11, 11, 11, 11, 11)
    assert job.place is not None and (job.place.text, job.place.source) == ("Nashik", PlaceSource.FILE)


def test_overrides_reach_stamp(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"trip/a.jpg": "formats/small.jpg"})
    o = empty_overrides()
    o["owner"].session = "© RVM"
    o["place"].folder[root / "trip"] = "Goa"
    o["date"].photo[content_hash(root / "trip" / "a.jpg")] = "2024-08-08 10:00:00"
    (job,) = plan(et, tmp_path, [root], overrides=o).photos
    assert job.stamp_lines == ("© RVM", "Goa", "8 Aug 2024")
    assert job.date is not None and job.date.source == "typed"
    assert job.place is not None and job.place.source == PlaceSource.FOLDER


def test_output_suffix_follows_mode(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.heic": "formats/small.heic"})
    untouched = Settings(mode=Mode.UNCHANGED, template=(), frame=FrameStyle(kind="none"))
    assert plan(et, tmp_path, [root], untouched).photos[0].dst.name == "a.heic"
    lossless = dataclasses.replace(untouched, frame=FrameStyle(), lossless_png=True)
    assert plan(et, tmp_path, [root], lossless).photos[0].dst.name == "a.png"
    assert plan(et, tmp_path, [root]).photos[0].dst.name == "a.jpg"


def test_hidden_files_left_out(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg", ".DS_Store": "formats/not_an_image.jpg",
                                         ".thumbs/b.jpg": "formats/small.jpg"})
    batch = plan(et, tmp_path, [root])
    assert [j.src.name for j in batch.photos] == ["a.jpg"]
    assert not batch.copies and not batch.skipped


def test_photos_from_the_desktop_and_downloads_are_saved_in_pictures(et, tmp_path, fixtures_dir, monkeypatch):
    home = tmp_path / "Users" / "dad"
    for name in ("Desktop", "Downloads"):
        tree(home, fixtures_dir, {"a.jpg": "formats/small.jpg"}).rename(home / name)
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr("app.jobs.plan.unwritable", lambda out: "denied" if out.parent == home.parent else None)
    batch = plan_batch([home / "Desktop", home / "Downloads"], Settings(), empty_overrides(), et, tmp_path / "app")
    assert batch.out_root == home / "Pictures" / "Photos (processed)"
    assert [j.dst.relative_to(batch.out_root).as_posix() for j in batch.photos] == ["Desktop/a.jpg", "Downloads/a.jpg"]


def test_photos_from_a_memory_card_are_saved_in_pictures(et, tmp_path, fixtures_dir, monkeypatch):
    card = tmp_path / "Volumes" / "CARD"
    tree(card.parent, fixtures_dir, {"DCIM/a.jpg": "formats/small.jpg"}).rename(card)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr("app.jobs.plan.unwritable", lambda out: "denied" if out.parent == card.parent else None)
    batch = plan_batch([card], Settings(), empty_overrides(), et, tmp_path / "app")
    assert batch.out_root == tmp_path / "home" / "Pictures" / "CARD (processed)"


def test_a_whole_drive_is_saved_in_pictures(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    drive = Path(tmp_path.anchor)
    assert _out_root(None, drive, [drive]) == tmp_path / "Pictures" / "Photos (processed)"


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has drives that are not there")
def test_a_drive_that_is_not_there():
    assert "Nothing can be saved in" in unwritable(Path("Q:/photos/out"))
