"""Peak memory and time of the default run on large photos, each in a fresh process.

Fails when a photo's peak exceeds the scheduler's estimate, which is what keeps parallel photos within RAM on a
small PC. Run it after the tests, which download the samples. In GitHub Actions the numbers also go to the run's
annotations and summary.
"""

from __future__ import annotations

import os
import platform
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from multiprocessing import get_context
from pathlib import Path

import psutil

from app.core.exiftool import ExifTool
from app.core.places import empty_overrides
from app.core.settings import Settings
from app.jobs.pipeline import process_photo
from app.jobs.plan import MB, plan_batch
from app.jobs.scheduler import estimate_bytes

CACHE = Path(__file__).resolve().parent.parent / "tests" / ".cache"
SAMPLES = ("raw/nikon.nef", "raw/sony.arw", "raw/pixel.dng", "raw/ultrahdr_motion.jpg",
           "generated/*/photo/huge_108mp.jpg")


@dataclass(frozen=True)
class Measurement:
    name: str
    pixels: int
    seconds: float
    base: int
    peak: int
    status: str

    @property
    def estimate(self) -> int:
        return estimate_bytes(self.pixels)

    def line(self) -> str:
        return (f"{self.name}: {self.pixels / 1e6:.1f} MP, {self.seconds:.1f} s, peak {self.peak / MB:.0f} MB "
                f"(estimate {self.estimate / MB:.0f} MB), {(self.peak - self.base) / self.pixels:.1f} B/px above a "
                f"{self.base / MB:.0f} MB base, {self.status}")


def _peak_bytes() -> int:
    if sys.platform == "win32":
        return psutil.Process().memory_info().peak_wset
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024


def measure(path: Path, work: Path) -> Measurement:
    settings = Settings(out_root=work / "out")
    overrides = empty_overrides()
    overrides["owner"].session = "© RVM"  # a full three-line stamp, the heaviest the defaults draw
    with ExifTool() as et:
        job = plan_batch([path], settings, overrides, et, work / "app").photos[0]
        base = _peak_bytes()
        start = time.perf_counter()
        result = process_photo(job, settings, et)
        seconds = time.perf_counter() - start
    return Measurement(path.name, job.probe.pixels, seconds, base, _peak_bytes(), result.status)


def _newest(pattern: str) -> Path | None:
    return max(CACHE.glob(pattern), key=lambda p: p.stat().st_mtime, default=None)


def main() -> int:
    paths = {pattern: _newest(pattern) for pattern in SAMPLES}
    if missing := [pattern for pattern, path in paths.items() if path is None]:
        print(f"Missing samples {missing}: run the tests first.", file=sys.stderr)
        return 2
    machine = f"{platform.system()} {platform.machine()}, {os.cpu_count()} cores, " \
              f"{psutil.virtual_memory().total / (1 << 30):.0f} GB"
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, path in enumerate(paths.values()):
            with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as pool:
                results.append(pool.submit(measure, path, Path(tmp) / str(i)).result())

    print(machine)
    bad = [m for m in results if m.peak > m.estimate or m.status != "done"]
    for m in results:
        print(("OVER  " if m in bad else "ok    ") + m.line())
    if os.environ.get("GITHUB_ACTIONS") == "true":
        for m in results:
            print(f"::{'error' if m in bad else 'notice'} title=Memory and time on {machine}::{m.line()}")
        if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(summary, "a", encoding="utf-8") as f:
                f.write(f"### Memory and time on {machine}\n\n" + "".join(f"- {m.line()}\n" for m in results))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
