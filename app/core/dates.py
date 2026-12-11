"""When a photo was taken, from capture-time metadata only (never modify dates or file times)."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from app.core.probe import Probe

Source = Literal[
    "EXIF DateTimeOriginal", "XMP exif:DateTimeOriginal", "XMP photoshop:DateCreated", "IPTC DateCreated",
    "EXIF CreateDate", "typed",
]
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
_DATE = re.compile(
    r"^\s*(\d{4})[:-](\d{2})[:-](\d{2})"
    r"(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?(?:\.(\d+))?)?"
    r"\s*(Z|[+-]\d{2}:?\d{2})?\s*$"
)
_OFFSET = re.compile(r"^\s*(Z|[+-]\d{2}:?\d{2})\s*$")
_TIME = re.compile(r"^\s*(\d{2}):(\d{2})(?::(\d{2}))?(?:\.(\d+))?\s*(Z|[+-]\d{2}:?\d{2})?\s*$")


@dataclass(frozen=True)
class CaptureDate:
    value: datetime  # aware when the photo recorded an offset
    subsec: str | None
    source: Source


def _zone(text: str | None) -> timezone | None:
    if not text:
        return None
    if text == "Z":
        return timezone.utc
    sign = -1 if text[0] == "-" else 1
    digits = text[1:].replace(":", "")
    offset = timedelta(hours=int(digits[:2]), minutes=int(digits[2:4]))
    return timezone(sign * offset) if offset < timedelta(hours=24) else None


def _build(y: str, mo: str, d: str, h: str | None, mi: str | None, s: str | None,
           zone: timezone | None) -> datetime | None:
    try:
        return datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0), int(s or 0), tzinfo=zone)
    except ValueError:
        return None


def _parse(text: Any, subsec: Any = None, offset: Any = None) -> tuple[datetime, str | None] | None:
    m = _DATE.match(str(text)) if text is not None else None
    if not m:
        return None
    y, mo, d, h, mi, s, frac, zone = m.groups()
    extra_zone = _OFFSET.match(str(offset)) if offset is not None else None
    value = _build(y, mo, d, h, mi, s, _zone(zone or (extra_zone.group(1) if extra_zone else None)))
    if value is None:
        return None
    sub = frac or (str(subsec).strip() if subsec not in (None, "") else None)
    return value, sub


def _iptc(t: Mapping[str, Any]) -> tuple[datetime, str | None] | None:
    date = t.get("IPTC:DateCreated")
    m = _DATE.match(str(date)) if date is not None else None
    if not m:
        return None
    y, mo, d = m.group(1, 2, 3)
    tm = _TIME.match(str(t.get("IPTC:TimeCreated", "")))
    if not tm:
        value = _build(y, mo, d, None, None, None, None)
        return (value, None) if value else None
    h, mi, s, frac, zone = tm.groups()
    value = _build(y, mo, d, h, mi, s, _zone(zone))
    return (value, frac) if value else None


def capture_date(p: Probe) -> CaptureDate | None:
    t = p.tags
    candidates: list[tuple[Source, tuple[datetime, str | None] | None]] = [
        ("EXIF DateTimeOriginal", _parse(t.get("ExifIFD:DateTimeOriginal"), t.get("ExifIFD:SubSecTimeOriginal"),
                                         t.get("ExifIFD:OffsetTimeOriginal"))),
        ("EXIF DateTimeOriginal", _parse(t.get("IFD0:DateTimeOriginal"))),
        ("XMP exif:DateTimeOriginal", _parse(t.get("XMP-exif:DateTimeOriginal"))),
        ("XMP photoshop:DateCreated", _parse(t.get("XMP-photoshop:DateCreated"))),
        ("IPTC DateCreated", _iptc(t)),
        ("EXIF CreateDate", _parse(t.get("ExifIFD:CreateDate"), t.get("ExifIFD:SubSecTimeDigitized"),
                                   t.get("ExifIFD:OffsetTimeDigitized"))),
    ]
    for source, found in candidates:
        if found:
            return CaptureDate(value=found[0], subsec=found[1], source=source)
    return None


def typed_date(text: str) -> CaptureDate:
    """A date the user typed: `2024-08-08`, optionally with a time and an offset."""
    found = _parse(text)
    if not found:
        raise ValueError(f"not a date: {text!r}")
    return CaptureDate(value=found[0], subsec=found[1], source="typed")


def exif_date_tags(d: CaptureDate) -> dict[str, str]:
    """EXIF capture tags holding `d`, so other programs (Google Photos among them) sort the photo by it."""
    v = d.value
    text = f"{v.year:04}:{v:%m:%d %H:%M:%S}"
    tags = {"ExifIFD:DateTimeOriginal": text, "ExifIFD:CreateDate": text,
            "ExifIFD:SubSecTimeOriginal": d.subsec or "", "ExifIFD:SubSecTimeDigitized": d.subsec or ""}
    offset = v.strftime("%z")
    offset = f"{offset[:3]}:{offset[3:5]}" if offset else ""
    tags |= {"ExifIFD:OffsetTimeOriginal": offset, "ExifIFD:OffsetTimeDigitized": offset}
    return tags


def shift(d: CaptureDate, delta: timedelta) -> CaptureDate:
    return dataclasses.replace(d, value=d.value + delta)


def format_date(d: CaptureDate, fmt: str) -> str:
    """Formats named by example: "8 Aug 2024", "08/08/2024" or "8 August 2024"; English month names."""
    v = d.value
    match fmt:
        case "8 Aug 2024":
            return f"{v.day} {MONTHS[v.month - 1][:3]} {v.year}"
        case "08/08/2024":
            return f"{v.day:02}/{v.month:02}/{v.year}"
        case "8 August 2024":
            return f"{v.day} {MONTHS[v.month - 1]} {v.year}"
    raise ValueError(f"unknown date format {fmt!r}")
