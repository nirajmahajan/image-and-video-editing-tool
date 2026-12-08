"""Frames of a video for the editor: one at a time while scrubbing, and a silent stream while playing."""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from app.video.ffmpeg import ffmpeg_path
from app.video.model import VideoError
from app.video.probe import frame_at

log = logging.getLogger(__name__)

Grab = Callable[[Path, float, int], tuple[int, int, bytes]]  # path, seconds, longest side -> RGB24 frame
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW: no console flashes up


def rgb_image(width: int, height: int, data: bytes) -> QImage:
    return QImage(data, width, height, width * 3, QImage.Format.Format_RGB888).copy()


class FrameGrabber(QObject):
    """Grabs frames on its own thread, in the order asked.

    With `newest_only`, a request replaces any still waiting, so scrubbing shows where the pointer is now.
    """

    grabbed = Signal(object, float, QImage)  # path, seconds, frame

    def __init__(self, grab: Grab = frame_at, max_side: int = 960, newest_only: bool = True) -> None:
        super().__init__()
        self._grab, self._max_side, self._newest_only = grab, max_side, newest_only
        self._wanted: list[tuple[Path, float]] = []
        self._wake = threading.Condition()
        self._stopping = False
        self._thread = threading.Thread(target=self._loop, name="frame grabber", daemon=True)
        self._thread.start()

    def request(self, path: Path, seconds: float) -> None:
        with self._wake:
            if self._newest_only:
                self._wanted.clear()
            self._wanted.append((path, seconds))
            self._wake.notify()

    def stop(self) -> None:
        with self._wake:
            self._stopping = True
            self._wake.notify()
        self._thread.join(5)

    def _loop(self) -> None:
        while True:
            with self._wake:
                while not self._wanted and not self._stopping:
                    self._wake.wait()
                if self._stopping:
                    return
                path, seconds = self._wanted.pop(0)
            try:
                w, h, data = self._grab(path, seconds, self._max_side)
            except (VideoError, OSError) as e:
                log.warning("No frame from %s at %.2f s: %s", path.name, seconds, e)
                continue
            self.grabbed.emit(path, seconds, rgb_image(w, h, data))


class Playback(QObject):
    """Plays a clip without sound from a time to an end, at its own pace, as frames the editor paints."""

    frame = Signal(QImage, float)  # the frame, its time in the clip
    ended = Signal()

    def __init__(self, max_side: int = 960) -> None:
        super().__init__()
        self._max_side = max_side
        self._proc: subprocess.Popen[bytes] | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @property
    def playing(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def play(self, path: Path, start: float, end: float, size: tuple[int, int], fps: float) -> None:
        """`size` is the clip's upright size; frames come scaled so their longest side fits `max_side`."""
        self.stop()
        scale = min(1.0, self._max_side / max(size))
        w, h = max(2, round(size[0] * scale / 2) * 2), max(2, round(size[1] * scale / 2) * 2)
        rate = min(fps, 30.0) or 30.0
        cmd = [str(ffmpeg_path()), "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-i", str(path),
               "-t", f"{max(0.0, end - start):.3f}", "-an", "-vf", f"fps={rate:g},scale={w}:{h}",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
        self._stop = threading.Event()
        self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      creationflags=NO_WINDOW)
        self._thread = threading.Thread(target=self._pump, args=(self._proc, self._stop, w, h, rate, start),
                                        name="playback", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._proc is not None:
            self._proc.kill()
            self._proc.wait()
            self._proc = None
        if self._thread is not None:
            self._thread.join(5)
            self._thread = None

    def _pump(self, proc: subprocess.Popen[bytes], stop: threading.Event, w: int, h: int, rate: float,
              start: float) -> None:
        size, began, n = w * h * 3, time.monotonic(), 0
        assert proc.stdout is not None
        while not stop.is_set():
            data = proc.stdout.read(size)
            if len(data) < size:
                break
            due = began + n / rate - time.monotonic()
            if due > 0 and stop.wait(due):
                return
            self.frame.emit(rgb_image(w, h, data), start + n / rate)
            n += 1
        if not stop.is_set():
            self.ended.emit()
