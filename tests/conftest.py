from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import threading
import time
import traceback
import tracemalloc
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.exiftool import ExifTool

TESTS = Path(__file__).resolve().parent
CACHE = TESTS / ".cache"
PINS = json.loads((TESTS / "fixtures" / "raws.json").read_text())


def allocated_peak(fn: Callable[[], object]) -> int:
    """Peak bytes that Python and numpy held while `fn` ran, above what was held before."""
    tracemalloc.start()
    try:
        fn()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@pytest.fixture(scope="session")
def et() -> Iterator[ExifTool]:
    with ExifTool() as session:
        yield session


@pytest.fixture(scope="session")
def raw() -> Callable[[str], Path]:
    """Downloaded sample by name from raws.json, checked by SHA-256 and cached."""

    def get(name: str) -> Path:
        pin = PINS[name]
        dest = CACHE / "raw" / name
        if dest.exists() and _sha256(dest) == pin["sha256"]:
            return dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(f"{name}.{os.getpid()}.part")
        request = urllib.request.Request(pin["url"], headers={"User-Agent": "ivet-tests"})
        with urllib.request.urlopen(request, timeout=600) as response, part.open("wb") as f:
            shutil.copyfileobj(response, f)
        if _sha256(part) != pin["sha256"]:
            part.unlink()
            raise RuntimeError(f"{name}: downloaded file does not match its SHA-256")
        try:
            os.replace(part, dest)
        except PermissionError:
            # Windows: another worker already placed it and has it open.
            part.unlink()
            if _sha256(dest) != pin["sha256"]:
                raise
        return dest

    return get


@pytest.fixture(scope="session")
def fixtures_dir(raw: Callable[[str], Path], et: ExifTool) -> Path:
    """Generated fixtures, built once per version of the generator."""
    from tests.fixtures.make_fixtures import make_fixtures

    sources = [TESTS / "fixtures" / "make_fixtures.py", TESTS.parent / "app" / "core" / "icc.py"]
    key = hashlib.sha256(b"".join(p.read_bytes() for p in sources)).hexdigest()[:16]
    target = CACHE / "generated" / key
    if (target / "MANIFEST.json").exists():
        return target
    work = target.with_name(f"{key}.{os.getpid()}.tmp")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    make_fixtures(work, raw, et)
    try:
        os.replace(work, target)
    except OSError:
        shutil.rmtree(work, ignore_errors=True)
    for stale in target.parent.iterdir():
        if stale != target and "." not in stale.name:
            shutil.rmtree(stale, ignore_errors=True)
    return target


@pytest.fixture(scope="session")
def videos(et: ExifTool) -> Any:
    """Generated test videos (tests/video_fixtures.py), built once per version of the generator."""
    from tests.video_fixtures import make_videos

    return make_videos(et)


class VirtualSpeakers:
    """A sound card that plays nothing: it asks for samples at the pace speakers would, and keeps them."""

    _BLOCK = 480  # frames, 10 ms

    def __init__(self, samplerate: float, channels: int, dtype: str, latency: float,
                 callback: Callable[..., None]) -> None:
        assert dtype == "int16"
        self.samplerate, self.channels, self.latency, self.played = samplerate, channels, latency, bytearray()
        self._callback, self._stop = callback, threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def abort(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(5)

    close = abort

    def _run(self) -> None:
        began, n = time.monotonic(), 0
        while not self._stop.is_set():
            now, out = time.monotonic(), bytearray(self._BLOCK * self.channels * 2)
            self._callback(out, self._BLOCK, SimpleNamespace(outputBufferDacTime=now + self.latency, currentTime=now),
                           SimpleNamespace(output_underflow=False))
            self.played += out
            n += 1
            self._stop.wait(max(0.0, began + n * self._BLOCK / self.samplerate - time.monotonic()))


@pytest.fixture(autouse=True)
def speakers(monkeypatch: pytest.MonkeyPatch) -> list[VirtualSpeakers]:
    """Every sound a test plays goes to virtual speakers, never the computer's; the list holds each one opened."""
    opened: list[VirtualSpeakers] = []

    def open_stream(**kwargs: Any) -> VirtualSpeakers:
        opened.append(VirtualSpeakers(**kwargs))
        return opened[-1]

    monkeypatch.setattr("sounddevice.query_devices",
                        lambda **_: {"default_samplerate": 48000.0, "max_output_channels": 2,
                                     "default_high_output_latency": 0.02})
    monkeypatch.setattr("sounddevice.RawOutputStream", open_stream)
    return opened


@pytest.fixture(scope="session")
def manifest(fixtures_dir: Path) -> dict[str, dict[str, Any]]:
    return json.loads((fixtures_dir / "MANIFEST.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def qapp() -> Any:
    """The Qt application, offscreen, styled as the app styles itself."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from app.ui.theme import QSS

    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)
    return app


def run_events(seconds: float) -> None:
    """Runs the Qt event loop for a while, as the app's own loop does, with the app's other threads running too."""
    from PySide6.QtTest import QTest

    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QTest.qWait(1)
        time.sleep(0.009)  # QTest.qWait holds Python's lock, which would stall playback and sound threads


def wait_until(condition: Callable[[], object], timeout: float = 20.0,
               describe: Callable[[], str] | None = None) -> None:
    """Runs the Qt event loop until `condition()` holds; `describe` says what the window showed instead."""
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting for the window" + (f": {describe()}" if describe else ""))
        run_events(0.01)


@pytest.fixture(autouse=True)
def no_hidden_errors(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fails a test when a Qt slot raised in it: Qt prints the error and carries on."""
    errors: list[str] = []
    monkeypatch.setattr(sys, "excepthook", lambda *e: errors.append("".join(traceback.format_exception(*e))))
    yield
    assert not errors, errors[0]


@pytest.fixture
def window(qapp: Any, et: ExifTool, tmp_path: Path) -> Iterator[Any]:
    """The main window over a fresh session, sized like a small laptop screen."""
    from app.core.thumbs import ThumbCache
    from app.ui.window import MainWindow
    from app.ui.workers import BatchWorker, PreviewWorker, SessionWorker, ThumbLoader
    from app.workspace.prefs import Prefs
    from app.workspace.session import Session

    worker = SessionWorker(lambda: Session(et, tmp_path / "app", Prefs()))
    thumbs = ThumbLoader(ThumbCache(tmp_path / "thumbs"))
    previews = PreviewWorker()
    batches = BatchWorker(cores=2)
    w = MainWindow(worker, thumbs, previews, batches)
    w.resize(1366, 768)
    yield w
    batches.stop()
    batches.wait()
    worker.close()
    thumbs.stop()
    previews.stop()


def settled(w: Any) -> bool:
    return w.snap is not None and not w.scanning
