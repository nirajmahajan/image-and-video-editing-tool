import shutil

import psutil
import pytest

from app.core.exiftool import ExifTool, ExifToolError


def test_read_returns_grouped_tags(fixtures_dir, et):
    tags = et.read(fixtures_dir / "metadata/date_dto.jpg")
    assert tags["ExifIFD:DateTimeOriginal"] == "2019:03:14 09:26:53"
    assert tags["File:FileType"] == "JPEG"


def test_read_many_keeps_order_and_marks_unknown(fixtures_dir, et):
    names = ["formats/small.png", "formats/not_an_image.jpg", "formats/small.jpg"]
    found = et.read_many([fixtures_dir / n for n in names], "File:FileType")
    assert [f["File:FileType"] for f in found] == ["PNG", "TXT", "JPEG"]


def test_warning_raises(fixtures_dir, et, tmp_path):
    target = shutil.copy(fixtures_dir / "formats/small.jpg", tmp_path / "a.jpg")
    with pytest.raises(ExifToolError, match="XMP-Container:Directory"):
        et.run("-XMP-Container:Directory=x", str(target))


def test_missing_file_raises(et, tmp_path):
    with pytest.raises(ExifToolError, match="File not found"):
        et.read(tmp_path / "missing.jpg")


def test_minor_warning_collected(fixtures_dir, raw, et, tmp_path):
    target = shutil.copy(fixtures_dir / "formats/small.jpg", tmp_path / "a.jpg")
    et.run("-overwrite_original", "-tagsFromFile", str(raw("canon.cr3")), "-all:all", "-unsafe", "-MakerNotes",
           str(target))
    et.run("-overwrite_original", "-IFD0:Artist=me", str(target))
    assert any("MakerNotes" in w for w in et.last_minor_warnings)
    assert et.read(target, "IFD0:Artist")["IFD0:Artist"] == "me"


def test_unicode_path_with_spaces(fixtures_dir, et, tmp_path):
    folder = tmp_path / "Pune – दिवाळी"
    folder.mkdir()
    target = shutil.copy(fixtures_dir / "metadata/date_dto.jpg", folder / "IMG 1.jpg")
    et.run("-overwrite_original", "-XMP-photoshop:City=पुणे", str(target))
    tags = et.read(target, "XMP-photoshop:City", "ExifIFD:DateTimeOriginal")
    assert tags["XMP-photoshop:City"] == "पुणे"
    assert tags["ExifIFD:DateTimeOriginal"] == "2019:03:14 09:26:53"


def test_values_with_newlines_and_edge_whitespace(fixtures_dir, et, tmp_path):
    target = shutil.copy(fixtures_dir / "formats/small.jpg", tmp_path / "a.jpg")
    caption = "  line one\nline two \\ #hash\t "
    et.run("-overwrite_original", f"-XMP-dc:Description={caption}", str(target))
    assert et.read(target, "XMP-dc:Description")["XMP-dc:Description"] == caption


def test_session_reused(fixtures_dir):
    me = psutil.Process()
    before = {c.pid for c in me.children()}
    with ExifTool() as session:
        for _ in range(50):
            session.read(fixtures_dir / "formats/small.jpg", "File:FileType")
        started = {c.pid for c in me.children()} - before
        assert started == {session.pid}
    assert session.pid is None


def test_minor_warning_any_case(fixtures_dir, raw, et, tmp_path):
    target = shutil.copy(fixtures_dir / "formats/small.jpg", tmp_path / "a.jpg")
    et.run("-overwrite_original", "-tagsFromFile", str(raw("iphone.dng")), "-all:all", str(target))
    assert any("[Minor]" in w for w in et.last_minor_warnings)


def test_nothing_to_copy_is_not_an_error(fixtures_dir, et, tmp_path):
    target = shutil.copy(fixtures_dir / "formats/small.jpg", tmp_path / "a.jpg")
    et.run("-overwrite_original", "-tagsFromFile", str(fixtures_dir / "formats/small.png"), "-all:all", str(target))
