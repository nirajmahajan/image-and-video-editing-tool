from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.core.dates import CaptureDate, capture_date, format_date, shift
from app.core.probe import Probe, probe

IST = timezone(timedelta(hours=5, minutes=30))


def from_tags(**tags):
    return capture_date(Probe.from_tags(Path("x.jpg"), {k.replace("__", ":"): v for k, v in tags.items()}))


@pytest.mark.parametrize(
    ("name", "value", "source"),
    [
        ("date_dto", datetime(2019, 3, 14, 9, 26, 53, tzinfo=IST), "EXIF DateTimeOriginal"),
        ("date_xmp_dto", datetime(2018, 2, 11, 10, 0, 0), "XMP exif:DateTimeOriginal"),
        ("date_xmp_photoshop", datetime(2017, 1, 21, 11, 11, 11), "XMP photoshop:DateCreated"),
        ("date_iptc", datetime(2016, 12, 31, 23, 59, 58, tzinfo=IST), "IPTC DateCreated"),
        ("date_createdate", datetime(2015, 5, 5, 5, 5, 5), "EXIF CreateDate"),
        ("date_all_differ", datetime(2014, 4, 4, 4, 4, 4), "EXIF DateTimeOriginal"),
        ("date_malformed", datetime(2010, 10, 10, 10, 10, 10), "EXIF CreateDate"),
    ],
)
def test_each_field_gives_its_source(fixtures_dir, et, name, value, source):
    d = capture_date(probe(et, fixtures_dir / f"metadata/{name}.jpg"))
    assert (d.value, d.source) == (value, source)


def test_modify_date_alone_is_no_date(fixtures_dir, et):
    assert capture_date(probe(et, fixtures_dir / "metadata/date_modify_only.jpg")) is None
    assert capture_date(probe(et, fixtures_dir / "formats/small.jpg")) is None


def test_subseconds_and_offset_carried(fixtures_dir, et):
    d = capture_date(probe(et, fixtures_dir / "metadata/date_dto.jpg"))
    assert d.subsec == "123"
    assert d.value.utcoffset() == timedelta(hours=5, minutes=30)


def test_raw_dates_read(raw, et):
    for name in ("nikon.nef", "canon.cr3", "pixel.dng"):
        d = capture_date(probe(et, raw(name)))
        assert d is not None and d.source == "EXIF DateTimeOriginal", name


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        ({"XMP-exif__DateTimeOriginal": "2018:02:11 10:00:00.25+01:00"},
         (datetime(2018, 2, 11, 10, 0, 0, tzinfo=timezone(timedelta(hours=1))), "25")),
        ({"XMP-photoshop__DateCreated": "2017:01:21"}, (datetime(2017, 1, 21), None)),
        ({"IPTC__DateCreated": "2016:12:31"}, (datetime(2016, 12, 31), None)),
        ({"ExifIFD__DateTimeOriginal": "    :  :     :  :  ", "ExifIFD__CreateDate": "2012:01:01 00:00:00"},
         (datetime(2012, 1, 1), None)),
        ({"XMP-exif__DateTimeOriginal": "2018"}, None),
        ({"ExifIFD__DateTimeOriginal": "2019:02:30 10:00:00"}, None),
    ],
)
def test_parsing_variants(tags, expected):
    d = from_tags(**tags)
    assert (None if d is None else (d.value, d.subsec)) == expected


def test_shift_and_format():
    d = CaptureDate(datetime(2024, 8, 8, 23, 30), None, "EXIF DateTimeOriginal")
    later = shift(d, timedelta(hours=1))
    assert later.value == datetime(2024, 8, 9, 0, 30) and later.source == d.source
    assert [format_date(d, f) for f in ("8 Aug 2024", "08/08/2024", "8 August 2024")] == [
        "8 Aug 2024", "08/08/2024", "8 August 2024"]
    with pytest.raises(ValueError):
        format_date(d, "%d %b")
