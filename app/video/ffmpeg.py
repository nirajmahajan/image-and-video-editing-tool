"""Finds ffmpeg and ffprobe, and runs them at below-normal priority with progress and cancel."""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import IO

import psutil

from app.tools import ffmpeg_dir
from app.video.model import Cancelled, DiskFull, VideoError

_WINDOWS = sys.platform == "win32"
# Windows: no console window flashes up, and the encoder yields to whatever the user is doing.
_CREATION_FLAGS = subprocess.CREATE_NO_WINDOW | psutil.BELOW_NORMAL_PRIORITY_CLASS if _WINDOWS else 0
_POLL_S = 0.1
_log = logging.getLogger(__name__)


def _tool(name: str) -> Path:
    bundled = ffmpeg_dir() / (f"{name}.exe" if _WINDOWS else name)
    if bundled.is_file():
        return bundled
    if found := shutil.which(name):
        return Path(found)
    raise VideoError(f"{name} is missing, so videos can't be opened or saved. Reinstall the app.")


def ffmpeg_path() -> Path:
    return _tool("ffmpeg")


def ffprobe_path() -> Path:
    return _tool("ffprobe")


def _start(cmd: list[str]) -> subprocess.Popen[bytes]:
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=_CREATION_FLAGS)
    if not _WINDOWS:
        try:
            me = psutil.Process(proc.pid)
            me.nice(max(me.nice(), 10))
        except psutil.Error:
            pass  # it already finished
    return proc


def _drain(stream: IO[bytes], sink: list[bytes]) -> None:
    for chunk in iter(lambda: stream.read(1 << 16), b""):
        sink.append(chunk)


def _failure(tool: str, log: str) -> VideoError:
    if "No space left on device" in log:
        return DiskFull("The disk is full. Make some room, then start again.")
    lines = [line.strip() for line in log.splitlines()]
    lines = [line for line in lines if line and not line.startswith("Last message repeated")]
    _log.warning("%s failed:\n%s", tool, "\n".join(lines[-50:]))
    return VideoError("It couldn't be made. A video in it is damaged, or of a kind this app can't read. "
                      f"({tool}: {lines[-1] if lines else 'stopped without saying why'})")


def capture(tool: Path, args: Sequence[str]) -> bytes:
    """Runs ffmpeg or ffprobe and returns what it wrote to stdout; raises VideoError when it fails."""
    proc = _start([str(tool), "-hide_banner", "-v", "error", *args])
    out: list[bytes] = []
    err: list[bytes] = []
    readers = [threading.Thread(target=_drain, args=(s, sink), daemon=True)
               for s, sink in ((proc.stdout, out), (proc.stderr, err))]
    for r in readers:
        r.start()
    proc.wait()
    for r in readers:
        r.join()
    if proc.returncode != 0:
        raise _failure(tool.stem, b"".join(err).decode("utf-8", "replace"))
    return b"".join(out)


def run_ffmpeg(args: Sequence[str], cancel: threading.Event, seconds: float = 0.0,
               progress: Callable[[float], None] | None = None, log_level: str = "error") -> str:
    """Runs one ffmpeg command; `progress` gets 0..1 of `seconds` of output. Returns ffmpeg's log."""
    proc = _start([str(ffmpeg_path()), "-hide_banner", "-nostdin", "-y", "-v", log_level,
                   "-progress", "pipe:1", "-nostats", *args])
    done_us = [0]
    err: list[bytes] = []

    def read_progress(stream: IO[bytes]) -> None:
        for line in iter(stream.readline, b""):
            key, _, value = line.decode("ascii", "replace").strip().partition("=")
            if key == "out_time_us" and value.lstrip("-").isdigit():
                done_us[0] = max(done_us[0], int(value))

    readers = [threading.Thread(target=read_progress, args=(proc.stdout,), daemon=True),
               threading.Thread(target=_drain, args=(proc.stderr, err), daemon=True)]
    for r in readers:
        r.start()
    reported = -1
    while proc.poll() is None:
        if cancel.is_set():
            proc.kill()
            proc.wait()
            raise Cancelled
        if progress and seconds > 0 and done_us[0] != reported:
            reported = done_us[0]
            progress(min(1.0, reported / 1e6 / seconds))
        cancel.wait(_POLL_S)
    for r in readers:
        r.join()
    log = b"".join(err).decode("utf-8", "replace")
    if proc.returncode != 0:
        raise _failure("ffmpeg", log)
    if progress:
        progress(1.0)
    return log
