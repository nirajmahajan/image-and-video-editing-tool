"""Runs a batch on as many worker processes as the machine's free memory allows, at below-normal priority."""

from __future__ import annotations

import atexit
import multiprocessing
import os
import signal
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass
from pathlib import Path

import psutil

from app.core.exiftool import ExifTool
from app.core.files import CopyStopped, file_size
from app.core.settings import Settings
from app.jobs.pipeline import DISK_FULL, SOURCE_GONE, FileResult, is_disk_full, process_photo
from app.jobs.plan import Batch, CopyJob, PhotoJob, unwritable

# Bounds tools/measure.py per OS: macOS's allocator keeps freed memory resident, Windows' heap returns it.
BASE_BYTES, BYTES_PER_PIXEL = (120_000_000, 25) if sys.platform == "win32" else (320_000_000, 40)
RAM_SHARE = 0.6
CRASHED = "the worker process stopped unexpectedly, twice"
OUT_OF_SPACE = "The disk is full. Make some room, then start again: the photos already done are skipped."
Work = Callable[[PhotoJob, Settings, ExifTool], FileResult]


class BatchStopped(Exception):
    """Nothing more can be saved; the message tells the user why."""


def estimate_bytes(pixels: int) -> int:
    """Peak memory of one photo, known from the probe before decoding."""
    return BASE_BYTES + BYTES_PER_PIXEL * pixels


def admits(running: list[int], candidate: int, available: int) -> bool:
    """Whether a photo may start beside the running ones; with none running, any photo may (a big one runs alone)."""
    return not running or sum(running) + candidate <= RAM_SHARE * available


@dataclass(frozen=True)
class Progress:
    done: int
    total: int
    current: tuple[Path, ...]
    eta_s: float | None


def _available_ram() -> int:
    return psutil.virtual_memory().available


_session: ExifTool | None = None


def _init_worker() -> None:
    global _session
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl+C reaches the main process, which cancels cleanly
    threading.Thread(target=_end_with_app, name="end-with-app", daemon=True).start()
    me = psutil.Process()
    me.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS if sys.platform == "win32" else max(me.nice(), 10))
    _session = ExifTool()
    _session.start()
    atexit.register(_session.close)


def _end_with_app() -> None:
    """When the app is killed, its workers would otherwise wait for it, and keep their memory, until a restart."""
    app = multiprocessing.parent_process()
    if app:
        app.join()
        os._exit(1)


def _run(work: Work, job: PhotoJob, settings: Settings) -> FileResult:
    assert _session is not None
    return work(job, settings, _session)


def _copy(job: CopyJob, stopped: Callable[[], bool]) -> FileResult:
    size = file_size(job.src)
    if size is None:
        return FileResult(job.src, None, "failed", "copied", None, None, None, None, None, (job.reason, SOURCE_GONE))
    try:
        job.copy(stopped)
    except OSError as e:
        why = DISK_FULL if is_disk_full(e, job.dst) else str(e)
        return FileResult(job.src, None, "failed", "copied", None, size, None, None, None, (job.reason, why))
    return FileResult(job.src, job.dst, "done", "copied", None, size, size, None, None, (job.reason,))


def run_batch(batch: Batch, settings: Settings, on_progress: Callable[[Progress], None], cancel: threading.Event,
              available_ram: Callable[[], int] = _available_ram, cores: int | None = None,
              work: Work = process_photo,
              on_result: Callable[[FileResult], None] = lambda r: None) -> list[FileResult]:
    """Copies, then photos; on cancel, running photos finish and nothing new starts. Results in finishing order.

    `on_result` gets each file's result as it finishes, before the progress report that counts it. Raises
    `BatchStopped`, after the photos in progress, once nothing more can be saved.
    """
    results: list[FileResult] = []
    total = len(batch.copies) + len(batch.photos)
    pending = deque(batch.photos)
    running: dict[Future[FileResult], PhotoJob] = {}
    alone: set[Path] = set()  # photos whose worker crashed beside others: retried by themselves
    started = time.monotonic()
    finished_pixels = 0
    blocked: str | None = None  # why nothing more can be saved

    def report(copying: tuple[Path, ...] = ()) -> None:
        left = sum(j.probe.pixels for j in (*pending, *running.values()))
        rate = finished_pixels / (time.monotonic() - started) if finished_pixels else 0
        on_progress(Progress(len(results), total, (*copying, *(j.src for j in running.values())),
                             left / rate if rate else None))

    def finished(result: FileResult) -> None:
        nonlocal blocked
        results.append(result)
        on_result(result)
        if result.status == "failed" and SOURCE_GONE not in result.warnings:
            blocked = blocked or (OUT_OF_SPACE if DISK_FULL in result.warnings else unwritable(batch.out_root))

    for copy in batch.copies:
        if cancel.is_set():
            return results
        report((copy.src,))
        try:
            finished(_copy(copy, cancel.is_set))
        except CopyStopped:
            return results
        report()
        if blocked:
            raise BatchStopped(blocked)

    def more() -> bool:
        return bool(pending) and not cancel.is_set() and not blocked

    workers = max(1, (cores or os.cpu_count() or 2) - 1)
    pool = _pool(workers)
    try:
        while running or more():
            while more() and len(running) < workers:
                job = pending[0]
                solo = job.src in alone or any(j.src in alone for j in running.values())
                if (running and solo) or not admits([estimate_bytes(j.probe.pixels) for j in running.values()],
                                                    estimate_bytes(job.probe.pixels), available_ram()):
                    break
                running[_submit(pool, work, pending.popleft(), settings)] = job
                report()
            done, _ = wait(running, return_when=FIRST_COMPLETED)
            broken = any(isinstance(f.exception(), BrokenProcessPool) for f in done)
            if broken:  # every photo still running went down with the pool
                done = set(running)
                wait(done)
            for future in done:
                job = running.pop(future)
                error = future.exception()
                if error is None:
                    finished(future.result())
                    finished_pixels += job.probe.pixels
                elif isinstance(error, BrokenProcessPool) and job.src not in alone:
                    alone.add(job.src)
                    pending.appendleft(job)
                else:
                    reason = CRASHED if isinstance(error, BrokenProcessPool) else f"{type(error).__name__}: {error}"
                    finished(_failed(job, reason))
            if broken:
                pool.shutdown(wait=True, cancel_futures=True)
                pool = _pool(workers)
            report()
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    if blocked and not cancel.is_set():
        raise BatchStopped(blocked)
    return results


def _submit(pool: ProcessPoolExecutor, work: Work, job: PhotoJob, settings: Settings) -> Future[FileResult]:
    try:
        return pool.submit(_run, work, job, settings)
    except BrokenProcessPool as e:  # a worker was killed while it had nothing to do
        broken: Future[FileResult] = Future()
        broken.set_exception(e)
        return broken


def _failed(job: PhotoJob, reason: str) -> FileResult:
    return FileResult(job.src, None, "failed", "", None, file_size(job.src), None,
                      job.date.source if job.date else None, job.place.source.value if job.place else None, (reason,))


def _pool(workers: int) -> ProcessPoolExecutor:
    return ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn"), initializer=_init_worker)
