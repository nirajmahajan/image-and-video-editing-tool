import io
import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.core.exiftool import ExifTool
from app.core.metadata import TagRules, read_all, tag_rules, unexpected_losses, write_metadata
from app.core.native import jpegli_encode
from app.core.probe import container_items

PHOTOS = [
    "color/p3.heic", "color/p3.jpg", "color/p3_nclx.heic", "color/r03.jpg",
    "formats/alpha.png", "formats/cmyk.jpg", "formats/gray.jpg", "formats/multipage.tif", "formats/no_extension",
    "formats/small.avif", "formats/small.bmp", "formats/small.heic", "formats/small.jpg", "formats/small.png",
    "formats/small.tif", "formats/small.webp", "formats/small_16bit.png", "formats/small_16bit.tif",
    "metadata/date_all_differ.jpg", "metadata/date_createdate.jpg", "metadata/date_dto.jpg", "metadata/date_iptc.jpg",
    "metadata/date_malformed.jpg", "metadata/date_modify_only.jpg", "metadata/date_xmp_dto.jpg",
    "metadata/date_xmp_photoshop.jpg", "metadata/gps_city.jpg", "metadata/gps_ocean.jpg",
    "metadata/keywords_caption.jpg", "metadata/motion_photo.jpg", "old_tool/classic.jpg",
    "orientation/landscape_o6.jpg", "orientation/portrait_o8.heic", "pair/IMG_1.dng", "pair/IMG_1.jpg",
    "photo/photo_24mp.jpg",
]
RAWS = ["canon.cr3", "fujifilm.raf", "iphone.dng", "nikon.nef", "panasonic.rw2", "pixel.dng", "sony.arw",
        "ultrahdr_motion.jpg", "apple_gainmap.jpg"]
SIZE = (96, 64)


def thumbnail(w: int = 160, h: int = 107, seed: int = 0) -> bytes:
    noise = np.random.default_rng(seed).integers(0, 256, (h, w, 3), dtype=np.uint8)
    out = io.BytesIO()
    Image.fromarray(noise).save(out, "JPEG", quality=90)
    return out.getvalue()


def fresh_jpeg(tmp_path: Path, name: str = "out.jpg") -> Path:
    dst = tmp_path / name
    dst.write_bytes(jpegli_encode(np.full((SIZE[1], SIZE[0], 3), 128, np.uint8), 1.0, None))
    return dst


def tags(et: ExifTool, path: Path, *names: str) -> dict:
    found = et.read(path, *names)
    found.pop("SourceFile", None)
    return found


def write(et: ExifTool, src: Path, tmp_path: Path, **kw):
    dst = fresh_jpeg(tmp_path)
    args = {"size": SIZE, "thumbnail": thumbnail(), "sidecar": None, "processed_twin": None, "extra": {},
            "remove_gps": False, **kw}
    return dst, write_metadata(et, src, dst, **args)


def exif_segments(data: bytes) -> list[int]:
    i, sizes = 2, []
    while data[i] == 0xFF and data[i + 1] not in (0xDA, 0xD9):
        n = int.from_bytes(data[i + 2:i + 4], "big")
        if data[i + 1] == 0xE1 and data[i + 4:i + 10] == b"Exif\0\0":
            sizes.append(n)
        i += 2 + n
    return sizes


@pytest.mark.parametrize("name", PHOTOS)
def test_roundtrip_no_unexpected_loss(name, fixtures_dir, et, tmp_path):
    _, written = write(et, fixtures_dir / name, tmp_path)
    assert written.losses == []


@pytest.mark.parametrize("name", RAWS)
def test_roundtrip_no_unexpected_loss_raw(name, raw, et, tmp_path):
    _, written = write(et, raw(name), tmp_path)
    assert written.losses == []
    assert all(w.lower().startswith("warning: [minor]") for w in written.warnings)


def test_orientation_and_size_follow_the_pixels(fixtures_dir, et, tmp_path):
    dst, _ = write(et, fixtures_dir / "orientation/landscape_o6.jpg", tmp_path)
    found = tags(et, dst, "IFD0:Orientation", "ExifIFD:ExifImageWidth", "ExifIFD:ExifImageHeight")
    assert (found["IFD0:Orientation"], found["ExifIFD:ExifImageWidth"], found["ExifIFD:ExifImageHeight"]) == (1, *SIZE)


def test_iptc_utf8_survives(fixtures_dir, et, tmp_path):
    src = fixtures_dir / "metadata/keywords_caption.jpg"
    dst, _ = write(et, src, tmp_path)
    before, after = tags(et, src, "IPTC:all"), tags(et, dst, "IPTC:all")
    assert any(not str(v).isascii() for v in before.values())
    assert {k: v for k, v in before.items() if k != "IPTC:CodedCharacterSet"}.items() <= after.items()


def test_makernotes_survive_cr3(raw, et, tmp_path):
    src = raw("canon.cr3")
    dst, _ = write(et, src, tmp_path)
    before = {k: v for k, v in read_all(et, src).items() if k.startswith("MakerNotes:Canon:")}
    after = read_all(et, dst)
    assert len(before) > 100
    assert sum(after.get(k) == v for k, v in before.items()) > 0.9 * len(before)


def test_gps_precision_exact(fixtures_dir, et, tmp_path):
    src = fixtures_dir / "metadata/gps_city.jpg"
    dst, _ = write(et, src, tmp_path)
    names = ("GPS:GPSLatitude", "GPS:GPSLongitude", "GPS:GPSLatitudeRef", "GPS:GPSLongitudeRef")
    assert tags(et, src, *names) == tags(et, dst, *names) and len(tags(et, src, *names)) == 4


def test_thumbnail_dropped_when_exif_would_overflow(fixtures_dir, et, tmp_path):
    src = shutil.copy(fixtures_dir / "formats/small.jpg", tmp_path / "big_exif.jpg")
    et.run("-overwrite_original", f"-IFD0:ImageDescription={'x' * 60000}", str(src))
    dst, written = write(et, src, tmp_path)
    segments = exif_segments(dst.read_bytes())
    assert not written.thumbnail_kept and len(segments) == 1 and segments[0] <= 65533
    assert written.losses == []

    dst, written = write(et, fixtures_dir / "formats/small.jpg", tmp_path)
    assert written.thumbnail_kept and len(exif_segments(dst.read_bytes())) == 1
    assert et.read(dst, "IFD1:ThumbnailLength")["IFD1:ThumbnailLength"] > 0


def test_sidecar_merged(fixtures_dir, et, tmp_path):
    folder = fixtures_dir / "metadata/sidecar"
    dst, written = write(et, folder / "IMG_0001.jpg", tmp_path, sidecar=folder / "IMG_0001.xmp")
    names = ("XMP-dc:Description", "XMP-exif:DateTimeOriginal", "XMP-photoshop:City")
    from_sidecar = tags(et, folder / "IMG_0001.xmp", *names)
    assert len(from_sidecar) == 3 and tags(et, dst, *names) == from_sidecar
    assert written.losses == []


def test_processed_twin_wins_and_raw_fills_in(fixtures_dir, et, tmp_path):
    first = shutil.copy(fixtures_dir / "formats/small.jpg", tmp_path / "first.jpg")
    twin = shutil.copy(fixtures_dir / "formats/small.jpg", tmp_path / "twin.jpg")
    et.run("-overwrite_original", "-IFD0:Artist=from raw", "-IFD0:Copyright=raw only", str(first))
    et.run("-overwrite_original", "-IFD0:Artist=from processed", str(twin))
    dst, written = write(et, first, tmp_path, processed_twin=twin)
    assert tags(et, dst, "IFD0:Artist", "IFD0:Copyright") == {"IFD0:Artist": "from processed",
                                                                 "IFD0:Copyright": "raw only"}
    assert written.losses == []


def test_xmp_namespaces_exiftool_cannot_write_are_kept(raw, et, tmp_path):
    dst, _ = write(et, raw("iphone.dng"), tmp_path)
    assert "XMP:XMP-semanticSegmentationMatte:SemanticSegmentationMatteVersion" in read_all(et, dst)


def test_motion_photo_plays(fixtures_dir, et, tmp_path):
    src = fixtures_dir / "metadata/motion_photo.jpg"
    video = (fixtures_dir / "metadata/motion_photo.mp4").read_bytes()
    dst, _ = write(et, src, tmp_path)
    data = dst.read_bytes()
    assert data.endswith(video) and data[:-len(video)].endswith(b"\xff\xd9")
    items = container_items(et.read(dst, "XMP-GContainer:all"))
    assert [(i["Semantic"], int(i.get("Length") or 0)) for i in items] == [("Primary", 0), ("MotionPhoto", len(video))]


def test_gain_map_dropped_motion_kept(raw, et, tmp_path):
    src = raw("ultrahdr_motion.jpg")
    source_items = container_items(et.read(src, "XMP-GContainer:all"))
    video_length = int(source_items[-1]["Length"])
    video = src.read_bytes()[-video_length:]
    assert [i["Semantic"] for i in source_items] == ["Primary", "GainMap", "MotionPhoto"] and video[4:8] == b"ftyp"
    dst, written = write(et, src, tmp_path)
    data = dst.read_bytes()
    assert data.endswith(video) and data[:-video_length].endswith(b"\xff\xd9")
    found = read_all(et, dst)
    assert [i["Semantic"] for i in container_items(et.read(dst, "XMP-GContainer:all"))] == ["Primary", "MotionPhoto"]
    assert not any(":XMP-hdrgm:" in k or k.startswith("MPF:") for k in found)
    assert "XMP:XMP-GCamera:HDRPlusMakerNote" in found and written.losses == []


def test_written_date_and_place(fixtures_dir, et, tmp_path):
    extra = {"ExifIFD:DateTimeOriginal": "2019:11:02 07:30:00", "IPTC:City": "पुणे", "XMP-photoshop:City": "पुणे"}
    dst, written = write(et, fixtures_dir / "metadata/gps_city.jpg", tmp_path, extra=extra)
    assert tags(et, dst, *extra) == extra
    assert written.losses == []


def test_remove_gps(fixtures_dir, et, tmp_path):
    dst, written = write(et, fixtures_dir / "metadata/gps_city.jpg", tmp_path, remove_gps=True)
    assert not any("GPS" in k for k in read_all(et, dst))
    assert written.losses == []


def test_remove_gps_from_the_motion_video(fixtures_dir, et, tmp_path):
    src = fixtures_dir / "metadata/motion_photo.jpg"
    video = tmp_path / "video.mp4"
    video.write_bytes((fixtures_dir / "metadata/motion_photo.mp4").read_bytes())
    et.run("-overwrite_original", "-Keys:GPSCoordinates=18.52, 73.85, 560", str(video))
    primary = src.read_bytes()[:-(fixtures_dir / "metadata/motion_photo.mp4").stat().st_size]
    located = tmp_path / "located.jpg"
    located.write_bytes(primary)
    et.run("-overwrite_original", "-XMP-GContainer:all=",
           f"-XMP-GContainer:ContainerDirectory=[{{Item={{Mime=image/jpeg,Semantic=Primary,Length=0,Padding=0}}}},"
           f"{{Item={{Mime=video/mp4,Semantic=MotionPhoto,Length={video.stat().st_size},Padding=0}}}}]", str(located))
    with located.open("ab") as f:
        f.write(video.read_bytes())

    dst, written = write(et, located, tmp_path, remove_gps=True)
    items = container_items(et.read(dst, "XMP-GContainer:all"))
    out_video = tmp_path / "out.mp4"
    out_video.write_bytes(dst.read_bytes()[-int(items[1]["Length"]):])
    assert out_video.read_bytes()[4:8] == b"ftyp"
    assert not any("GPS" in k for k in read_all(et, out_video))
    assert written.losses == []


def test_unexpected_losses_rules():
    rules = TagRules(exif=frozenset({("IFD0", "Make"), ("ExifIFD", "FNumber")}),
                     maker_notes=frozenset({("Nikon", "ShutterCount")}))
    expected = {
        "EXIF:IFD0:Make": "NIKON", "EXIF:IFD0:ColorMatrix1": "1 0 0", "EXIF:ExifIFD:FNumber": "9",
        "MakerNotes:Nikon:ShutterCount": 5, "MakerNotes:Track2:CMP1Version": 256, "XMP:XMP-dc:Title": "t",
        "IPTC:IPTC:City": "Pune", "QuickTime:QuickTime:HandlerType": "pict", "XMP:XMP-x:XMPToolkit": "a",
    }
    actual = {"EXIF:IFD0:Make": "NIKON", "EXIF:ExifIFD:FNumber": "9.00004", "MakerNotes:Nikon:ShutterCount": 6,
              "IPTC:IPTC:City": "Pune", "XMP:XMP-x:XMPToolkit": "b"}
    assert unexpected_losses(expected, actual, rules) == ["Nikon:ShutterCount changed", "XMP-dc:Title lost"]


def test_tag_rules_come_from_exiftool():
    rules = tag_rules()
    assert {("IFD0", "Make"), ("ExifIFD", "DateTimeOriginal"), ("GPS", "GPSLatitude")} <= rules.exif
    assert ("IFD0", "ColorMatrix1") not in rules.exif and ("IFD0", "StripOffsets") not in rules.exif
    assert ("Nikon", "ShutterCount") in rules.maker_notes
