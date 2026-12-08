"""Small generated videos for the video tests, built with ffmpeg and cached under tests/.cache/video/."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.core.exiftool import ExifTool
from app.video.ffmpeg import ffmpeg_path, ffprobe_path

CACHE = Path(__file__).resolve().parent / ".cache" / "video"
CREATION_DATE = "2024:05:01 10:20:30+05:30"  # Keys:CreationDate, local time
MOVIE_DATE = "2024:05:01 04:50:30"  # QuickTime:CreateDate, UTC
GPS = "18.5204 73.8567 560"
SDR = ",setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
HLG = ",format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc:range=tv"
H264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p"]
AAC = ["-c:a", "aac", "-b:a", "128k"]


@dataclass(frozen=True)
class Videos:
    main: Path  # 1280x720, 30 fps, 6 s, a 440 Hz tone, colours that change over time; Keys date, GPS, make, model
    portrait: Path  # main's frames stored landscape, shown portrait (720x1280) as phones do
    silent: Path  # 1280x720, 30 fps, 3 s, no sound, colours untagged
    full_hd: Path  # 1920x1080, 25 fps, 3 s, a 660 Hz tone
    hlg: Path  # 10-bit HLG HEVC, 640x360, 30 fps, 2 s


def _ffmpeg(*args: str) -> None:
    subprocess.run([str(ffmpeg_path()), "-hide_banner", "-v", "error", "-y", *args], check=True)


def _lavfi(video: str, tone: int | None) -> list[str]:
    return ["-f", "lavfi", "-i", video, *(["-f", "lavfi", "-i", f"sine=f={tone}:r=48000"] if tone else [])]


def _build(folder: Path, et: ExifTool) -> None:
    main = folder / "main.mp4"
    _ffmpeg(*_lavfi(f"testsrc2=s=1280x720:r=30:d=6,hue=H=2*PI*t/6{SDR}", 440), "-t", "6", *H264, *AAC,
            "-metadata", "creation_time=2024-05-01T04:50:30Z", str(main))
    et.run("-overwrite_original", f"-Keys:CreationDate={CREATION_DATE}", f"-Keys:GPSCoordinates#={GPS}",
           "-Keys:Make=Apple", "-Keys:Model=iPhone 15", str(main))
    _ffmpeg("-display_rotation:v:0", "-90", "-i", str(main), "-c", "copy", str(folder / "portrait.mp4"))
    _ffmpeg(*_lavfi(f"testsrc=s=1280x720:r=30:d=3{SDR}", None), *H264, str(folder / "silent.mp4"))
    _ffmpeg(*_lavfi(f"testsrc2=s=1920x1080:r=25:d=3{SDR}", 660), "-t", "3", *H264, *AAC, str(folder / "full_hd.mp4"))
    _ffmpeg(*_lavfi(f"testsrc2=s=640x360:r=30:d=2{HLG}", 330), "-t", "2", "-c:v", "libx265",
            "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1",
            "-x265-params", "log-level=error", *AAC, str(folder / "hlg.mp4"))


def make_videos(et: ExifTool) -> Videos:
    """The fixture videos, built once per version of this file."""
    key = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:16]
    target = CACHE / key
    if not (target / "hlg.mp4").exists():
        work = target.with_name(f"{key}.{os.getpid()}.tmp")
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        _build(work, et)
        try:
            os.replace(work, target)
        except OSError:  # another test worker got there first
            shutil.rmtree(work, ignore_errors=True)
        for stale in CACHE.iterdir():
            if stale != target and "." not in stale.name:
                shutil.rmtree(stale, ignore_errors=True)
    return Videos(*(target / f"{name}.mp4" for name in ("main", "portrait", "silent", "full_hd", "hlg")))


def streams(path: Path) -> dict[str, dict]:
    """ffprobe's video and audio streams (first of each), with the container's format under "format"."""
    out = subprocess.run([str(ffprobe_path()), "-v", "error", "-print_format", "json", "-show_format",
                          "-show_streams", str(path)], capture_output=True, check=True).stdout
    data = json.loads(out)
    found: dict[str, dict] = {"format": data["format"]}
    for s in data["streams"]:
        found.setdefault(s["codec_type"], s)
    return found


def frame(w: int, h: int, data: bytes) -> np.ndarray:
    return np.frombuffer(data, np.uint8).reshape(h, w, 3).astype(np.float64)


def sound(path: Path, start: float, seconds: float) -> np.ndarray:
    """Mono samples, -1..1, from `start` for `seconds`."""
    out = subprocess.run([str(ffmpeg_path()), "-v", "error", "-ss", f"{start}", "-t", f"{seconds}", "-i", str(path),
                          "-vn", "-ac", "1", "-ar", "48000", "-f", "s16le", "pipe:1"], capture_output=True,
                         check=True).stdout
    return np.frombuffer(out, np.int16) / 32768
