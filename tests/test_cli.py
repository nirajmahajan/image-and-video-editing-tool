import csv
import hashlib
import shutil
from pathlib import Path

import pytest

from app.cli.main import EXIT_FAILED, EXIT_OK, EXIT_USAGE, main
from tests.conftest import PINS
from tests.test_plan import tree


@pytest.fixture(autouse=True)
def app_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("IVET_APP_DIR", str(tmp_path / "app"))


def process(*args) -> int:
    return main(["process", *map(str, args)])


def report_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.slow
def test_cli_end_to_end(tmp_path, fixtures_dir, raw, capsys):
    root = (tmp_path / "in").resolve()
    shutil.copytree(fixtures_dir, root)
    (root / "raws").mkdir()
    for name in PINS:
        shutil.copy2(raw(name), root / "raws" / name)
    code = process(root, "--resize", "long:2048")
    out = root.parent / "in (processed)"
    rows = report_rows(out / "report.csv")

    assert code == EXIT_FAILED
    assert {Path(r["source"]).name for r in rows if r["status"] == "failed"} == {"truncated.jpg"}
    inputs = {p for p in root.rglob("*") if p.is_file()} - {root / "metadata" / "sidecar" / "IMG_0001.xmp"}
    assert {Path(r["source"]) for r in rows} == inputs
    for r in rows:
        if r["status"] == "done":
            assert Path(r["output"]).is_file(), r
    assert [r for r in rows if "metadata:" in r["warnings"]] == []
    assert not any(p.name.endswith(".part") for p in out.rglob("*"))
    assert "Report: " in capsys.readouterr().out


@pytest.mark.parametrize("args", [(), ("--mode", "unchanged", "--frame", "none", "--owner", "")])
def test_cli_rerun_is_noop(tmp_path, fixtures_dir, args):
    root = tree(tmp_path, fixtures_dir, {
        "a.jpg": "metadata/gps_city.jpg", "b.heic": "formats/small.heic", "anim.gif": "formats/animated.gif",
        "pair/IMG_1.dng": "pair/IMG_1.dng", "pair/IMG_1.jpg": "pair/IMG_1.jpg", "pair/IMG_1.MOV": "pair/IMG_1.MOV",
    })
    out = root.parent / "in (processed)"
    assert process(root, *args) == EXIT_OK
    before = {p: sha(p) for p in out.rglob("*") if p.is_file()}
    assert process(root, *args) == EXIT_OK
    after = {p: sha(p) for p in out.rglob("*") if p.is_file()}
    assert set(after) - set(before) == {out / "report (2).csv"}
    assert all(after[p] == before[p] for p in before)
    assert {r["status"] for r in report_rows(out / "report (2).csv")} == {"skipped"}


def test_cli_place_for_folder(tmp_path, fixtures_dir, et):
    root = tree(tmp_path, fixtures_dir, {"trip/a.jpg": "formats/small.jpg", "home/b.jpg": "formats/small.jpg"})
    assert process(root, "--place-for", f"{root / 'trip'}=Goa") == EXIT_OK
    out = root.parent / "in (processed)"
    rows = {Path(r["source"]).name: r for r in report_rows(out / "report.csv")}
    assert (rows["a.jpg"]["place source"], rows["b.jpg"]["place source"]) == ("folder", "")
    assert et.read(out / "trip" / "a.jpg", "XMP-photoshop:City").get("XMP-photoshop:City") == "Goa"


@pytest.mark.parametrize("args", [("--mode", "manual:59"), ("--resize", "long:0"), ("--frame", "gold")])
def test_cli_rejects_bad_options(tmp_path, args):
    assert process(tmp_path, *args) == EXIT_USAGE


def test_cli_missing_input(tmp_path, capsys):
    assert process(tmp_path / "nowhere") == EXIT_USAGE
    assert "Not found" in capsys.readouterr().err
