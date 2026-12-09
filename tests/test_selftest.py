import json

import pytest

from app import selftest


@pytest.mark.slow
def test_the_selftest_checks_every_part_from_source(qapp, tmp_path, monkeypatch):
    monkeypatch.delenv("IVET_UPDATE_SOURCE", raising=False)
    monkeypatch.setenv("IVET_APP_DIR", str(tmp_path / "unused"))
    out = tmp_path / "selftest.json"
    code = selftest.run(out)
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["errors"] == {} and code == 0
    assert report["installed_version"] is None and "update" not in report
    assert report["exiftool"].startswith("13.") and report["places"] == ["Pune, Maharashtra"]
    assert 0 < report["auto"]["bytes_out"] < report["auto"]["bytes_in"]
    assert report["video"] == {"size": [320, 240], "seconds": 1.0, "audio": True}
    assert report["sound"].startswith("PortAudio")
    assert (tmp_path / "selftest" / "window.png").stat().st_size > 10_000
    assert not (tmp_path / "unused").exists()  # its own app folder, not the user's
