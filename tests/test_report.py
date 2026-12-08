import csv
from pathlib import Path

from app.jobs.pipeline import FileResult
from app.jobs.report import COLUMNS, write_report


def test_report_columns(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    for name in ("a.jpg", "b.mov", "c.jpg", "पुणे.jpg"):
        (src / name).write_bytes(b"x" * 10)
    out = tmp_path / "out"
    results = [
        FileResult(src / "पुणे.jpg", out / "पुणे.jpg", "done", "auto", 0.555265, 10, 7, "EXIF DateTimeOriginal",
                   "auto", ()),
        FileResult(src / "b.mov", out / "b.mov", "done", "copied", None, 10, 10, None, None, ("video",)),
        FileResult(src / "a.jpg", None, "failed", "", None, 10, None, None, None,
                   ("The file could not be read", "second")),
    ]
    path = write_report(results, [(src / "c.jpg", "already processed with these settings")], out)
    assert path == out / "report.csv"
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    assert tuple(rows[0]) == COLUMNS == ("source", "output", "status", "mode", "distance", "bytes in", "bytes out",
                                         "date source", "place source", "warnings")
    by_name = {Path(r[0]).name: dict(zip(COLUMNS, r, strict=True)) for r in rows[1:]}
    assert by_name["पुणे.jpg"]["distance"] == "0.555265" and by_name["पुणे.jpg"]["place source"] == "auto"
    assert by_name["b.mov"]["mode"] == "copied"
    assert by_name["a.jpg"]["warnings"] == "The file could not be read; second"
    skipped = by_name["c.jpg"]
    assert (skipped["status"], skipped["warnings"]) == ("skipped", "already processed with these settings")
    assert write_report(results, [], out) == out / "report (2).csv"
