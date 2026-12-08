from pathlib import Path

import pytest

import app.jobs.plan as plan_module
from app.core.places import content_hash, empty_overrides
from app.core.settings import Settings
from app.jobs.plan import PlanError, plan_scan, resolve_shots, scan_inputs
from tests.test_plan import PLENTY, tree


def test_scan_once_plan_twice(et, tmp_path, fixtures_dir, monkeypatch):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg", "day/b.png": "formats/small.png"})
    calls = []
    real = plan_module.probe_many
    monkeypatch.setattr(plan_module, "probe_many", lambda et_, paths: calls.append(paths) or real(et_, paths))
    scan = scan_inputs([root], None, et)

    goa, pune = empty_overrides(), empty_overrides()
    goa["place"].session, pune["place"].session = "Goa", "Pune"
    first = plan_scan(scan, Settings(), goa, et, tmp_path / "app", disk_free=lambda _p: PLENTY)
    second = plan_scan(scan, Settings(), pune, et, tmp_path / "app", disk_free=lambda _p: PLENTY)

    assert len(calls) == 1
    assert {j.place.text for j in first.photos} == {"Goa"}
    assert {j.place.text for j in second.photos} == {"Pune"}
    assert all("Pune" in j.stamp_lines for j in second.photos)


def test_given_digests_are_not_recomputed(et, tmp_path, fixtures_dir, monkeypatch):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg", "b.png": "formats/small.png"})
    scan = scan_inputs([root], None, et)
    digests = {p: content_hash(p) for p in scan.probes}
    overrides = empty_overrides()
    overrides["place"].photo[digests[root / "a.jpg"]] = "Lonavala"

    def boom(_path: Path) -> str:
        raise AssertionError("hashed again")

    monkeypatch.setattr(plan_module, "content_hash", boom)
    shots, _others = resolve_shots(scan, Settings(), overrides, et, tmp_path / "app", digests)
    assert {s.src.name: s.place.text if s.place else None for s in shots}["a.jpg"] == "Lonavala"


def test_scan_reports_progress(et, tmp_path, fixtures_dir, monkeypatch):
    root = tree(tmp_path, fixtures_dir, {f"p{i:03}.jpg": "formats/small.jpg" for i in range(450)})
    monkeypatch.setattr(plan_module, "probe_many", lambda _et, paths: [plan_module.Probe.from_tags(p, {})
                                                                         for p in paths])
    seen = []
    scan_inputs([root], None, et, lambda done, total: seen.append((done, total)))
    assert seen == [(200, 450), (400, 450), (450, 450)]


def test_out_root_change_needs_rescan(et, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "formats/small.jpg"})
    scan = scan_inputs([root], None, et)
    moved = Settings(out_root=tmp_path / "elsewhere")
    with pytest.raises(PlanError, match="Scan again"):
        plan_scan(scan, moved, empty_overrides(), et, tmp_path / "app", disk_free=lambda _p: PLENTY)
    rescanned = scan_inputs([root], moved.out_root, et)
    batch = plan_scan(rescanned, moved, empty_overrides(), et, tmp_path / "app", disk_free=lambda _p: PLENTY)
    assert batch.out_root == (tmp_path / "elsewhere").resolve()
