"""One bad file never stops a batch, and a photo is never lost to its name, its neighbours or its metadata."""

import os
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageCms

import app.jobs.plan as plan_module
from app.core.dates import CaptureDate, capture_date
from app.core.decode import UNKNOWN, reader
from app.core.exiftool import ExifTool, ExifToolError
from app.core.icc import ADOBE_RGB_ICC, DISPLAY_P3_ICC, SRGB_ICC
from app.core.places import empty_overrides
from app.core.probe import Probe
from app.core.settings import FrameStyle, Mode, Settings
from app.core.thumbs import thumbnail
from app.jobs.pipeline import process_photo
from app.jobs.plan import CopyJob, PlanError, plan_scan, scan_inputs
from tests.test_pipeline import run, sha
from tests.test_plan import PLENTY, plan, tree

UNIX_ONLY = pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="needs Unix file permissions")


def jpeg_with_exif(src: Path, exif: bytes) -> bytes:
    """`src` without its metadata, holding `exif` as its EXIF block."""
    with Image.open(src) as im:
        im.resize((240, 160)).save(src.with_suffix(".tmp"), "JPEG")
    data = src.with_suffix(".tmp").read_bytes()
    src.with_suffix(".tmp").unlink()
    body = b"Exif\0\0" + exif
    return data[:2] + b"\xff\xe1" + (len(body) + 2).to_bytes(2, "big") + body + data[2:]


# ------------------------------------------------------------------ reading a folder
def test_a_decoder_error_of_any_kind_stays_with_its_file(monkeypatch, fixtures_dir):
    def broken(*_args, **_kwargs):
        raise RuntimeError("Failed to decode image: Missing or empty image item")

    monkeypatch.setattr("app.core.decode.Image.open", broken)
    assert reader(fixtures_dir / "formats/small.heic") is None


def test_a_damaged_photo_is_reported_as_failed_not_left_out(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"good.jpg": "formats/small.jpg", "notes.jpg": "formats/not_an_image.jpg"})
    (root / "empty.jpg").touch()
    (root / "zeros.jpg").write_bytes(bytes(5000))
    (root / "cut.heic").write_bytes((fixtures_dir / "formats/small.heic").read_bytes()[:300])
    batch = plan(et, tmp_path, [root])
    assert sorted(j.src.name for j in batch.photos) == ["cut.heic", "empty.jpg", "good.jpg", "zeros.jpg"]
    assert [p.name for p, _ in batch.skipped] == ["notes.jpg"]
    results = {r.src.name: r for r in (process_photo(j, Settings(), et) for j in batch.photos)}
    assert results.pop("good.jpg").status == "done"
    assert {r.status for r in results.values()} == {"failed"}
    assert all(UNKNOWN in r.warnings for r in results.values()), results


def test_a_file_exiftool_cannot_list_is_probed_as_unknown(et, tmp_path, fixtures_dir, monkeypatch):
    root = tree(tmp_path, fixtures_dir, {f"{n}.jpg": "formats/small.jpg" for n in "abcde"})
    real = plan_module.probe_many

    def vanishing(tool, paths):
        if any(p.name == "c.jpg" for p in paths):
            raise ExifToolError("Error: File not found")
        return real(tool, paths)

    monkeypatch.setattr(plan_module, "probe_many", vanishing)
    probes = scan_inputs([root], None, et).probes
    assert {p.name: bool(probes[p].file_type) for p in probes} == {
        "a.jpg": True, "b.jpg": True, "c.jpg": False, "d.jpg": True, "e.jpg": True}


@UNIX_ONLY
def test_folders_that_cannot_be_opened_are_reported(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"ok.jpg": "formats/small.jpg", "locked/a.jpg": "formats/small.jpg",
                                         "listed/b.jpg": "formats/small.jpg"})
    (root / "locked").chmod(0)
    (root / "listed").chmod(0o444)
    try:
        batch = plan(et, tmp_path, [root])
    finally:
        (root / "locked").chmod(0o755)
        (root / "listed").chmod(0o755)
    assert [j.src.name for j in batch.photos] == ["ok.jpg"]
    assert [(p.name, "can't be opened" in why) for p, why in batch.skipped] == [("locked", True)]


@UNIX_ONLY
def test_an_input_folder_that_cannot_be_opened_says_so(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"ok.jpg": "formats/small.jpg"})
    root.chmod(0)
    try:
        with pytest.raises(PlanError, match="can't be opened"):
            scan_inputs([root], None, et)
    finally:
        root.chmod(0o755)


@UNIX_ONLY
def test_a_photo_that_cannot_be_read_fails_by_itself(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"ok.jpg": "formats/small.jpg", "private.jpg": "formats/small.jpg"})
    (root / "private.jpg").chmod(0)
    batch = plan(et, tmp_path, [root])
    results = {j.src.name: process_photo(j, Settings(), et) for j in batch.photos}
    assert {n: r.status for n, r in results.items()} == {"ok.jpg": "done", "private.jpg": "failed"}
    assert "The file could not be read" in results["private.jpg"].warnings


# ------------------------------------------------------------------ planning
@pytest.mark.parametrize("offset", ["+24:00", "+99:99", "-30:00"])
def test_impossible_time_zones_are_ignored(offset):
    p = Probe.from_tags(Path("a.jpg"), {"ExifIFD:DateTimeOriginal": "2024:01:02 03:04:05",
                                        "ExifIFD:OffsetTimeOriginal": offset})
    assert capture_date(p) == CaptureDate(datetime(2024, 1, 2, 3, 4, 5), None, "EXIF DateTimeOriginal")


@pytest.mark.parametrize("lat, lon", [(95.0, 20.0), (-90.5, 0.0), (10.0, 200.0), (10.0, -180.5)])
def test_impossible_coordinates_are_no_coordinates(lat, lon):
    assert Probe.from_tags(Path("a.jpg"), {"Composite:GPSLatitude": lat, "Composite:GPSLongitude": lon}).gps is None


def test_an_unreadable_existing_output_is_left_alone(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg", "b.jpg": "formats/small.jpg"})
    out = root.parent / "in (processed)"
    out.mkdir()
    (out / "a.jpg").touch()  # cut short by a power failure
    (out / "b.jpg").mkdir()
    batch = plan(et, tmp_path, [root])
    assert [j.dst.name for j in batch.photos] == ["a (2).jpg", "b (2).jpg"]


@UNIX_ONLY
def test_an_output_folder_that_cannot_be_written_is_refused_before_the_run(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg"})
    locked = tmp_path / "locked"
    locked.mkdir()
    (tmp_path / "file").write_text("x")
    locked.chmod(0o555)
    try:
        for out in (locked, locked / "new", tmp_path / "file"):
            with pytest.raises(PlanError, match="can be saved in"):
                plan(et, tmp_path, [root], Settings(out_root=out))
    finally:
        locked.chmod(0o755)


# ------------------------------------------------------------------ names
@pytest.mark.parametrize("name", ["family%20function.jpg", "%d%s.jpg", "50%fun.jpg"])
def test_percent_signs_in_names(et, tmp_path, fixtures_dir, name):
    root = tree(tmp_path, fixtures_dir, {f"100%fun/{name}": "metadata/keywords_caption.jpg"})
    (result,) = run(et, tmp_path, [root / "100%fun"])
    assert (result.status, result.warnings) == ("done", ())
    assert et.read(result.dst, "XMP-dc:Subject") | {"SourceFile": ""} == et.read(
        result.src, "XMP-dc:Subject") | {"SourceFile": ""}


def test_a_sidecar_with_a_percent_sign(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a%20f.jpg": "metadata/sidecar/IMG_0001.jpg",
                                         "a%20f.xmp": "metadata/sidecar/IMG_0001.xmp"})
    for settings in (Settings(), Settings(mode=Mode.UNCHANGED, template=(), frame=FrameStyle(kind="none"))):
        (result,) = run(et, tmp_path, [root], settings, empty_overrides())
        assert (result.status, result.warnings) == ("done", ())
        assert et.read(result.dst, "XMP-dc:Description")["XMP-dc:Description"] == "From the sidecar"


def test_the_longest_names_the_disk_takes(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"x" * 251 + ".jpg": "formats/small.jpg"})
    (result,) = run(et, tmp_path, [root])
    assert (result.status, result.warnings) == ("done", ())
    assert [p.name for p in result.dst.parent.iterdir()] == [result.src.name]


def test_a_damaged_photo_does_not_take_a_good_ones_name(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.heic": "formats/small.heic", "a.jpg": "formats/truncated.jpg"})
    damaged, good = run(et, tmp_path, [root / "a.jpg", root / "a.heic"])[::-1]
    assert (good.src.name, good.status, good.dst.name) == ("a.heic", "done", "a.jpg")
    assert (damaged.src.name, damaged.status) == ("a.jpg", "failed")
    assert sha(damaged.dst) == sha(damaged.src)


# ------------------------------------------------------------------ metadata
BAD_EXIF = {
    # an entry of a type that does not exist
    "bad format": b"II*\0\x08\0\0\0\x01\0\x0f\x01\x7b\x5a\x04\0\0\0abc\0\0\0\0\0",
    # a value that points past the end of the file
    "bad pointer": b"II*\0\x08\0\0\0\x01\0\x0f\x01\x02\0\xff\xff\xff\x7f\x10\0\0\0\0\0\0\0",
    "not EXIF at all": b"\xc8\xc6\x00K\xfbw\x1c\xb4" * 8,
    "a directory that is not there": b"II*\0\xff\xff\0\0",
}


@pytest.mark.parametrize("settings", [Settings(), Settings(mode=Mode.UNCHANGED, template=(),
                                                           frame=FrameStyle(kind="none"))], ids=["stamped", "kept"])
@pytest.mark.parametrize("exif", BAD_EXIF.values(), ids=BAD_EXIF)
def test_damaged_metadata_does_not_fail_the_photo(et, tmp_path, fixtures_dir, exif, settings):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg"})
    (root / "a.jpg").write_bytes(jpeg_with_exif(root / "a.jpg", exif))
    (result,) = run(et, tmp_path, [root], settings)
    assert result.status == "done", result.warnings
    with Image.open(result.dst) as im:
        im.load()


def test_bytes_after_the_photo_do_not_fail_it(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.heic": "formats/small.heic", "b.jpg": "formats/small.jpg"})
    for name in ("a.heic", "b.jpg"):
        with (root / name).open("ab") as f:
            f.write(b"\xbe\xf7V\xf9" * 50)
    assert [r.status for r in run(et, tmp_path, [root])] == ["done", "done"]


@pytest.mark.parametrize("profile", [b"junk" * 50, ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).tobytes()],
                         ids=["junk", "for LAB"])
def test_a_wrong_colour_profile_is_ignored(et, tmp_path, fixtures_dir, profile):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg"})
    with Image.open(root / "a.jpg") as im:
        im.save(root / "a.jpg", icc_profile=profile)
    (result,) = run(et, tmp_path, [root])
    assert result.status == "done", result.warnings
    assert thumbnail(root / "a.jpg") is not None
    with Image.open(result.dst) as im:
        assert "icc_profile" not in im.info


@pytest.mark.parametrize("profile", [SRGB_ICC, ADOBE_RGB_ICC, DISPLAY_P3_ICC], ids=["sRGB", "Adobe RGB", "P3"])
@pytest.mark.parametrize("frame", ["classic", "band", "none"])
@pytest.mark.parametrize("mode, suffix", [("L", "jpg"), ("LA", "png"), ("I;16", "png"), ("1", "png")])
def test_black_and_white_photos_with_a_colour_profile(et, tmp_path, fixtures_dir, profile, frame, mode, suffix):
    root = tree(tmp_path, fixtures_dir, {"src.jpg": "formats/small.jpg"})
    with Image.open(root / "src.jpg") as im:
        gray = im.convert("L").resize((300, 200))
        deep = Image.fromarray(np.asarray(gray).astype(np.uint16) * 257)
        (deep if mode == "I;16" else gray.convert(mode)).save(root / f"a.{suffix}", icc_profile=profile)
    (root / "src.jpg").unlink()
    (result,) = run(et, tmp_path, [root], Settings(frame=FrameStyle(kind=frame)))
    assert (result.status, result.warnings) == ("done", ())
    assert thumbnail(root / f"a.{suffix}") is not None
    with Image.open(result.dst) as out, Image.open(root / f"a.{suffix}") as src:
        assert out.info["icc_profile"] == profile
        there, back = np.asarray(out.convert("L").resize(src.size)), np.asarray(gray.resize(src.size))
        if mode in ("L", "LA") and frame == "none":
            assert abs(float(there[:120].mean()) - float(back[:120].mean())) < 3


def test_a_place_with_line_breaks_is_drawn_on_one_line(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg"})
    et.run("-overwrite_original", "-XMP-photoshop:City=Old town\n\tPune", str(root / "a.jpg"))
    batch = plan(et, tmp_path, [root])
    assert batch.photos[0].stamp_lines == ("Old town Pune",)
    assert process_photo(batch.photos[0], Settings(), et).status == "done"


def test_a_leftover_from_a_killed_run_does_not_fail_the_photo(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg"})
    out = root.parent / "in (processed)"
    out.mkdir()
    for name in ("a.jpg.part", "a.jpg.part_exiftool_tmp"):
        (out / name).write_bytes(b"half")
    (result,) = run(et, tmp_path, [root])
    assert (result.status, result.warnings) == ("done", ())
    assert [p.name for p in out.iterdir()] == ["a.jpg"]


# ------------------------------------------------------------------ dates on files
def test_file_dates_the_disk_cannot_hold_are_a_note(et, tmp_path, fixtures_dir, monkeypatch):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "metadata/date_dto.jpg", "clip.mov": "pair/IMG_1.MOV"})

    def refused(path, *_times):
        raise OSError(22, "Invalid argument")

    monkeypatch.setattr("app.core.files.set_file_times", refused)
    monkeypatch.setattr("app.jobs.pipeline.set_file_times", refused)
    (result,) = run(et, tmp_path, [root / "a.jpg"])
    assert result.status == "done"
    assert any("file dates" in w for w in result.warnings)
    copy = CopyJob(root / "clip.mov", tmp_path / "out" / "clip.mov", "video")
    copy.copy()
    assert sha(copy.dst) == sha(copy.src)


def test_dates_before_the_year_1000(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg"})
    overrides = empty_overrides()
    overrides["date"].session = "0987-06-05"
    (result,) = run(et, tmp_path, [root], overrides=overrides)
    assert result.status == "done"
    assert et.read(result.dst, "ExifIFD:DateTimeOriginal").get("ExifIFD:DateTimeOriginal") == "0987:06:05 00:00:00"


def test_plan_survives_a_photo_whose_origin_cannot_be_read(et, tmp_path, fixtures_dir, monkeypatch):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg", "b.jpg": "formats/small.jpg"})
    scan = scan_inputs([root], None, et)
    real = plan_module.origin

    def failing(tool, p, wanted):
        if p.path.name == "a.jpg":
            raise ExifToolError("Warning: something odd")
        return real(tool, p, wanted)

    monkeypatch.setattr(plan_module, "origin", failing)
    batch = plan_scan(scan, Settings(), empty_overrides(), et, tmp_path / "app", disk_free=lambda _p: PLENTY)
    assert [j.src.name for j in batch.photos] == ["a.jpg", "b.jpg"]


def test_a_photo_with_a_damaged_xmp_packet_is_processed(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "metadata/gps_city.jpg"})
    et.run("-overwrite_original", "-XMP-dc:Title=Sea", "-XMP-dc:Subject=beach", str(root / "a.jpg"))
    data = (root / "a.jpg").read_bytes()
    (root / "a.jpg").write_bytes(data.replace(b"</rdf:Description>", b"</rdf:Descriptixx>"))
    (result,) = run(et, tmp_path, [root])
    assert result.status == "done", result.warnings
    assert any("XMP format error" in w for w in result.warnings)
    assert not any(str(root) in w for w in result.warnings)
    assert et.read(result.dst, "GPS:GPSLatitude") and et.read(result.dst, "XMP-ivet:all")


def test_gps_never_leaves_in_a_damaged_photo(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "metadata/gps_city.jpg"})
    data = (root / "a.jpg").read_bytes()
    (root / "a.jpg").write_bytes(data[:len(data) // 2])
    (result,) = run(et, tmp_path, [root], Settings(remove_gps=True))
    assert (result.status, result.dst) == ("failed", None)
    assert not list((tmp_path / "in (processed)").rglob("*.jpg"))


def test_exiftool_dying_in_the_middle_of_a_photo(tmp_path, fixtures_dir, monkeypatch):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "metadata/gps_city.jpg"})
    with ExifTool() as own:
        (job,) = plan(own, tmp_path, [root]).photos
        edits = 0
        edit = own.edit

        def dies_once(*args):
            nonlocal edits
            edits += 1
            if edits == 1:
                own._proc.kill()
            return edit(*args)

        monkeypatch.setattr(own, "edit", dies_once)
        result = process_photo(job, Settings(), own)
    assert (result.status, result.warnings) == ("done", ())
