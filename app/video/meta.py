"""Gives a saved video its first clip's metadata, with the dates moved to when the kept part began."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path

from app.core.exiftool import ExifTool, ExifToolError, tag_source

COPIED = ("Keys:all", "ItemList:all", "UserData:all", "XMP:all", "QuickTime:CreateDate", "QuickTime:ModifyDate")
NOT_COPIED = ("ItemList:Encoder", "UserData:Encoder")  # the program that wrote the file, which is now ffmpeg
# The movie header's dates, and the track and media headers' dates that ffmpeg set from the same time.
HEADER_DATES = {"QuickTime:CreateDate": ("TrackCreateDate", "MediaCreateDate"),
                "QuickTime:ModifyDate": ("TrackModifyDate", "MediaModifyDate")}
_DATE = re.compile(r"(\d{4}):(\d\d):(\d\d) (\d\d):(\d\d):(\d\d)(\.\d+)?(Z|[+-]\d\d:?\d\d)?")


def shifted(value: str, seconds: float) -> str | None:
    """The date `seconds` later, written as it was (same precision, same time zone); None when not a date."""
    m = _DATE.fullmatch(value.strip())
    if not m or int(m[1]) == 0:
        return None
    try:
        when = datetime(*(int(m[i]) for i in range(1, 7))) + timedelta(seconds=float(m[7] or 0) + seconds)
    except (ValueError, OverflowError):
        return None
    digits = len(m[7]) - 1 if m[7] else 0
    if not digits:
        when = (when + timedelta(microseconds=500_000)).replace(microsecond=0)
    fraction = f".{when.microsecond:06d}"[:digits + 1] if digits else ""
    return f"{when:%Y:%m:%d %H:%M:%S}{fraction}{m[8] or ''}"


def copy_metadata(src: Path, dst: Path, trim_start: float) -> list[str]:
    """Copies `src`'s metadata onto `dst` and checks it arrived; problems come back as warnings, never errors."""
    try:
        with ExifTool() as et:
            return _copy(et, src, dst, trim_start)
    except (ExifToolError, OSError) as e:
        return [f"The date, place and camera details of {src.name} couldn't be copied: {e}"]


def _copy(et: ExifTool, src: Path, dst: Path, trim_start: float) -> list[str]:
    before = {k: v for k, v in et.read(src, *COPIED).items()
              if ":" in k and not k.startswith("ExifTool:") and k not in NOT_COPIED}
    with tag_source(src) as named:
        et.edit("-overwrite_original", "-tagsFromFile", str(named), *(f"-{t}" for t in COPIED),
                *(f"--{t}" for t in NOT_COPIED), str(dst))
    if trim_start > 0:
        dates = []
        for key, value in before.items():
            if (new := shifted(str(value), trim_start)) is not None:
                dates += [f"-{t}={new}" for t in (key, *HEADER_DATES.get(key, ()))]
        if dates:
            et.edit("-overwrite_original", *dates, str(dst))
    after = et.read(dst, *COPIED)
    return [f"{key} of {src.name} couldn't be kept in the saved video." for key in before if key not in after]
