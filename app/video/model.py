"""What a video edit is: clips with their trim and crop, title cards between them, and how to save."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class VideoError(Exception):
    """A problem the user can act on; its message is shown as is."""


class DiskFull(VideoError):
    """No video can be saved until the user makes room."""


class Cancelled(Exception):
    """The user stopped the run."""


@dataclass(frozen=True)
class Crop:
    """A region in display pixels, after the clip's rotation; every value is even."""

    x: int
    y: int
    w: int
    h: int


@dataclass(frozen=True)
class Clip:
    src: Path
    start: float = 0.0
    end: float | None = None  # None: to the end
    crop: Crop | None = None


@dataclass(frozen=True)
class TitleCard:
    title: str
    subtitle: str = ""
    seconds: float = 3.0


Item = Clip | TitleCard


class Codec(StrEnum):
    H264 = "h264"
    HEVC = "hevc"


@dataclass(frozen=True)
class VideoSettings:
    codec: Codec = Codec.H264
    crf: int | None = None  # None: Auto finds the smallest file that looks the same
    same_size: bool = True  # joins: every clip fills one frame; off: each keeps its pixels, centred
    fade: float = 0.5  # seconds of fade around title cards


@dataclass(frozen=True)
class RenderResult:
    dst: Path
    crf: int
    vmaf: float | None  # mean sample VMAF when Auto chose the CRF
    bytes_in: int
    bytes_out: int
    seconds: float
    warnings: tuple[str, ...]
