"""Work that must stay off the UI thread: the session's scans and changes, thumbnails, previews, the batch and
the videos."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtGui import QImage

from app.core.decode import DecodeError
from app.core.exiftool import ExifToolMissing
from app.core.settings import Settings
from app.core.thumbs import ThumbCache, thumbnail
from app.jobs.pipeline import FileResult
from app.jobs.plan import Batch, PlanError, unwritable
from app.jobs.report import write_report
from app.jobs.scheduler import BatchStopped, run_batch
from app.ui.theme import to_qimage
from app.video.model import Cancelled as VideoCancelled
from app.video.model import DiskFull, Item, RenderResult, VideoError, VideoSettings
from app.workspace.preview import Previewer
from app.workspace.run import RunSummary
from app.workspace.session import Session

log = logging.getLogger(__name__)
Change = Callable[[Session], object]


class Cancelled(Exception):
    """Raised inside a scan when the window is closing."""


class SessionWorker(QObject):
    """Owns the Session on its own thread and runs every change there, in the order they were made.

    A snapshot follows once no change is waiting, so a burst of changes gives one snapshot. It comes with the
    number of changes it includes: fewer than `submitted` means more changes were made since, and it is stale.
    """

    snapshot = Signal(object, int)  # Snapshot, changes included
    scan_progress = Signal(int, int)
    failed = Signal(str)
    _run_change = Signal(object)

    def __init__(self, make_session: Callable[[], Session]) -> None:
        super().__init__()
        self._make = make_session
        self._session: Session | None = None
        self._waiting = 0
        self.submitted = 0
        self._ran = 0
        self._lock = threading.Lock()
        self._closing = threading.Event()
        self._thread = QThread()
        self._thread.setObjectName("session")
        self.moveToThread(self._thread)
        self._run_change.connect(self._run)
        self._thread.start()

    def submit(self, change: Change) -> None:
        """Queues `change(session)`; scans inside it report through `progress`."""
        with self._lock:
            self._waiting += 1
            self.submitted += 1
        self._run_change.emit(change)

    def progress(self, done: int, total: int) -> None:
        if self._closing.is_set():
            raise Cancelled
        self.scan_progress.emit(done, total)

    def close(self) -> None:
        """Lets waiting changes finish (a scan stops at its next chunk), saves, and stops the thread."""
        if self._closing.is_set():
            return
        self._closing.set()
        self.submit(self._stop)
        self._thread.wait()

    def _stop(self, session: Session) -> None:
        session.save()

    @Slot(object)
    def _run(self, change: Change) -> None:
        try:
            if self._session is None:
                self._session = self._make()
            change(self._session)
        except Cancelled:
            pass
        except (PlanError, ExifToolMissing) as e:
            self.failed.emit(str(e))
        except Exception as e:
            log.exception("Session change failed")
            self.failed.emit(f"Something went wrong: {e}")
        if change == self._stop:
            self._thread.quit()
            return
        self._ran += 1
        with self._lock:
            self._waiting -= 1
            last = self._waiting == 0
        if last and self._session is not None and not self._closing.is_set():
            try:
                self._session.save()  # what the user set outlasts a crash or a power cut
            except Exception:  # what is on screen still has to follow the change
                log.exception("Saving the session failed")
            try:
                self.snapshot.emit(self._session.snapshot(), self._ran)
            except Exception as e:
                log.exception("Snapshot failed")
                self.failed.emit(f"Something went wrong: {e}")


class ThumbLoader(QObject):
    """Makes thumbnails through the disk cache on a few threads, the most recently requested first.

    `ready` gives a null image for a file no decoder can read.
    """

    ready = Signal(object, QImage)  # Path, QImage

    def __init__(self, cache: ThumbCache, threads: int = 2) -> None:
        super().__init__()
        self._cache = cache
        self._wanted: list[Path] = []
        self._busy: set[Path] = set()
        self._cv = threading.Condition()
        self._stopped = False
        self._threads = [threading.Thread(target=self._work, name=f"thumbs-{i}", daemon=True) for i in range(threads)]
        for t in self._threads:
            t.start()

    def request(self, paths: Sequence[Path]) -> None:
        with self._cv:
            fresh = [p for p in dict.fromkeys(paths) if p not in self._busy]
            chosen = set(fresh)
            self._wanted = fresh + [p for p in self._wanted if p not in chosen]
            self._cv.notify_all()

    def stop(self) -> None:
        with self._cv:
            self._stopped = True
            self._wanted.clear()
            self._cv.notify_all()
        for t in self._threads:
            t.join()

    def _work(self) -> None:
        while True:
            with self._cv:
                while not self._wanted and not self._stopped:
                    self._cv.wait()
                if self._stopped:
                    return
                path = self._wanted.pop(0)
                self._busy.add(path)
            try:
                image = self._make(path)
            finally:
                with self._cv:
                    self._busy.discard(path)
            self.ready.emit(path, image)

    def _make(self, path: Path) -> QImage:
        try:
            pixels = self._cache.get(path)
            if pixels is None:
                pixels = thumbnail(path)
                if pixels is None:
                    return QImage()
                try:
                    self._cache.put(path, pixels)
                except OSError:
                    log.warning("Could not cache the thumbnail of %s", path, exc_info=True)
            return to_qimage(pixels)
        except Exception:
            log.exception("Thumbnail failed for %s", path)
            return QImage()


class PreviewWorker(QObject):
    """Draws previews on one thread. Only the newest request is drawn, once no newer one came for `DEBOUNCE`."""

    ready = Signal(int, QImage)  # request number, picture
    failed = Signal(int, str)  # request number, what to show instead
    DEBOUNCE = 0.15

    def __init__(self, previewer: Previewer | None = None) -> None:
        super().__init__()
        self._previewer = previewer or Previewer()
        self._cv = threading.Condition()
        self._job: tuple[int, Callable[[Previewer], np.ndarray]] | None = None
        self._due = 0.0
        self._count = 0
        self._stopped = False
        self._thread = threading.Thread(target=self._work, name="preview", daemon=True)
        self._thread.start()

    def request(self, draw: Callable[[Previewer], np.ndarray]) -> int:
        with self._cv:
            self._count += 1
            self._job = (self._count, draw)
            self._due = time.monotonic() + self.DEBOUNCE
            self._cv.notify_all()
            return self._count

    def stop(self) -> None:
        with self._cv:
            self._stopped = True
            self._job = None
            self._cv.notify_all()
        self._thread.join()

    def _work(self) -> None:
        while True:
            with self._cv:
                while not self._stopped and (self._job is None or time.monotonic() < self._due):
                    self._cv.wait(None if self._job is None else max(0.0, self._due - time.monotonic()))
                if self._stopped or self._job is None:
                    return
                number, draw = self._job
                self._job = None
            try:
                self.ready.emit(number, to_qimage(draw(self._previewer)))
            except DecodeError as e:
                self.failed.emit(number, str(e))
            except Exception:
                log.exception("Preview failed")
                self.failed.emit(number, "This photo could not be shown.")


class BatchWorker(QObject):
    """Runs one batch at a time on its own thread. `stop` lets the photos in progress finish and starts no more."""

    progress = Signal(object)  # Progress
    result = Signal(object)  # FileResult, before the progress that counts it
    finished = Signal(object)  # RunSummary

    def __init__(self, cores: int | None = None) -> None:
        super().__init__()
        self._cores = cores
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self.running = False  # false again before `finished` is sent

    def start(self, batch: Batch, settings: Settings) -> None:
        if self.running:
            raise RuntimeError("a batch is already running")
        self.running = True
        self._cancel.clear()
        self._thread = threading.Thread(target=self._run, args=(batch, settings), name="batch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._cancel.set()

    def wait(self) -> None:
        if self._thread is not None:
            self._thread.join()

    def _run(self, batch: Batch, settings: Settings) -> None:
        started = time.monotonic()
        results: list[FileResult] = []
        error = None

        def finished_one(r: FileResult) -> None:
            results.append(r)
            self.result.emit(r)

        try:
            run_batch(batch, settings, self.progress.emit, self._cancel, cores=self._cores, on_result=finished_one)
        except BatchStopped as e:
            error = str(e)
        except Exception as e:
            log.exception("Batch failed")
            error = f"Something went wrong: {e}"
        report = None
        try:
            report = write_report(results, batch.skipped, batch.out_root)
        except Exception:
            log.exception("Report failed")
        self.running = False
        self.finished.emit(RunSummary(tuple(results), len(batch.photos) + len(batch.copies), batch.out_root, report,
                                      time.monotonic() - started, self._cancel.is_set(), error))


@dataclass(frozen=True)
class VideoRun:
    """What a video run made, as the done dialog shows it."""

    results: tuple[RenderResult, ...]
    out_root: Path
    elapsed: float
    stopped: bool
    errors: tuple[str, ...]  # why each video that couldn't be made wasn't


VideoJob = tuple[Sequence[Item], Path]  # what goes into one output, and where it is saved
Render = Callable[[Sequence[Item], Path, VideoSettings, Callable[[str, float], None], threading.Event], RenderResult]


class VideoWorker(QObject):
    """Makes the videos of a run one after another on its own thread; `stop` ends the one being made."""

    progress = Signal(str, float, int, int)  # stage, 0..1 over the whole run, video number, videos in all
    finished = Signal(object)  # VideoRun

    def __init__(self, render: Render | None = None) -> None:
        super().__init__()
        self._render = render
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self.running = False  # false again before `finished` is sent

    def start(self, jobs: Sequence[VideoJob], settings: VideoSettings, out_root: Path) -> None:
        if self.running:
            raise RuntimeError("videos are already being made")
        self.running = True
        self._cancel.clear()
        self._thread = threading.Thread(target=self._run, args=(list(jobs), settings, out_root), name="videos",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._cancel.set()

    def wait(self) -> None:
        if self._thread is not None:
            self._thread.join()

    def _run(self, jobs: list[VideoJob], settings: VideoSettings, out_root: Path) -> None:
        from app.video.render import render

        make = self._render or render
        started, results, errors = time.monotonic(), [], []
        for i, (items, dst) in enumerate(jobs):
            def progress(stage: str, fraction: float, i: int = i) -> None:
                self.progress.emit(stage, (i + min(1.0, max(0.0, fraction))) / len(jobs), i, len(jobs))

            try:
                results.append(make(items, dst, settings, progress, self._cancel))
            except VideoCancelled:
                break
            except DiskFull as e:
                errors.append(str(e))
                break
            except VideoError as e:
                if reason := unwritable(out_root):  # its drive was unplugged
                    errors.append(reason)
                    break
                errors.append(f"{dst.name}: {e}")
            except Exception as e:
                log.exception("Making %s failed", dst.name)
                errors.append(f"{dst.name}: something went wrong: {e}")
        self.running = False
        self.finished.emit(VideoRun(tuple(results), out_root, time.monotonic() - started, self._cancel.is_set(),
                                    tuple(errors)))
