"""`report.csv` in the output root: one row per file of the batch."""

from __future__ import annotations

import csv
import itertools
from collections.abc import Sequence
from pathlib import Path

from app.core.files import file_size
from app.jobs.pipeline import FileResult

COLUMNS = ("source", "output", "status", "mode", "distance", "bytes in", "bytes out", "date source", "place source",
           "warnings")


def write_report(results: Sequence[FileResult], skipped: Sequence[tuple[Path, str]], out_root: Path) -> Path:
    """Rows sorted by source; an earlier run's report is kept and this one is numbered after it."""
    rows = [(str(r.src), str(r.dst or ""), r.status, r.mode, "" if r.distance is None else f"{r.distance:g}",
             _number(r.bytes_in), _number(r.bytes_out), r.date_source or "", r.place_source or "",
             "; ".join(r.warnings)) for r in results]
    rows += [(str(src), "", "skipped", "", "", _number(file_size(src)), "", "", "", reason) for src, reason in skipped]
    out_root.mkdir(parents=True, exist_ok=True)
    path = next(p for n in itertools.count(1)
                if not (p := out_root / ("report.csv" if n == 1 else f"report ({n}).csv")).exists())
    # The byte-order mark makes Excel on Windows read the file as UTF-8, so non-Latin names survive.
    with path.open("w", encoding="utf-8-sig", errors="backslashreplace", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(COLUMNS)
        writer.writerows(sorted(rows, key=lambda row: row[0]))
    return path


def _number(n: int | None) -> int | str:
    return "" if n is None else n
