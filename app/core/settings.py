"""Batch settings and the hash that identifies what an output was made with."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

Corner = Literal["tl", "tr", "bl", "br"]
RGB = tuple[int, int, int]
Resize = Literal["none"] | tuple[Literal["long", "pct"], int]
DATE_FORMATS = ("8 Aug 2024", "08/08/2024", "8 August 2024")
DEFAULT_OWNER = "© RVM"


class Mode(StrEnum):
    UNCHANGED = "unchanged"
    AUTO = "auto"
    MANUAL = "manual"
    TARGET = "target"


@dataclass(frozen=True)
class StampStyle:
    size_pct: float = 2.2
    corner: Corner = "br"
    colour: Literal["auto"] | RGB = "auto"
    backing: bool = False


@dataclass(frozen=True)
class FrameStyle:
    kind: Literal["none", "classic", "mat", "band"] = "classic"
    colour: RGB = (255, 255, 255)
    thickness_pct: float | None = None  # None: the kind's tuned default


DEFAULT_TEMPLATE = ("{owner}", "{place}", "{date}")
DEFAULT_PASS_MARK = 80.0


@dataclass(frozen=True)
class Settings:
    template: tuple[str, ...] = DEFAULT_TEMPLATE
    date_format: str = DATE_FORMATS[0]
    stamp: StampStyle = field(default_factory=StampStyle)
    frame: FrameStyle = field(default_factory=FrameStyle)
    resize: Resize = "none"
    mode: Mode = Mode.AUTO
    pass_mark: float = DEFAULT_PASS_MARK
    manual_step: int | None = None
    target_mb: float | None = None
    lossless_png: bool = False
    use_raw: bool = False
    always_develop: bool = False
    write_back_place: bool = True
    remove_gps: bool = False
    skip_already_stamped: bool = True
    online_places: bool = False
    home_country: str | None = None
    copy_other_files: bool = True
    out_root: Path | None = None


# Settings that act only through the resolved stamp lines, or not on the output at all.
_NOT_HASHED = {"template", "date_format", "online_places", "home_country", "copy_other_files", "out_root"}
_MODE_ONLY = {
    "pass_mark": Mode.AUTO,
    "manual_step": Mode.MANUAL,
    "target_mb": Mode.TARGET,
    "lossless_png": Mode.UNCHANGED,
}


def settings_hash(s: Settings, stamp_lines: tuple[str, ...]) -> str:
    """SHA-256 over everything that shapes one photo's output bytes."""
    fields: dict[str, Any] = {
        f.name: getattr(s, f.name)
        for f in dataclasses.fields(s)
        if f.name not in _NOT_HASHED and _MODE_ONLY.get(f.name, s.mode) == s.mode
    }
    fields["stamp"] = dataclasses.asdict(s.stamp)
    fields["frame"] = dataclasses.asdict(s.frame)
    fields["stamp_lines"] = list(stamp_lines)
    canonical = json.dumps(fields, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
