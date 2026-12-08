"""Generates the test fixtures: one scene in many containers, plus metadata and edge cases.

Every fixture's upright image has a black TOP band, a green square in the top-right corner and a
red square in the bottom-right corner, so any wrong rotation or mirroring is visible.
"""

from __future__ import annotations

import io
import json
import shutil
import struct
from collections.abc import Callable
from pathlib import Path
from typing import Any

import imagecodecs
import numpy as np
import pillow_heif
import rawpy
from PIL import Image, ImageCms, ImageDraw, ImageFont

from app.core.exiftool import ExifTool
from app.core.icc import ADOBE_RGB_ICC, DISPLAY_P3_ICC
from app.tools import font_dir

pillow_heif.register_heif_opener()

LATIN = font_dir() / "NotoSans-Regular.ttf"
DEVANAGARI = font_dir() / "NotoSansDevanagari-Regular.ttf"
SRGB = ImageCms.createProfile("sRGB")
CORNER_SIDE = 14

# Pixels a camera stores so that applying the orientation shows the upright image.
STORED_FOR = {
    1: None,
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_90,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_270,
}


def corner_side(w: int, h: int) -> int:
    return max(12, min(w, h) // CORNER_SIDE)


def mark_upright(im: Image.Image) -> Image.Image:
    im = im.convert("RGB")
    d = ImageDraw.Draw(im)
    w, h = im.size
    s = corner_side(w, h)
    d.rectangle([w // 2 - 3 * s, 0, w // 2 + 3 * s, int(s * 1.5)], fill=(0, 0, 0))
    d.text((w // 2, int(s * 0.75)), "TOP", fill=(255, 255, 255), font=ImageFont.truetype(LATIN, s), anchor="mm")
    d.rectangle([w - s, 0, w - 1, s - 1], fill=(0, 255, 0))
    d.rectangle([w - s, h - s, w - 1, h - 1], fill=(255, 0, 0))
    return im


def without_profile(im: Image.Image) -> Image.Image:
    out = im.copy()
    out.info.pop("icc_profile", None)
    return out


def stored(upright: Image.Image, orientation: int) -> Image.Image:
    op = STORED_FOR[orientation]
    return upright if op is None else upright.transpose(op)


def synthetic_scene(w: int, h: int) -> Image.Image:
    """Gradient sky, noisy ground, hard edges and small text: where JPEG artefacts show first."""
    rng = np.random.default_rng(7)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    sky = np.stack([90 + 60 * y / h, 140 + 50 * y / h, 230 - 40 * y / h], -1)
    ground = np.stack([70 + 40 * x / w, 110 + 20 * np.sin(x / 37), 50 + 0 * x], -1)
    img = np.where((y > h * 0.55)[..., None], ground + rng.normal(0, 9, ground.shape), sky)
    im = Image.fromarray(img.clip(0, 255).astype(np.uint8))
    d = ImageDraw.Draw(im)
    for i in range(12):
        x0 = w * 0.05 + i * w * 0.02
        d.line([(x0, h * 0.6), (x0, h * 0.95)], fill=(20, 20, 20), width=1 + i % 3)
    d.rectangle([w * 0.55, h * 0.62, w * 0.9, h * 0.92], fill=(250, 250, 245), outline=(0, 0, 0), width=2)
    size = max(10, h // 60)
    for i in range(5):
        d.text((w * 0.57, h * 0.64 + i * h * 0.045), "Fine print 0123456789 abc XYZ",
               fill=(10, 10, 10), font=ImageFont.truetype(LATIN, size))
    d.text((w * 0.57, h * 0.86), "पुणे दिवाळी", fill=(10, 10, 10), font=ImageFont.truetype(DEVANAGARI, size))
    d.ellipse([w * 0.7, h * 0.08, w * 0.82, h * 0.08 + w * 0.12], fill=(255, 220, 60))
    return mark_upright(im)


def old_tool_classic(im: Image.Image) -> Image.Image:
    """The old tool's frame: a white band, a black band of the same width, then the photo."""
    w, h = im.size
    x = min(w, h) // 300 + 2
    out = np.zeros((h + 4 * x, w + 4 * x, 3), np.uint8)
    out[:, :x] = out[:, -x:] = out[:x, :] = out[-x:, :] = 255
    out[2 * x : -2 * x, 2 * x : -2 * x] = np.asarray(im)
    return Image.fromarray(out)


def box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def video_bytes(brand: bytes, size: int) -> bytes:
    """A minimal ISO media file: enough for type detection and byte-exact round trips."""
    payload = np.random.default_rng(size).integers(0, 256, size, dtype=np.uint8).tobytes()
    return box(b"ftyp", brand + bytes(4) + brand) + box(b"mdat", payload)


class Maker:
    def __init__(self, out: Path, et: ExifTool) -> None:
        self.out = out
        self.et = et
        self.manifest: dict[str, dict[str, Any]] = {}

    def path(self, rel: str) -> Path:
        p = self.out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def note(self, rel: str, why: str, tags: dict[str, Any] | None = None) -> None:
        self.manifest[rel] = {"why": why, "tags": tags or {}}

    def tag(self, rel: str, *args: str) -> None:
        self.et.run("-overwrite_original", *args, str(self.out / rel))

    def save(self, rel: str, im: Image.Image, why: str, *, tags: dict[str, Any] | None = None,
             et_args: tuple[str, ...] = (), **save_kw: Any) -> Path:
        p = self.path(rel)
        im.save(p, **save_kw)
        if et_args:
            self.tag(rel, *et_args)
        self.note(rel, why, tags)
        return p


def develop_photo(raw_path: Path) -> np.ndarray:
    """16-bit sRGB render of a 24 MP raw, centre-cropped to 6000x4000."""
    with rawpy.imread(str(raw_path)) as r:
        rgb = r.postprocess(use_camera_wb=True, output_bps=16, output_color=rawpy.ColorSpace.sRGB)
    h, w = rgb.shape[:2]
    y0, x0 = (h - 4000) // 2, (w - 6000) // 2
    return np.ascontiguousarray(rgb[y0 : y0 + 4000, x0 : x0 + 6000])


def make_fixtures(out: Path, raw: Callable[[str], Path], et: ExifTool) -> dict[str, dict[str, Any]]:
    m = Maker(out, et)
    photo16 = develop_photo(raw("sony.arw"))
    photo8 = Image.fromarray((photo16 >> 8).astype(np.uint8))
    small = mark_upright(photo8.resize((1200, 800), Image.Resampling.LANCZOS))
    portrait = mark_upright(photo8.crop((1667, 0, 4333, 4000)).resize((800, 1200), Image.Resampling.LANCZOS))
    small16 = np.asarray(small).astype(np.uint16) * 257

    m.save("photo/photo_24mp.jpg", mark_upright(photo8), "camera-like JPEG, 4:2:2 q95",
           tags={"File:FileType": "JPEG", "File:ImageWidth": 6000}, quality=95, subsampling=1)
    m.save("photo/synthetic_24mp.png", synthetic_scene(6000, 4000), "synthetic edges and text, lossless",
           tags={"File:FileType": "PNG"})
    huge = mark_upright(photo8.crop((333, 0, 5666, 4000)).resize((12000, 9000), Image.Resampling.BILINEAR))
    m.save("photo/huge_108mp.jpg", huge, "108 MP JPEG for memory tests",
           tags={"File:ImageWidth": 12000, "File:ImageHeight": 9000}, quality=90)
    del huge

    for name, kw, ftype in [
        ("small.jpg", {"quality": 92}, "JPEG"), ("small.png", {}, "PNG"), ("small.webp", {"quality": 90}, "WEBP"),
        ("small.heic", {"quality": 90}, "HEIC"), ("small.avif", {"quality": 80}, "AVIF"),
        ("small.bmp", {}, "BMP"), ("small.tif", {}, "TIFF"),
    ]:
        m.save(f"formats/{name}", small, f"base scene as {ftype}", tags={"File:FileType": ftype}, **kw)
    m.path("formats/small_16bit.png").write_bytes(imagecodecs.png_encode(small16))
    m.note("formats/small_16bit.png", "16-bit RGB PNG", {"File:FileType": "PNG", "PNG:BitDepth": 16})
    m.path("formats/small_16bit.tif").write_bytes(imagecodecs.tiff_encode(small16))
    m.note("formats/small_16bit.tif", "16-bit RGB TIFF", {"File:FileType": "TIFF", "IFD0:BitsPerSample": "16 16 16"})
    rgba = small.convert("RGBA")
    hole = Image.new("L", small.size, 255)
    ImageDraw.Draw(hole).ellipse([300, 150, 900, 650], fill=0)
    rgba.putalpha(hole)
    m.save("formats/alpha.png", rgba, "PNG with a transparent hole", tags={"PNG:ColorType": 6})
    m.save("formats/gray.jpg", small.convert("L"), "grayscale JPEG", tags={"File:ColorComponents": 1}, quality=92)
    m.save("formats/cmyk.jpg", small.convert("CMYK"), "CMYK JPEG without a profile",
           tags={"File:ColorComponents": 4}, quality=92)
    frames = [small.rotate(i * 10) for i in range(3)]
    palette = [f.convert("P", palette=Image.Palette.ADAPTIVE) for f in frames]
    m.save("formats/animated.gif", palette[0], "animated GIF", tags={"File:FileType": "GIF"},
           save_all=True, append_images=palette[1:], duration=300, loop=0)
    m.save("formats/animated.webp", frames[0], "animated WebP", tags={"File:FileType": "Extended WEBP"},
           save_all=True, append_images=frames[1:], duration=300, loop=0, quality=80)
    m.save("formats/multipage.tif", small, "two-page TIFF", tags={"File:FileType": "TIFF"},
           save_all=True, append_images=[synthetic_scene(1200, 800)])
    m.save("formats/synthetic.png", synthetic_scene(1200, 800), "synthetic edges and text")
    m.save("formats/no_extension", small, "JPEG without an extension", tags={"File:FileType": "JPEG"},
           format="JPEG", quality=92)
    m.path("formats/not_an_image.jpg").write_text("hello, I am text\n")
    m.note("formats/not_an_image.jpg", "text named .jpg", {"File:FileType": "TXT"})
    buf = io.BytesIO()
    small.save(buf, format="JPEG", quality=92)
    m.path("formats/truncated.jpg").write_bytes(buf.getvalue()[: len(buf.getvalue()) // 2])
    m.note("formats/truncated.jpg", "JPEG cut in half", {"File:FileType": "JPEG"})
    m.path("formats/video.mov").write_bytes(video_bytes(b"qt  ", 4096))
    m.note("formats/video.mov", "QuickTime video", {"File:FileType": "MOV"})
    m.save("formats/document.pdf", small, "PDF holding a photo", tags={"File:FileType": "PDF"})

    for o in range(1, 9):
        m.save(f"orientation/landscape_o{o}.jpg", stored(small, o), f"landscape, upright after orientation {o}",
               tags={"IFD0:Orientation": o}, et_args=(f"-IFD0:Orientation#={o}",), quality=92)
    for o in (1, 3, 6, 8):
        m.save(f"orientation/portrait_o{o}.jpg", stored(portrait, o), f"portrait, upright after orientation {o}",
               tags={"IFD0:Orientation": o}, et_args=(f"-IFD0:Orientation#={o}",), quality=92)
        exif = Image.Exif()
        exif[0x0112] = o
        m.save(f"orientation/portrait_o{o}.heic", stored(portrait, o), f"HEIC portrait, orientation {o}",
               tags={"IFD0:Orientation": o}, quality=90, exif=exif.tobytes())

    p3 = ImageCms.profileToProfile(small, SRGB, ImageCms.ImageCmsProfile(io.BytesIO(DISPLAY_P3_ICC)),
                                   outputMode="RGB")
    d = ImageDraw.Draw(p3)
    for i, c in enumerate([(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 0, 255)]):
        d.rectangle([60 + i * 120, 80, 156 + i * 120, 240], fill=c)
    p3_desc = {"ICC_Profile:ProfileDescription": "Display P3 (built in)"}
    m.save("color/p3.jpg", p3, "Display P3 profile with out-of-sRGB patches", tags=p3_desc,
           quality=95, icc_profile=DISPLAY_P3_ICC)
    m.save("color/p3.heic", p3, "Display P3 HEIC with a profile", tags=p3_desc, quality=92,
           icc_profile=DISPLAY_P3_ICC)
    m.save("color/p3_nclx.heic", without_profile(p3), "Display P3 HEIC described by nclx only",
           tags={"QuickTime:ColorProfiles": "nclx", "QuickTime:ColorPrimaries": 12,
                 "ICC_Profile:ProfileDescription": None}, quality=92,
           color_primaries=12, transfer_characteristic=13, matrix_coefficients=6, full_range_flag=1)
    adobe = ImageCms.profileToProfile(small, SRGB, ImageCms.ImageCmsProfile(io.BytesIO(ADOBE_RGB_ICC)),
                                      outputMode="RGB")
    m.save("color/r03.jpg", without_profile(adobe), "Adobe RGB pixels marked by InteropIndex R03, no profile",
           tags={"InteropIFD:InteropIndex": "R03", "ExifIFD:ColorSpace": 65535,
                 "ICC_Profile:ProfileDescription": None},
           et_args=("-InteropIFD:InteropIndex=R03", "-ExifIFD:ColorSpace#=65535"), quality=95)

    dates: dict[str, tuple[tuple[str, ...], dict[str, Any]]] = {
        "date_dto": (("-ExifIFD:DateTimeOriginal=2019:03:14 09:26:53", "-ExifIFD:SubSecTimeOriginal=123",
                      "-ExifIFD:OffsetTimeOriginal=+05:30"),
                     {"ExifIFD:DateTimeOriginal": "2019:03:14 09:26:53", "ExifIFD:OffsetTimeOriginal": "+05:30"}),
        "date_xmp_dto": (("-XMP-exif:DateTimeOriginal=2018:02:11 10:00:00",),
                         {"XMP-exif:DateTimeOriginal": "2018:02:11 10:00:00"}),
        "date_xmp_photoshop": (("-XMP-photoshop:DateCreated=2017:01:21 11:11:11",),
                               {"XMP-photoshop:DateCreated": "2017:01:21 11:11:11"}),
        "date_iptc": (("-IPTC:DateCreated=2016:12:31", "-IPTC:TimeCreated=23:59:58+05:30"),
                      {"IPTC:DateCreated": "2016:12:31", "IPTC:TimeCreated": "23:59:58+05:30"}),
        "date_createdate": (("-ExifIFD:CreateDate=2015:05:05 05:05:05",),
                            {"ExifIFD:CreateDate": "2015:05:05 05:05:05"}),
        "date_modify_only": (("-IFD0:ModifyDate=2024:06:06 06:06:06",), {"IFD0:ModifyDate": "2024:06:06 06:06:06"}),
        "date_all_differ": (("-ExifIFD:DateTimeOriginal=2014:04:04 04:04:04",
                             "-XMP-exif:DateTimeOriginal=2013:01:01 00:00:00",
                             "-ExifIFD:CreateDate=2012:01:01 00:00:00", "-IFD0:ModifyDate=2024:01:01 00:00:00"),
                            {"ExifIFD:DateTimeOriginal": "2014:04:04 04:04:04"}),
        "date_malformed": (("-ExifIFD:DateTimeOriginal#=0000:00:00 00:00:00",
                            "-ExifIFD:CreateDate=2010:10:10 10:10:10"),
                           {"ExifIFD:DateTimeOriginal": "0000:00:00 00:00:00"}),
        "gps_city": (("-GPS:GPSLatitude=18.5204", "-GPS:GPSLatitudeRef=N", "-GPS:GPSLongitude=73.8567",
                      "-GPS:GPSLongitudeRef=E", "-ExifIFD:DateTimeOriginal=2020:10:10 10:10:10"),
                     {"GPS:GPSLatitudeRef": "N", "GPS:GPSLongitudeRef": "E"}),
        "gps_ocean": (("-GPS:GPSLatitude=0.5", "-GPS:GPSLatitudeRef=S", "-GPS:GPSLongitude=30.0",
                       "-GPS:GPSLongitudeRef=W", "-ExifIFD:DateTimeOriginal=2020:10:10 10:20:10"),
                      {"GPS:GPSLatitudeRef": "S", "GPS:GPSLongitudeRef": "W"}),
        "keywords_caption": (("-charset", "iptc=UTF8", "-IPTC:CodedCharacterSet=UTF8", "-XMP-dc:Subject=family",
                              "-XMP-dc:Subject=trip", "-IPTC:Keywords=family", "-IPTC:Keywords=trip",
                              "-IPTC:Caption-Abstract=Caption with ünïcödé पुणे",
                              "-XMP-dc:Description=Caption with ünïcödé पुणे", "-XMP-photoshop:City=Pune",
                              "-ExifIFD:DateTimeOriginal=2021:01:01 12:00:00"),
                             {"IPTC:Caption-Abstract": "Caption with ünïcödé पुणे", "XMP-photoshop:City": "Pune"}),
    }
    for name, (args, tags) in dates.items():
        why = " ".join(a for a in args if "=" in a)
        m.save(f"metadata/{name}.jpg", small, why, tags=tags, et_args=args, quality=92)

    m.save("metadata/sidecar/IMG_0001.jpg", small, "has an .xmp sidecar", quality=92)
    et.run("-o", str(m.path("metadata/sidecar/IMG_0001.xmp")), "-XMP-dc:Description=From the sidecar",
           "-XMP-exif:DateTimeOriginal=2011:11:11 11:11:11", "-XMP-photoshop:City=Nashik")
    m.note("metadata/sidecar/IMG_0001.xmp", "sidecar with a date and a city", {"XMP-photoshop:City": "Nashik"})

    mp4 = video_bytes(b"isom", 20000)
    m.save("metadata/motion_photo.jpg", small, "JPEG + appended MP4 + Container directory",
           tags={"XMP-GCamera:MotionPhoto": 1},
           et_args=("-XMP-GCamera:MotionPhoto=1", "-XMP-GCamera:MotionPhotoVersion=1",
                    "-XMP-GCamera:MotionPhotoPresentationTimestampUs=0",
                    "-XMP-GContainer:ContainerDirectory=[{Item={Mime=image/jpeg,Semantic=Primary,Length=0,"
                    f"Padding=0}}}},{{Item={{Mime=video/mp4,Semantic=MotionPhoto,Length={len(mp4)},Padding=0}}}}]",
                    "-ExifIFD:DateTimeOriginal=2023:07:04 18:30:00"),
           quality=92)
    with m.path("metadata/motion_photo.jpg").open("ab") as f:
        f.write(mp4)
    m.path("metadata/motion_photo.mp4").write_bytes(mp4)
    m.note("metadata/motion_photo.mp4", "the video appended to motion_photo.jpg", {"File:FileType": "MP4"})

    m.save("old_tool/classic.jpg", old_tool_classic(small), "the old tool's Classic frame", quality=90)

    shutil.copy2(raw("pixel.dng"), m.path("pair/IMG_1.dng"))
    m.note("pair/IMG_1.dng", "raw half of a raw + JPEG pair", {"File:FileType": "DNG"})
    m.save("pair/IMG_1.jpg", small, "processed half of the pair", tags={"File:FileType": "JPEG"}, quality=92)
    m.path("pair/IMG_1.MOV").write_bytes(video_bytes(b"qt  ", 8192))
    m.note("pair/IMG_1.MOV", "video with the pair's base name", {"File:FileType": "MOV"})

    (out / "MANIFEST.json").write_text(json.dumps(m.manifest, indent=1, ensure_ascii=False), encoding="utf-8")
    return m.manifest
