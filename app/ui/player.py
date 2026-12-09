"""What the editor plays: frames one at a time while scrubbing, and while playing frames in time with the sound."""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from app.video.ffmpeg import ffmpeg_path
from app.video.model import VideoError
from app.video.probe import VideoInfo, frame_at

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


class Output(Protocol):
    """A sound card stream, as PortAudio's: started, it calls back for samples whenever it has room for more."""

    samplerate: float
    channels: int
    latency: float  # seconds from a call back to its samples being heard

    def start(self) -> None: ...
    def abort(self) -> None: ...
    def close(self) -> None: ...


OutputCallback = Callable[[Any, int, Any, Any], None]  # samples to fill, frames, timing, status
_MIN_LATENCY_S = 0.1


def speakers(callback: OutputCallback) -> Output:
    """The computer's default sound output; raises OSError when there is none or it won't open."""
    try:
        import sounddevice as sd  # loads PortAudio, and raises OSError when it can't
    except ImportError as e:
        raise OSError(f"no sound library: {e}") from e
    try:
        device = sd.query_devices(kind="output")
        # Python fills the card between other work, so the card keeps enough queued to ride out a pause.
        return sd.RawOutputStream(samplerate=device["default_samplerate"],
                                  channels=min(2, int(device["max_output_channels"])), dtype="int16",
                                  latency=max(_MIN_LATENCY_S, float(device["default_high_output_latency"])),
                                  callback=callback)
    except (sd.PortAudioError, ValueError) as e:
        raise OSError(f"no sound output: {e}") from e


class Sound:
    """A clip's sound from a time to an end, playing; its clock says which moment is being heard."""

    _BUFFER_S = 0.5  # decoded ahead of the sound card

    def __init__(self, path: Path, start: float, end: float, output: Callable[[OutputCallback], Output]) -> None:
        self._start = start
        self._lock = threading.Condition()
        self._pending = bytearray()
        self._ended = self._closing = False
        self._next_dac: float | None = None  # when the next samples handed over will be heard
        self._played: deque[tuple[float, int, int]] = deque(maxlen=1024)  # heard from, frames before, frames
        self._frames = 0
        self._stream = output(self._fill)
        self._rate, channels = float(self._stream.samplerate), int(self._stream.channels)
        self._latency = float(self._stream.latency)
        self._frame_bytes = 2 * channels
        try:
            cmd = [str(ffmpeg_path()), "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-i", str(path),
                   "-t", f"{max(0.0, end - start):.3f}", "-map", "0:a:0", "-ac", str(channels),
                   "-ar", f"{self._rate:g}", "-f", "s16le", "pipe:1"]
            self._proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        except BaseException:
            self._stream.close()
            raise
        self._reader = threading.Thread(target=self._read, name="sound", daemon=True)
        self._reader.start()
        self._stream.start()

    def position(self) -> float | None:
        """Seconds into the clip being heard now; None until the speakers start."""
        now = time.monotonic()
        with self._lock:
            for heard_from, before, frames in reversed(self._played):
                if heard_from <= now:
                    return self._start + (before + min(frames, (now - heard_from) * self._rate)) / self._rate
        return None

    def close(self) -> None:
        with self._lock:
            self._closing = True
            self._lock.notify_all()
        try:
            self._stream.abort()
            self._stream.close()
        except Exception as e:  # the picture still stops when the sound card won't
            log.warning("The sound output did not close: %s", e)
        self._proc.kill()
        self._proc.wait()
        self._reader.join(5)

    def _read(self) -> None:
        stdout = self._proc.stdout
        assert stdout is not None
        for chunk in iter(lambda: stdout.read1(1 << 15), b""):
            with self._lock:
                while len(self._pending) >= self._BUFFER_S * self._rate * self._frame_bytes and not self._closing:
                    self._lock.wait()
                if self._closing:
                    return
                self._pending += chunk
        with self._lock:
            self._ended = True

    def _fill(self, out: Any, frames: int, timing: Any, status: Any) -> None:
        """Runs on the sound card's thread, so it only copies."""
        now, wanted = time.monotonic(), frames * self._frame_bytes
        with self._lock:
            if self._closing:  # silent at once, though a sound card can take a moment to stop
                out[:wanted] = bytes(wanted)
                return
            take = min(len(self._pending), wanted)
            take -= take % self._frame_bytes
            out[:take] = self._pending[:take]
            out[take:wanted] = bytes(wanted - take)
            del self._pending[:take]
            if self._next_dac is None or status.output_underflow:
                ahead = timing.outputBufferDacTime - timing.currentTime
                self._next_dac = now + (ahead if 0 < ahead < 1 else self._latency)
            # Once the sound has run out, the silence after it still keeps time for the picture.
            gone = self._ended and len(self._pending) < self._frame_bytes
            heard = frames if gone else take // self._frame_bytes
            self._played.append((self._next_dac, self._frames, heard))
            self._frames += heard
            self._next_dac += frames / self._rate
            self._lock.notify_all()


def play_sound(path: Path, start: float, end: float) -> Sound | None:
    """The sound playing on the speakers; None, so the picture plays alone, when no speakers can play it."""
    try:
        return Sound(path, start, end, speakers)
    except (OSError, VideoError) as e:
        log.warning("Playing %s without sound: %s", path.name, e)
        return None


class Clock(Protocol):
    def position(self) -> float | None: ...
    def close(self) -> None: ...


class Playback(QObject):
    """Plays a clip from a time to an end as frames the editor paints, in time with its sound when it has any."""

    frame = Signal(QImage, float)  # the frame, its time in the clip
    ended = Signal()
    _CATCH_UP_S = 0.25  # behind the sound, frames are skipped, but one is still shown at least this often

    def __init__(self, max_side: int = 960,
                 sound: Callable[[Path, float, float], Clock | None] | None = None) -> None:
        super().__init__()
        self._max_side = max_side
        self._sound = sound or play_sound
        self._proc: subprocess.Popen[bytes] | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._shown = threading.Event()  # set once the frames are over, before the sound closes
        self._closing: list[threading.Thread] = []  # stopped, still closing their sound

    @property
    def playing(self) -> bool:
        return self._thread is not None and not self._shown.is_set()

    def play(self, info: VideoInfo, start: float, end: float) -> None:
        """Frames come upright, scaled so their longest side fits `max_side`."""
        self.stop()
        scale = min(1.0, self._max_side / max(info.width, info.height))
        w, h = max(2, round(info.width * scale / 2) * 2), max(2, round(info.height * scale / 2) * 2)
        rate = min(float(info.fps), 30.0) or 30.0
        cmd = [str(ffmpeg_path()), "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-i", str(info.path),
               "-t", f"{max(0.0, end - start):.3f}", "-an", "-vf", f"fps={rate:g},scale={w}:{h}",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
        self._stop, self._shown = threading.Event(), threading.Event()
        self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      creationflags=NO_WINDOW)
        sound = (info.path, start, end) if info.has_audio else None
        self._thread = threading.Thread(
            target=self._pump, args=(self._proc, self._stop, self._shown, w, h, rate, start, sound),
            name="playback", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Returns once no more frames come; the sound closes on the playback's own thread, as that can be slow."""
        self._stop.set()
        if self._proc is not None:
            self._proc.kill()
            self._proc.wait()
            self._proc = None
        if self._thread is not None:
            self._shown.wait(5)
            self._closing.append(self._thread)
            self._thread = None
        self._closing = [t for t in self._closing if t.is_alive()]

    def close(self) -> None:
        """Stops, and waits for every sound to close, as the app quits."""
        self.stop()
        for t in self._closing:
            t.join(5)

    def _pump(self, proc: subprocess.Popen[bytes], stop: threading.Event, shown: threading.Event, w: int, h: int,
              rate: float, start: float, sound_from: tuple[Path, float, float] | None) -> None:
        # Opened here rather than in play(): a sound card can take a moment to open.
        sound = self._sound(*sound_from) if sound_from is not None else None
        try:
            self._show_frames(proc, stop, w, h, rate, start, sound)
        finally:
            shown.set()
            if sound is not None:
                sound.close()

    def _show_frames(self, proc: subprocess.Popen[bytes], stop: threading.Event, w: int, h: int, rate: float,
                     start: float, sound: Clock | None) -> None:
        size, n, began, shown = w * h * 3, 0, 0.0, 0.0
        skipped: tuple[bytes, float] | None = None

        def now() -> float | None:
            return sound.position() if sound is not None else start + time.monotonic() - began

        def wait_for(at: float) -> bool:
            """Waits until the moment `at` is being heard (or, without sound, has come); False once stopped."""
            while not stop.is_set():
                heard = now()
                if heard is not None and heard >= at:
                    return True
                stop.wait(0.005 if heard is None else min(at - heard, 0.05))
            return False

        assert proc.stdout is not None
        while not stop.is_set():
            data = proc.stdout.read(size)
            if len(data) < size:
                break
            at = start + n / rate
            if n == 0:
                began = time.monotonic()  # without sound, the clock starts with the first frame
            elif not wait_for(at):
                return
            n += 1
            heard = now()
            if heard is not None and heard >= at + 1 / rate and time.monotonic() - shown < self._CATCH_UP_S:
                skipped = data, at  # already late for the next frame too
                continue
            shown, skipped = time.monotonic(), None
            self.frame.emit(rgb_image(w, h, data), at)
        if stop.is_set():
            return
        if skipped is not None:  # the picture ends on the last frame
            self.frame.emit(rgb_image(w, h, skipped[0]), skipped[1])
        if wait_for(start + n / rate):
            self.ended.emit()
