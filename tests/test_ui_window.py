import threading
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QDropEvent

import app.jobs.plan as plan_module
from app.core import thumbs
from app.core.places import PlaceSource
from app.core.thumbs import ThumbCache
from app.ui.window import space_text
from app.ui.workers import ThumbLoader
from tests.conftest import settled, wait_until
from tests.test_plan import tree


@pytest.fixture
def root(tmp_path, fixtures_dir) -> Path:
    return tree(tmp_path, fixtures_dir, {
        "trip/pune.jpg": "metadata/gps_city.jpg", "trip/near.jpg": "formats/small.jpg",
        "trip/sea.jpg": "metadata/gps_ocean.jpg", "home/plain.png": "formats/small.png"})


def slow_probes(monkeypatch, seconds: float) -> None:
    real = plan_module.probe_many
    monkeypatch.setattr(plan_module, "PROBE_CHUNK", 1)
    monkeypatch.setattr(plan_module, "probe_many", lambda et, paths: (time.sleep(seconds), real(et, paths))[1])


def test_starts_empty(window):
    assert window.centre.currentIndex() == 0
    assert not window.start.isEnabled()
    assert window.status.text() == "Add photos to begin."
    assert window.sources.out_label.text() == "Chosen after adding photos"


def test_videos_tab_switches_workspace_and_hides_the_photo_preset(window):
    assert window.photos_tab.isChecked() and window.videos is None
    window.videos_tab.click()
    assert window.workspaces.currentWidget() is window.videos and window.videos_tab.isChecked()
    assert not window.photos_tab.isChecked() and window.preset.isHidden()
    window.photos_tab.click()
    assert window.workspaces.currentIndex() == 0 and not window.preset.isHidden()


def test_videos_opened_with_the_app_go_to_videos_and_the_rest_to_photos(window, root, videos):
    window.open_paths([videos.main, root])
    assert window.workspaces.currentWidget() is window.videos
    assert [c.src for c in window.videos.clips()] == [videos.main]
    wait_until(lambda: settled(window))
    assert window.inputs == [root.resolve()]


def test_add_folder_scans_and_shows_count(window, root):
    window.add_inputs([root])
    wait_until(lambda: settled(window))
    assert window.centre.currentIndex() == 1
    assert window.photos.count_label.text() == "4 photos" and window.status.text() == "4 photos"
    assert window.start.isEnabled()
    assert window.no_place.text() == "3 without place"
    assert window.no_date.text() == "2 without date"
    assert [(g.folder, g.photos, g.picked) for g in window.snap.sources] == [(root, 4, False)]


def test_default_out_root_label(window, root):
    window.add_inputs([root])
    wait_until(lambda: settled(window))
    out = root.parent / "in (processed)"
    assert window.sources.out_label.text() == "in (processed)"
    assert window.sources.out_parent.text().startswith("in ")
    assert window.sources.out_label.toolTip() == str(out)


def test_drop_urls_adds_inputs(window, root):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(root / "trip" / n)) for n in ("pune.jpg", "sea.jpg")])
    drop = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                      Qt.KeyboardModifier.NoModifier)
    window.dropEvent(drop)
    wait_until(lambda: settled(window))
    assert [(g.folder, g.photos, g.picked) for g in window.snap.sources] == [(root / "trip", 2, True)]


def test_remove_input_rescans(window, root):
    window.add_inputs([root / "trip", root / "home"])
    wait_until(lambda: settled(window))
    assert len(window.snap.photos) == 4
    window.sources.remove_requested.emit([root / "home"])
    wait_until(lambda: settled(window))
    assert len(window.snap.photos) == 3 and window.inputs == [root / "trip"]


def test_missing_folder_is_reported_and_inputs_kept(window, root, tmp_path):
    window.add_inputs([root / "trip"])
    wait_until(lambda: settled(window))
    window.add_inputs([tmp_path / "gone"])
    wait_until(lambda: settled(window))
    assert window.status.text().startswith("Not found:")
    assert window.inputs == [root / "trip"] and len(window.snap.photos) == 3


def test_scan_runs_off_the_ui_thread(window, root, monkeypatch):
    slow_probes(monkeypatch, 0.5)
    ticks, seen = [], set()
    timer = QTimer()
    timer.timeout.connect(lambda: (ticks.append(time.monotonic()), seen.add(window.status.text())))
    timer.start(50)
    started = time.monotonic()
    window.add_inputs([root])
    wait_until(lambda: settled(window))
    timer.stop()
    took = time.monotonic() - started
    assert took >= 2.0
    assert len(ticks) >= took / 0.05 * 0.6
    assert max(b - a for a, b in zip(ticks, ticks[1:], strict=False)) < 0.5  # one probe
    assert {"Reading 1 of 4…", "Reading 3 of 4…"} <= seen


def test_edits_during_scan_apply_after_it(window, root, monkeypatch):
    slow_probes(monkeypatch, 0.3)
    window.add_inputs([root / "trip"])
    window.worker.submit(lambda s: s.set_value("place", "session", "Goa"))
    window.add_inputs([root / "home"])
    wait_until(lambda: settled(window))
    assert window.inputs == [root / "trip", root / "home"]
    assert {(p.src.name, p.place.text, p.place.source) for p in window.snap.photos} == {
        (n, "Goa", PlaceSource.SESSION) for n in ("pune.jpg", "near.jpg", "sea.jpg", "plain.png")}


def test_stale_snapshot_is_ignored(window, root):
    window.add_inputs([root / "trip"])
    wait_until(lambda: settled(window))
    current = window.snap
    window.worker.submit(lambda s: None)
    window.show_snapshot(current, window.worker.submitted - 1)
    assert window.snap is current and window.snap.version == current.version
    wait_until(lambda: window.worker.submitted == window.worker._ran)


def test_space_text():
    assert space_text(3 << 30, 200 << 30) == ("About 3.0\u00a0GB needed  ·  200.0\u00a0GB free", False)
    assert space_text(5 << 20, 1 << 20) == ("Not enough space: about 5\u00a0MB needed, 1\u00a0MB free", True)
    assert space_text(None, None) == ("", False)


def test_thumb_loader_newest_request_first(qapp, fixtures_dir, tmp_path, monkeypatch):
    names = ["orientation/landscape_o1.jpg", "orientation/landscape_o3.jpg", "orientation/landscape_o6.jpg"]
    a, b, c = (fixtures_dir / n for n in names)
    gate, real = threading.Event(), thumbs.thumbnail
    monkeypatch.setattr("app.ui.workers.thumbnail", lambda p: (gate.wait(5), real(p))[1])
    loader = ThumbLoader(ThumbCache(tmp_path / "thumbs"), threads=1)
    order = []
    loader.ready.connect(lambda path, image: order.append((path, image.isNull())))
    try:
        loader.request([a, b])
        time.sleep(0.2)  # the thread has taken a and waits on the gate
        loader.request([c])
        gate.set()
        wait_until(lambda: len(order) == 3)
        assert order == [(a, False), (c, False), (b, False)]
        loader.request([fixtures_dir / "formats/video.mov"])
        wait_until(lambda: len(order) == 4)
        assert order[3] == (fixtures_dir / "formats/video.mov", True)
    finally:
        loader.stop()
