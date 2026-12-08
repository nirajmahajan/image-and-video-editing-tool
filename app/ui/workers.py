"""Work that must stay off the UI thread: the session's scans and changes, and thumbnails."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtGui import QImage

from app.core.thumbs import ThumbCache, thumbnail
from app.jobs.plan import PlanError
from app.ui.theme import to_qimage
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
        except PlanError as e:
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
