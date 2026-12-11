"""What a video is (size as shown, length, frame rate, sound, HDR), and single frames from it, read with ffmpeg."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.video.ffmpeg import capture, ffmpeg_path, ffprobe_path
from app.video.model import VideoError

HDR_TRANSFERS = frozenset({"smpte2084", "arib-std-b67"})
STANDARD_RATES = tuple(Fraction(r) for r in ("24000/1001", "24", "25", "30000/1001", "30", "48", "50",
                                             "60000/1001", "60", "120", "240"))
PICTURE = re.compile(r"image2|\w+_pipe")  # ffprobe's names for a file that holds one picture
_SNAP = Fraction(1, 100)  # phone clips with a variable rate average close to a standard one
_LAST_FRAME_WINDOW_S = 0.5


@dataclass(frozen=True)
class VideoInfo:
    path: Path
    duration: float
    width: int  # as displayed, after rotation
    height: int
    fps: Fraction
    rotation: int  # clockwise degrees the player turns the stored frames: 0, 90, 180, 270
    has_audio: bool
    codec: str
    hdr: bool
    size_bytes: int
    matrix: str = ""  # ffprobe's colour space, "" when the file doesn't say
    transfer: str = ""  # ffprobe's colour transfer, "" when the file doesn't say
    full_range: bool = False


def probe(path: Path) -> VideoInfo:
    """Reads a video's properties; raises VideoError when it is not a video ffmpeg can read."""
    try:
        stat = Path(path).stat()
    except OSError as e:
        raise VideoError(f"{Path(path).name} can't be opened: {e.strerror or e}") from e
    return _probe(Path(path), stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=256)
def _probe(path: Path, _mtime_ns: int, size: int) -> VideoInfo:
    try:
        out = capture(ffprobe_path(), ["-print_format", "json", "-show_format", "-show_streams", str(path)])
        data = json.loads(out)
    except (VideoError, ValueError) as e:
        raise VideoError(f"{path.name} is not a video this app can read.") from e
    if PICTURE.fullmatch(data.get("format", {}).get("format_name", "")):
        raise VideoError(f"{path.name} is a picture, not a video. Open it in Photos.")
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    duration = _number(data.get("format", {}).get("duration")) or _number(video and video.get("duration"))
    if video is None or not duration or not video.get("width") or not video.get("height"):
        raise VideoError(f"{path.name} is not a video this app can read.")
    width, height = _square_pixel_size(video)
    rotation = _rotation(video)
    if rotation in (90, 270):
        width, height = height, width
    transfer = _tagged(video.get("color_transfer"))
    full_range = video.get("color_range") == "pc" or str(video.get("pix_fmt", "")).startswith("yuvj")
    return VideoInfo(
        path=path, duration=duration, width=width, height=height, fps=_frame_rate(video), rotation=rotation,
        has_audio=any(s.get("codec_type") == "audio" for s in streams), codec=video.get("codec_name", ""),
        hdr=transfer in HDR_TRANSFERS, size_bytes=size, matrix=_tagged(video.get("color_space")),
        transfer=transfer, full_range=full_range)


def _number(value: object) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0


def _tagged(value: str | None) -> str:
    return "" if value in (None, "unknown", "reserved", "unspecified") else value  # type: ignore[return-value]


def _square_pixel_size(video: dict[str, Any]) -> tuple[int, int]:
    width, height = int(video["width"]), int(video["height"])
    num, _, den = str(video.get("sample_aspect_ratio", "1:1")).partition(":")
    if num.isdigit() and den.isdigit() and int(num) and int(den) and num != den:
        width = round(width * int(num) / int(den))
    return width, height


def _rotation(video: dict[str, Any]) -> int:
    """ffprobe reports anticlockwise degrees; phones' portrait clips show -90."""
    degrees = next((s["rotation"] for s in video.get("side_data_list", []) if "rotation" in s),
                   video.get("tags", {}).get("rotate", 0))
    return round(-_number(degrees) / 90) * 90 % 360


def _rate(video: dict[str, Any], key: str) -> Fraction:
    num, _, den = str(video.get(key, "0/0")).partition("/")
    return Fraction(int(num), int(den)) if num.isdigit() and den.isdigit() and int(num) and int(den) else Fraction(0)


def _frame_rate(video: dict[str, Any]) -> Fraction:
    """The clip's nominal rate; phones' variable-rate clips average below it when the light is low."""
    average, base = _rate(video, "avg_frame_rate"), _rate(video, "r_frame_rate")
    if base in STANDARD_RATES and (not average or base <= 2 * average):
        return base
    rate = average or base or Fraction(30)
    nearest = min(STANDARD_RATES, key=lambda r: abs(r - rate))
    return nearest if abs(nearest - rate) <= nearest * _SNAP else rate.limit_denominator(1001)


def display_size(info: VideoInfo, max_side: int) -> tuple[int, int]:
    """The upright size scaled down, never up, so the longest side fits `max_side`."""
    scale = min(1.0, max_side / max(info.width, info.height))
    return max(1, round(info.width * scale)), max(1, round(info.height * scale))


def frame_at(path: Path, seconds: float, max_side: int) -> tuple[int, int, bytes]:
    """The upright frame shown at `seconds`, as RGB24 with its longest side at most `max_side`."""
    info = probe(path)
    w, h = display_size(info, max_side)
    size = w * h * 3

    def grab(at: float, frames: list[str]) -> bytes:
        return capture(ffmpeg_path(), ["-ss", f"{max(0.0, at):.6f}", "-i", str(path), *frames, "-an", "-sn",
                                       "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"])

    data = grab(seconds, ["-frames:v", "1"])
    if len(data) < size:  # past the last frame: show the last one
        data = grab(min(seconds, info.duration) - _LAST_FRAME_WINDOW_S, [])
    if len(data) < size:
        raise VideoError(f"{path.name} has no picture at {seconds:.1f} s.")
    whole = len(data) // size * size
    return w, h, data[whole - size:whole]
