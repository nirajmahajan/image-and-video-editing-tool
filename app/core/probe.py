"""What a file is and what it holds, read by ExifTool before any decoding."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.exiftool import ExifTool

DATE_TAGS = (
    "ExifIFD:DateTimeOriginal", "IFD0:DateTimeOriginal", "ExifIFD:SubSecTimeOriginal",
    "ExifIFD:OffsetTimeOriginal", "XMP-exif:DateTimeOriginal", "XMP-photoshop:DateCreated",
    "IPTC:DateCreated", "IPTC:TimeCreated", "ExifIFD:CreateDate", "ExifIFD:SubSecTimeDigitized",
    "ExifIFD:OffsetTimeDigitized",
)
PLACE_TAGS = (
    "IPTC:all", "XMP-photoshop:City", "XMP-photoshop:State", "XMP-photoshop:Country",
    "XMP-iptcCore:Location", "XMP-iptcCore:CountryCode",
)
DEVICE_TAGS = (
    "IFD0:Make", "IFD0:Model", "ExifIFD:LensMake", "ExifIFD:LensModel", "ExifIFD:ExposureTime",
    "ExifIFD:FNumber", "ExifIFD:ISO", "ExifIFD:FocalLength", "ExifIFD:SerialNumber",
)
PROBE_TAGS = (
    "File:FileType", "File:MIMEType", "Composite:ImageSize", "IFD0:Orientation",
    "Composite:GPSLatitude", "Composite:GPSLongitude", "InteropIFD:InteropIndex",
    "ICC_Profile:ProfileDescription", "ICC-header:ProfileClass", "GIF:FrameCount",
    "PNG:AnimationFrames", "RIFF:Duration", "XMP-GContainer:all", "XMP-GCamera:all",
    "XMP-hdrgm:Version", "MPImageType", "XMP-ivet:all", "ExifTool:Error", "ExifTool:Warning",
    *DATE_TAGS, *PLACE_TAGS, *DEVICE_TAGS,
)
_BATCH = 200


@dataclass(frozen=True)
class Probe:
    path: Path
    file_type: str | None
    mime: str | None
    width: int | None
    height: int | None
    orientation: int | None
    animated: bool
    gps: tuple[float, float] | None
    has_icc: bool
    interop_index: str | None
    motion_video: bool
    gain_map: bool
    has_iptc: bool
    tags: Mapping[str, Any]

    @property
    def pixels(self) -> int:
        return (self.width or 0) * (self.height or 0)

    @classmethod
    def from_tags(cls, path: Path, t: Mapping[str, Any]) -> Probe:
        width, height = _size(t.get("Composite:ImageSize"))
        lat, lon = _number(t.get("Composite:GPSLatitude")), _number(t.get("Composite:GPSLongitude"))
        semantics = [item.get("Semantic") for item in container_items(t)]
        aux_mpf = [v for k, v in t.items() if k.startswith("MPImage") and k.endswith(":MPImageType")
                   and not k.startswith("MPImage1:")]
        orientation = t.get("IFD0:Orientation")
        return cls(
            path=path,
            file_type=t.get("File:FileType"),
            mime=t.get("File:MIMEType"),
            width=width,
            height=height,
            orientation=int(orientation) if isinstance(orientation, int | float) else None,
            animated=(_number(t.get("GIF:FrameCount")) or 1) > 1
            or (_number(t.get("PNG:AnimationFrames")) or 1) > 1
            or "RIFF:Duration" in t,
            gps=(lat, lon) if lat is not None and lon is not None and abs(lat) <= 90 and abs(lon) <= 180 else None,
            has_icc="ICC_Profile:ProfileDescription" in t or "ICC-header:ProfileClass" in t,
            interop_index=t.get("InteropIFD:InteropIndex"),
            motion_video="MotionPhoto" in semantics or t.get("XMP-GCamera:MicroVideo") == 1,
            gain_map="GainMap" in semantics or "XMP-hdrgm:Version" in t or 0 in aux_mpf,
            has_iptc=any(k.startswith("IPTC:") for k in t),
            tags=t,
        )


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _size(value: Any) -> tuple[int | None, int | None]:
    parts = str(value).replace("x", " ").split()
    return (int(parts[0]), int(parts[1])) if len(parts) == 2 and all(p.isdecimal() for p in parts) else (None, None)


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) else None


def container_items(tags: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Items of the XMP Container directory (motion photos, gain maps), primary first."""
    return [d["Item"] for d in _as_list(tags.get("XMP-GContainer:ContainerDirectory"))
            if isinstance(d, dict) and isinstance(d.get("Item"), dict)]


def probe_many(et: ExifTool, paths: list[Path], extra_tags: tuple[str, ...] = ()) -> list[Probe]:
    probes: list[Probe] = []
    for start in range(0, len(paths), _BATCH):
        chunk = paths[start : start + _BATCH]
        for path, tags in zip(chunk, et.read_many(chunk, *PROBE_TAGS, *extra_tags), strict=True):
            probes.append(Probe.from_tags(path, tags))
    return probes


def probe(et: ExifTool, path: Path) -> Probe:
    return probe_many(et, [path])[0]
