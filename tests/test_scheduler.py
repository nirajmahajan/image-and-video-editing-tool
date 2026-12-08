import os
import sys
import threading
import time
from pathlib import Path

import psutil
from PIL import Image

from app.core.fingerprint import Origin
from app.core.probe import Probe
from app.core.settings import Settings
from app.jobs.pipeline import SOURCE_GONE, FileResult, process_photo
from app.jobs.plan import Batch, CopyJob, PhotoJob, plan_batch
from app.jobs.scheduler import CRASHED, RAM_SHARE, admits, estimate_bytes, run_batch
from tests.test_pipeline import owner_overrides
from tests.test_plan import PLENTY, tree

GB = 1 << 30


def photo(tmp_path: Path, name: str, megapixels: float) -> PhotoJob:
    src = tmp_path / name
    src.touch()
    w = round((megapixels * 1e6 * 4 / 3) ** 0.5)
    probe = Probe.from_tags(src, {"Composite:ImageSize": f"{w}x{round(w * 3 / 4)}"})
    return PhotoJob(src, tmp_path / "out" / name, probe, (src,), None, None, None, (), Origin.NEW)


def batch_of(jobs, copies=()) -> Batch:
    return Batch(tuple(jobs), tuple(copies), (), jobs[0].src.parent / "out", 0, PLENTY)


def sleepy(job, settings, et) -> FileResult:
    time.sleep(0.3)
    return FileResult(job.src, job.dst, "done", "auto", 1.0, 0, 0, None, None, ())


def niceness(job, settings, et) -> FileResult:
    return FileResult(job.src, job.dst, "done", "auto", 1.0, 0, 0, None, None, (str(psutil.Process().nice()),))


def crashes_on_bomb(job, settings, et) -> FileResult:
    if job.src.name == "bomb.jpg":
        os._exit(1)
    return sleepy(job, settings, et)


def run(batch, available=lambda: 16 * GB, cores=5, work=sleepy, cancel_when=None):
    snapshots = []
    cancel = threading.Event()

    def on_progress(p):
        snapshots.append(p)
        if cancel_when and cancel_when(p):
            cancel.set()

    results = run_batch(batch, Settings(), on_progress, cancel, available, cores, work)
    return results, snapshots


def running_bytes(p, jobs) -> int:
    by_src = {j.src: j for j in jobs}
    return sum(estimate_bytes(by_src[s].probe.pixels) for s in p.current)


def test_budget_respected(tmp_path):
    jobs = [photo(tmp_path, f"{i}.jpg", mp) for i, mp in enumerate([12, 24, 45, 12, 12, 24, 12, 45, 12])]
    results, snapshots = run(batch_of(jobs), available=lambda: 8 * GB)
    assert sorted(r.src for r in results) == sorted(j.src for j in jobs)
    assert max(len(p.current) for p in snapshots) > 1
    for p in snapshots:
        assert len(p.current) == 1 or running_bytes(p, jobs) <= RAM_SHARE * 8 * GB


def test_big_photo_runs_alone(tmp_path):
    jobs = [photo(tmp_path, "a.jpg", 2), photo(tmp_path, "big.jpg", 108), photo(tmp_path, "b.jpg", 2)]
    assert estimate_bytes(jobs[1].probe.pixels) > RAM_SHARE * 4 * GB
    results, snapshots = run(batch_of(jobs), available=lambda: 4 * GB)
    assert len(results) == 3
    assert all(p.current == (jobs[1].src,) for p in snapshots if jobs[1].src in p.current)


def test_backs_off_when_ram_drops(tmp_path):
    assert admits([estimate_bytes(12_000_000)], estimate_bytes(12_000_000), 16 * GB)
    assert not admits([estimate_bytes(12_000_000)], estimate_bytes(12_000_000), 1 * GB)
    assert admits([], estimate_bytes(200_000_000), 1 * GB)

    jobs = [photo(tmp_path, f"{i}.jpg", 12) for i in range(8)]
    seen = {"done": 0}

    def available() -> int:
        return 16 * GB if seen["done"] == 0 else 1 * GB

    def note(p):
        seen["done"] = p.done
        return False

    results, snapshots = run(batch_of(jobs), available=available, cancel_when=note)
    assert len(results) == 8
    assert max(len(p.current) for p in snapshots) > 1
    for before, after in zip(snapshots, snapshots[1:]):
        if after.done >= 1 and set(after.current) - set(before.current):
            assert len(after.current) == 1


def test_crashed_worker_retried_alone_then_failed(tmp_path):
    jobs = [photo(tmp_path, "a.jpg", 2), photo(tmp_path, "bomb.jpg", 2), photo(tmp_path, "b.jpg", 2)]
    results, _ = run(batch_of(jobs), cores=4, work=crashes_on_bomb)
    by_name = {r.src.name: r for r in results}
    assert set(by_name) == {"a.jpg", "bomb.jpg", "b.jpg"}
    assert (by_name["bomb.jpg"].status, by_name["bomb.jpg"].warnings) == ("failed", (CRASHED,))
    assert by_name["a.jpg"].status == by_name["b.jpg"].status == "done"


def test_workers_below_normal_priority(tmp_path):
    results, _ = run(batch_of([photo(tmp_path, "a.jpg", 2)]), cores=2, work=niceness)
    expected = psutil.BELOW_NORMAL_PRIORITY_CLASS if sys.platform == "win32" else max(psutil.Process().nice(), 10)
    assert results[0].warnings == (str(expected),)


def test_copies_run_first(tmp_path):
    (tmp_path / "clip.mov").write_bytes(b"video")
    copy = CopyJob(tmp_path / "clip.mov", tmp_path / "out" / "clip.mov", "video")
    results, snapshots = run(batch_of([photo(tmp_path, "a.jpg", 2)], [copy]), cores=2)
    assert (results[0].mode, results[0].warnings) == ("copied", ("video",))
    assert (tmp_path / "out" / "clip.mov").read_bytes() == b"video"
    assert snapshots[-1].done == snapshots[-1].total == 2


def test_copy_of_removed_file_fails_alone(tmp_path):
    copy = CopyJob(tmp_path / "clip.mov", tmp_path / "out" / "clip.mov", "video")
    results, _ = run(batch_of([photo(tmp_path, "a.jpg", 2)], [copy]), cores=2)
    gone = next(r for r in results if r.mode == "copied")
    assert (gone.status, gone.bytes_in, gone.warnings) == ("failed", None, ("video", SOURCE_GONE))
    assert next(r for r in results if r.mode != "copied").status == "done"


def no_part_files(folder: Path) -> bool:
    return not any(p.name.endswith(".part") for p in folder.rglob("*"))


def real_batch(et, tmp_path, root):
    return plan_batch([root], Settings(), owner_overrides(), et, tmp_path / "app", lambda _p: PLENTY)


def test_cancel_stops_cleanly(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {f"{i}.jpg": "formats/small.jpg" for i in range(4)})
    batch = real_batch(et, tmp_path, root)
    results, _ = run(batch, cores=2, work=process_photo, cancel_when=lambda p: p.done >= 1)
    assert 1 <= len(results) < 4 and all(r.status == "done" for r in results)
    assert no_part_files(batch.out_root)
    for r in results:
        with Image.open(r.dst) as im:
            im.load()


def test_resume_skips_finished(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg", "b.jpg": "formats/gray.jpg"})
    first = real_batch(et, tmp_path, root)
    results, _ = run(first, cores=3, work=process_photo)
    assert [r.status for r in results] == ["done", "done"]
    (first.out_root / "b.jpg").unlink()
    again = real_batch(et, tmp_path, root)
    assert [j.src.name for j in again.photos] == ["b.jpg"]
    assert [s.name for s, _ in again.skipped] == ["a.jpg"]


def test_on_result_per_file(tmp_path):
    (tmp_path / "clip.mov").write_bytes(b"video")
    copy = CopyJob(tmp_path / "clip.mov", tmp_path / "out" / "clip.mov", "video")
    jobs = [photo(tmp_path, f"{i}.jpg", 2) for i in range(3)]
    events: list[tuple[str, object]] = []
    run_batch(batch_of(jobs, [copy]), Settings(), lambda p: events.append(("progress", p.done)), threading.Event(),
              available_ram=lambda: 8 * GB, cores=2, work=sleepy,
              on_result=lambda r: events.append(("result", r.src.name)))
    results = [name for kind, name in events if kind == "result"]
    assert sorted(results) == ["0.jpg", "1.jpg", "2.jpg", "clip.mov"]
    for i, (kind, _name) in enumerate(events):
        if kind == "result":  # the next progress report counts it
            done_before = sum(k == "result" for k, _ in events[:i + 1])
            after = next(n for k, n in events[i + 1:] if k == "progress")
            assert after >= done_before
