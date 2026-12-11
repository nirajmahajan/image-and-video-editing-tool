import csv
import dataclasses
from pathlib import Path

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from app.jobs.pipeline import RAW_PREVIEW_USED
from app.ui.dialogs import DoneDialog
from app.ui.settings_panel import QUALITIES
from app.workspace.prefs import PREFS_FILE
from app.workspace.run import RunSummary
from app.workspace.session import Session
from tests.conftest import settled, wait_until
from tests.test_plan import tree

RUN_TIMEOUT = 180


@pytest.fixture
def root(tmp_path, fixtures_dir) -> Path:
    return tree(tmp_path, fixtures_dir, {
        "trip/pune.jpg": "metadata/gps_city.jpg", "trip/sea.jpg": "metadata/gps_ocean.jpg",
        "trip/clip.mov": "pair/IMG_1.MOV", "home/plain.png": "formats/small.png", "home/b.jpg": "formats/small.jpg"})


class Answers:
    """Stands in for the window's dialogs and records what they were asked."""

    def __init__(self, window, monkeypatch, confirm=True, done=None) -> None:
        self.asked: list[str] = []
        self.done: list = []
        monkeypatch.setattr(window, "confirm", lambda title, text, ok: (self.asked.append(title), confirm)[1])
        monkeypatch.setattr(window, "done_answer", lambda summary, look: (self.done.append((summary, look)), done)[1])
        monkeypatch.setattr(window, "open_path", lambda path: self.asked.append(f"open {path}"))


def delete(path: Path) -> None:
    """Deletes a photo as a person would: Windows refuses while a thumbnail or the preview is still reading it."""
    def deleted() -> bool:
        try:
            path.unlink()
        except PermissionError:
            return False
        return True

    wait_until(deleted)


def loaded(window, root):
    window.add_inputs([root])
    wait_until(lambda: settled(window))
    return window


def finished(window, answers) -> tuple:
    wait_until(lambda: answers.done, RUN_TIMEOUT)
    return answers.done[0]


@pytest.mark.parametrize("index", range(len(QUALITIES)))
def test_every_quality_in_the_menu_works(window, tmp_path, fixtures_dir, monkeypatch, index):
    root = tree(tmp_path, fixtures_dir, {"a.jpg": "metadata/gps_city.jpg"})
    answers = Answers(loaded(window, root), monkeypatch)
    name, mode = QUALITIES[index]
    for i in (1, index):  # Auto is already chosen
        window.settings.quality.setCurrentIndex(i)
        window.settings.quality.activated.emit(i)
        wait_until(lambda: window.snap.settings.mode is QUALITIES[i][1])
    assert window.settings.quality.currentText() == name
    window.start.click()
    summary, _look = finished(window, answers)
    assert [(r.status, r.mode) for r in summary.results] == [("done", mode.value)]


def test_run_end_to_end_from_window(window, root, monkeypatch):
    answers = Answers(loaded(window, root), monkeypatch)
    counts, marks = [], []
    window.batches.progress.connect(lambda _p: (counts.append(window.run_count.text()),
                                                marks.append(dict(window.photos.run_states))))
    window.start.click()
    summary, look = finished(window, answers)
    photos = {p.src for p in window.snap.photos}
    assert counts and counts[-1].startswith(f"{summary.total} of {summary.total}")
    assert any("running" in m.values() for m in marks)
    assert window.photos.run_states == {src: "done" for src in photos}
    with summary.report.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == summary.total == len(photos) + 1  # the video is copied
    assert len(summary.processed) == sum(1 for r in rows if r["status"] == "done" and r["mode"] != "copied")
    assert [r.dst.exists() for r in summary.results] == [True] * summary.total
    assert look == 0 and not summary.stopped and summary.error is None
    assert window.bottom.currentIndex() == 0 and window.start.isEnabled()
    dialog = DoneDialog(window, summary, look)
    assert set(dialog.buttons_by_action) == {"report", "folder"}
    unsaved = DoneDialog(window, dataclasses.replace(summary, report=None), look)
    assert set(unsaved.buttons_by_action) == {"folder"} and unsaved.problems == ["The report could not be saved."]


def test_stop_finishes_running_and_reports_stopped(window, tmp_path, fixtures_dir, monkeypatch):
    root = tree(tmp_path, fixtures_dir, {f"p{i}.jpg": "photo/photo_24mp.jpg" for i in range(6)})
    answers = Answers(loaded(window, root), monkeypatch)
    window.batches.result.connect(lambda _r: window.stop.click() if window.stop.isEnabled() else None)
    window.start.click()
    summary, _ = finished(window, answers)
    assert summary.stopped and 0 < len(summary.results) < 6
    assert not list(summary.out_root.rglob("*.part"))
    assert "running" not in window.photos.run_states.values()
    assert window.start.isEnabled() and window.settings.lock.isHidden()


def test_file_removed_after_scan_fails_alone(window, root, monkeypatch):
    answers = Answers(loaded(window, root), monkeypatch)
    gone = root / "home" / "b.jpg"
    delete(gone)
    window.start.click()
    summary, look = finished(window, answers)
    assert [r.src for r in summary.failed] == [gone]
    assert window.photos.run_states[gone] == "failed"
    assert sum(1 for state in window.photos.run_states.values() if state == "done") == 3
    assert look == 1


def test_locked_while_running(window, root, monkeypatch):
    answers = Answers(loaded(window, root), monkeypatch)
    seen = []
    window.batches.progress.connect(lambda _p: seen.append(
        (window.settings.body.isEnabled(), window.sources.add_folder.isEnabled(), window.preset.isEnabled(),
         window.photos.selbar.isHidden(),
         window.bottom.currentIndex())))
    window.photos.grid.select([p.src for p in window.snap.photos][:1])
    window.start.click()
    finished(window, answers)
    assert seen and all(s == (False, False, False, True, 1) for s in seen)
    assert window.settings.body.isEnabled() and window.sources.add_folder.isEnabled() and window.preset.isEnabled()


def test_close_while_running_stops_cleanly(window, tmp_path, fixtures_dir, monkeypatch):
    root = tree(tmp_path, fixtures_dir, {f"p{i}.jpg": "photo/photo_24mp.jpg" for i in range(6)})
    answers = Answers(loaded(window, root), monkeypatch)
    window.batches.progress.connect(lambda _p: window.close() if not window.closing else None)
    window.start.click()
    wait_until(lambda: window.closed, RUN_TIMEOUT)
    assert answers.asked == ["Stop and quit?"] and answers.done == []
    assert not window.batches.running
    out = root.parent / "in (processed)"
    assert not list(out.rglob("*.part"))
    assert (tmp_path / "app" / PREFS_FILE).exists()  # the session saved as it closed


def test_short_of_space_asks(window, root, monkeypatch):
    real = Session.plan
    monkeypatch.setattr(Session, "plan", lambda self: dataclasses.replace(real(self), bytes_free=1))
    answers = Answers(loaded(window, root), monkeypatch, confirm=False)
    window.start.click()
    wait_until(lambda: answers.asked)
    wait_until(lambda: window.start.isEnabled())
    assert answers.asked == ["Not enough space?"] and not window.batches.running and answers.done == []
    assert window.settings.body.isEnabled()


def test_show_photos_filters_grid(window, root, monkeypatch):
    answers = Answers(loaded(window, root), monkeypatch, done="show")
    delete(root / "home" / "b.jpg")
    window.start.click()
    finished(window, answers)
    wait_until(lambda: window.photos.grid.isVisible() or True)
    assert window.photos.grid._order == [root / "home" / "b.jpg"]
    assert window.photos.count_label.text() == "1 of 4 photos" and not window.photos.show_all.isHidden()
    window.photos.show_all.click()
    assert len(window.photos.grid._order) == 4 and window.photos.show_all.isHidden()


def test_raw_preview_badge_after_run(window, tmp_path, raw, monkeypatch):
    root = (tmp_path / "in").resolve()
    root.mkdir()
    data = raw("pixel.dng").read_bytes()
    (root / "cut.dng").write_bytes(data[: int(len(data) * 0.6)])
    answers = Answers(loaded(window, root), monkeypatch)
    window.start.click()
    summary, look = finished(window, answers)
    assert RAW_PREVIEW_USED in summary.results[0].warnings and look == 1
    assert "raw preview" in window.photos.grid._badges[root / "cut.dng"]


def test_a_dialog_is_freed_once_answered(window, tmp_path):
    QTimer.singleShot(50, lambda: QApplication.activeModalWidget().buttons_by_action["folder"].click())
    assert DoneDialog(window, RunSummary((), 0, tmp_path, None, 1.0, False), 0).choice() == "folder"
    wait_until(lambda: not window.findChildren(DoneDialog))
