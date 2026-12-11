import shutil
import threading
import time
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from app.jobs.plan import default_out_root
from app.ui import player
from app.ui.player import FrameGrabber, Playback
from app.ui.videos import VIDEOS_FOLDER, VideosWorkspace, clock
from app.ui.workers import VideoWorker
from app.video.model import Clip, Crop, DiskFull, RenderResult, TitleCard, VideoError, VideoSettings
from app.video.probe import VideoInfo, probe
from tests.conftest import run_events, wait_until

SIZES = {"beach.mp4": (1280, 720), "phone.mov": (720, 1280), "broken.mp4": None}


def fake_probe(path: Path) -> VideoInfo:
    size = SIZES[path.name]
    if size is None:
        raise VideoError(f"{path.name} is not a video this app can read.")
    return VideoInfo(path=path, duration=6.0, width=size[0], height=size[1], fps=Fraction(30), rotation=0,
                     has_audio=True, codec="h264", hdr=False, size_bytes=12 << 20)


def grey_frame(path: Path, seconds: float, max_side: int) -> tuple[int, int, bytes]:
    return 32, 18, bytes([100]) * (32 * 18 * 3)


@pytest.fixture
def workspace(qapp, tmp_path):
    for name in SIZES:
        (tmp_path / name).write_bytes(b"x")
    ws = VideosWorkspace(VideoWorker(), FrameGrabber(grey_frame), FrameGrabber(grey_frame, newest_only=False),
                         fake_probe)
    ws.resize(1366, 714)
    yield ws
    ws.worker.wait()
    ws.shutdown()


def test_clock_reads_like_a_player():
    assert [clock(s) for s in (0, 7.44, 65.0, 3903.04)] == ["0:00.0", "0:07.4", "1:05.0", "1:05:03.0"]


def test_adding_videos_lists_them_with_length_and_size_and_skips_what_cannot_be_read(workspace, tmp_path):
    skipped = workspace.add_videos_from([tmp_path / "beach.mp4", tmp_path / "phone.mov", tmp_path / "broken.mp4"])
    assert skipped == ["broken.mp4 is not a video this app can read."]
    assert [c.src.name for c in workspace.clips()] == ["beach.mp4", "phone.mov"]
    rows = [workspace.list.itemWidget(workspace.list.item(i)) for i in range(workspace.list.count())]
    assert [r.detail.full_text for r in rows] == ["0:06 · 1280×720", "0:06 · 720×1280"]
    assert workspace.status.text() == "broken.mp4 is not a video this app can read."
    assert workspace.out_root == tmp_path.with_name(f"{tmp_path.name} (processed)")
    wait_until(lambda: {c.src for c in workspace.clips()} <= set(workspace.thumb_cache))
    assert all(not r.thumb.pixmap().isNull() for r in rows)


def test_trim_buttons_and_handles_set_start_and_end(workspace, tmp_path):
    workspace.add_videos_from([tmp_path / "beach.mp4"])
    workspace.seek(1.5)
    workspace.start_here.click()
    workspace.seek(4.0)
    workspace.end_here.click()
    assert workspace.items[0] == Clip(tmp_path / "beach.mp4", 1.5, 4.0)
    assert workspace.edits.text() == "Keeps 0:01.5 – 0:04.0"
    bar = workspace.trim
    bar.resize(600, bar.height())
    end_x, y = round(bar._x(4.0)), bar.height() // 2
    QTest.mousePress(bar, Qt.MouseButton.LeftButton, pos=QPoint(end_x, y))
    QTest.mouseMove(bar, QPoint(round(bar._x(6.0)) + 20, y))
    QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, pos=QPoint(round(bar._x(6.0)) + 20, y))
    assert workspace.items[0] == Clip(tmp_path / "beach.mp4", 1.5, None)  # dragged to the end: kept to the end


def test_crop_box_drag_sets_an_even_crop_in_video_pixels(workspace, tmp_path):
    workspace.add_videos_from([tmp_path / "beach.mp4"])
    workspace.view.resize(640, 400)
    workspace.crop_button.setChecked(True)
    pic = workspace.view.picture()
    start = QPoint(round(pic.left()) + 1, round(pic.top()) + 1)
    to = QPoint(round(pic.left() + pic.width() / 4), round(pic.top() + pic.height() / 4))
    QTest.mousePress(workspace.view, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(workspace.view, to)
    QTest.mouseRelease(workspace.view, Qt.MouseButton.LeftButton, pos=to)
    crop = workspace.items[0].crop
    assert crop is not None and all(v % 2 == 0 for v in (crop.x, crop.y, crop.w, crop.h))
    assert abs(crop.x - 320) <= 4 and abs(crop.y - 180) <= 4 and crop.x + crop.w == 1280 and crop.y + crop.h == 720
    assert workspace.edits.text() == f"Cropped to {crop.w}×{crop.h}"
    workspace.uncrop.click()
    assert workspace.items[0].crop is None


def test_a_crop_of_the_whole_picture_is_no_crop(workspace, tmp_path):
    workspace.add_videos_from([tmp_path / "beach.mp4"])
    workspace._cropped(Crop(0, 0, 1280, 720))
    assert workspace.items[0].crop is None


def test_title_card_goes_after_the_selected_clip_and_is_edited_there(workspace, tmp_path):
    workspace.add_videos_from([tmp_path / "beach.mp4", tmp_path / "phone.mov"])
    workspace.list.setCurrentRow(0)
    workspace.add_card.click()
    assert isinstance(workspace.items[1], TitleCard) and workspace.tools.currentIndex() == 1
    QTest.keyClicks(workspace.card_editor.title, "Day 2")
    workspace.card_editor.seconds.setValue(4.5)
    assert workspace.items[1] == TitleCard("Day 2", "", 4.5)
    assert workspace.list.itemWidget(workspace.list.item(1)).detail.full_text == "Title card · 4.5 s"
    workspace.card_editor.subtitle.setText("Mahabaleshwar")  # as dictation and screen readers fill a field
    assert workspace.items[1] == TitleCard("Day 2", "Mahabaleshwar", 4.5)
    workspace.list.setCurrentRow(0)
    workspace.list.setCurrentRow(1)  # showing the card again leaves it as it is
    assert workspace.items[1] == TitleCard("Day 2", "Mahabaleshwar", 4.5)


def test_moving_an_item_down_and_up(workspace, tmp_path):
    workspace.add_videos_from([tmp_path / "beach.mp4", tmp_path / "phone.mov"])
    first = workspace.list.itemWidget(workspace.list.item(0))
    assert not first.up.isEnabled() and first.down.isEnabled()
    first.down.click()
    assert [c.src.name for c in workspace.clips()] == ["phone.mov", "beach.mp4"] and workspace.current == 1


def test_join_or_separately_changes_what_start_makes(workspace, tmp_path):
    workspace.add_videos_from([tmp_path / "beach.mp4", tmp_path / "phone.mov"])
    workspace.list.setCurrentRow(0)
    workspace.insert_card(TitleCard("Day 2"))
    out = workspace.out_root
    assert workspace.jobs() == [(workspace.items, out / "beach and 1 more.mp4")]
    assert workspace.join_settings.isVisibleTo(workspace)
    workspace.save_as.group.button(1).click()
    assert workspace.jobs() == [([workspace.items[0]], out / "beach.mp4"), ([workspace.items[2]], out / "phone.mp4")]
    assert not workspace.join_settings.isVisibleTo(workspace)
    assert workspace.save_as_note.text() == "Each clip is saved as its own video; title cards are left out."


def test_a_single_clip_with_a_title_card_is_joined_to_it(workspace, tmp_path):
    workspace.add_videos_from([tmp_path / "beach.mp4"])
    assert not workspace.joining()
    workspace.insert_card(TitleCard("Our trip"))
    assert workspace.joining() and len(workspace.jobs()[0][0]) == 2


def test_quality_and_format_choose_the_crf(workspace):
    assert workspace.settings() == VideoSettings()
    workspace.quality.setCurrentIndex(2)
    workspace.codec.setCurrentIndex(1)
    workspace.same_size.setChecked(False)
    workspace.fades.setChecked(False)
    s = workspace.settings()
    assert (s.codec.value, s.crf, s.same_size, s.fade) == ("hevc", 26, False, 0.0)


def test_run_shows_progress_then_the_result_and_never_replaces_an_earlier_video(workspace, tmp_path):
    made: list[Path] = []
    release = threading.Event()

    def render(items, dst, settings, progress, cancel):
        progress("Finding the best quality", 0.25)
        release.wait(10)
        dst.write_bytes(b"v" * 100)
        made.append(dst)
        return RenderResult(dst, 23, 96.1, 1000, 100, 6.0, ())

    workspace.worker = VideoWorker(render)
    workspace.worker.progress.connect(workspace._show_progress)
    workspace.worker.finished.connect(workspace._show_finished)
    workspace.add_videos_from([tmp_path / "beach.mp4"])
    workspace.out_root.mkdir()
    (workspace.out_root / "beach.mp4").write_bytes(b"earlier")
    workspace.start_run()
    wait_until(lambda: workspace.run_bar.value() == 250)
    assert workspace.bottom.currentIndex() == 1 and workspace.run_stage.text() == "Finding the best quality…"
    assert not workspace.add_videos.isEnabled() and not workspace.start.isEnabled()
    release.set()
    wait_until(lambda: workspace.last_run is not None)
    assert made == [workspace.out_root / "beach (2).mp4"]
    assert (workspace.out_root / "beach.mp4").read_bytes() == b"earlier"
    assert workspace.bottom.currentIndex() == 0 and workspace.add_videos.isEnabled()
    assert workspace.last_run.errors == () and not workspace.last_run.stopped


def test_a_failed_video_is_reported_with_its_name(workspace, tmp_path):
    def render(items, dst, settings, progress, cancel):
        raise VideoError("the file ends early")

    workspace.worker = VideoWorker(render)
    workspace.worker.finished.connect(workspace._show_finished)
    workspace.add_videos_from([tmp_path / "beach.mp4"])
    workspace.start_run()
    wait_until(lambda: workspace.last_run is not None)
    assert workspace.last_run.errors == ("beach.mp4: the file ends early",) and workspace.last_run.results == ()


def test_one_failed_video_does_not_stop_the_others(workspace, tmp_path):
    def render(items, dst, settings, progress, cancel):
        if items[0].src.name == "beach.mp4":
            raise VideoError("the file ends early")
        return RenderResult(dst, 20, None, 10, 5, 6.0, ())

    workspace.worker = VideoWorker(render)
    workspace.worker.finished.connect(workspace._show_finished)
    workspace.add_videos_from([tmp_path / "beach.mp4", tmp_path / "phone.mov"])
    workspace.save_as.group.button(1).click()
    workspace.start_run()
    wait_until(lambda: workspace.last_run is not None)
    assert workspace.last_run.errors == ("beach.mp4: the file ends early",)
    assert [r.dst.name for r in workspace.last_run.results] == ["phone.mp4"]


def test_an_unplugged_drive_stops_the_run(workspace, tmp_path):
    made = []

    def render(items, dst, settings, progress, cancel):
        made.append(dst)
        shutil.rmtree(workspace.out_root)
        workspace.out_root.write_text("no longer a folder")
        raise VideoError("input/output error")

    workspace.worker = VideoWorker(render)
    workspace.worker.finished.connect(workspace._show_finished)
    workspace.add_videos_from([tmp_path / "beach.mp4", tmp_path / "phone.mov"])
    workspace.save_as.group.button(1).click()
    workspace.start_run()
    wait_until(lambda: workspace.last_run is not None)
    assert len(made) == 1 and workspace.last_run.errors[0].startswith("Nothing can be saved in ")


def test_a_full_disk_stops_the_run(workspace, tmp_path):
    made = []

    def render(items, dst, settings, progress, cancel):
        made.append(dst)
        raise DiskFull("The disk is full.")

    workspace.worker = VideoWorker(render)
    workspace.worker.finished.connect(workspace._show_finished)
    workspace.add_videos_from([tmp_path / "beach.mp4", tmp_path / "phone.mov"])
    workspace.save_as.group.button(1).click()
    workspace.start_run()
    wait_until(lambda: workspace.last_run is not None)
    assert len(made) == 1 and workspace.last_run.errors == ("The disk is full.",)


def test_start_waits_while_photos_are_processed(workspace, tmp_path):
    workspace.add_videos_from([tmp_path / "beach.mp4"])
    workspace.set_blocked("Videos can be made once the photos are done.")
    assert not workspace.start.isEnabled() and workspace.status.text() == "Videos can be made once the photos are done."
    workspace.set_blocked(None)
    assert workspace.start.isEnabled()


def test_frame_grabber_keeps_every_thumbnail_but_scrubbing_only_the_newest(qapp):
    grabbing, gate = threading.Event(), threading.Event()

    def slow(path, seconds, max_side):
        grabbing.set()
        gate.wait(20)
        return grey_frame(path, seconds, max_side)

    for newest_only, expected in ((False, [0.0, 1.0, 2.0, 3.0]), (True, [0.0, 3.0])):
        got: list[float] = []
        grabber = FrameGrabber(slow, newest_only=newest_only)
        grabber.grabbed.connect(lambda _p, s, _i: got.append(s))
        gate.clear()
        grabbing.clear()
        for s in (0.0, 1.0, 2.0, 3.0):
            grabber.request(Path("a.mp4"), s)
            assert grabbing.wait(20)  # the first is being grabbed while the rest wait
        gate.set()
        wait_until(lambda: got and got[-1] == 3.0)
        grabber.stop()
        assert got == expected


def test_playback_plays_a_rotated_clip_upright_from_a_time_to_the_trim_end(qapp, videos):
    frames: list[tuple[int, int, float]] = []
    ended: list[bool] = []
    playback = Playback(max_side=320)
    playback.frame.connect(lambda image, at: frames.append((image.width(), image.height(), at)))
    playback.ended.connect(lambda: ended.append(True))
    playback.play(probe(videos.portrait), 1.0, 1.5)
    wait_until(lambda: ended)
    assert frames and {(w, h) for w, h, _ in frames} == {(180, 320)}
    assert frames[0][2] == 1.0 and 1.4 <= frames[-1][2] < 1.5
    wait_until(lambda: not playback.playing)  # the thread ends once the last frame is sent


class HandClock:
    """A sound clock the test moves itself."""

    def __init__(self) -> None:
        self.at: float | None = None
        self.closed = False

    def position(self) -> float | None:
        return self.at

    def close(self) -> None:
        self.closed = True


def test_the_picture_follows_the_sound_and_skips_frames_it_is_late_for(qapp, videos):
    clock = HandClock()
    frames: list[float] = []
    ended: list[bool] = []
    playback = Playback(max_side=160, sound=lambda *_: clock)
    playback.frame.connect(lambda _image, at: frames.append(at))
    playback.ended.connect(lambda: ended.append(True))
    playback.play(probe(videos.main), 1.0, 2.0)
    wait_until(lambda: frames)
    run_events(0.3)
    assert frames == [1.0]  # the first frame shows at once; the next waits for the sound
    clock.at = 1.5
    wait_until(lambda: frames[-1] == 1.5)
    assert max(frames) == 1.5 and len(frames) < 6  # most frames already past were skipped
    clock.at = 1.95
    wait_until(lambda: frames[-1] > 1.9)
    run_events(0.1)
    assert not ended and max(frames) <= 1.95  # the last frame lasts until the sound reaches the end
    clock.at = 2.0
    wait_until(lambda: ended)
    assert frames[-1] > 1.95  # the picture ends on the last frame, even one skipped
    wait_until(lambda: clock.closed)


def test_pausing_does_not_wait_for_a_slow_sound_card_but_quitting_does(qapp, videos):
    released = threading.Event()

    class SlowToStop(HandClock):
        def close(self) -> None:
            released.wait(5)
            super().close()

    clock = SlowToStop()
    frames: list[float] = []
    playback = Playback(max_side=160, sound=lambda *_: clock)
    playback.frame.connect(lambda _image, at: frames.append(at))
    playback.play(probe(videos.main), 0.0, 6.0)
    wait_until(lambda: frames)
    began = time.monotonic()
    playback.stop()
    assert time.monotonic() - began < 0.5 and not playback.playing and not clock.closed
    released.set()
    playback.close()
    assert clock.closed


def sleep_until(condition) -> None:
    """Waits without Qt, whose wait keeps Python's lock from the sound's threads."""
    deadline = time.monotonic() + 20
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def test_sound_plays_the_kept_part_and_keeps_time_with_the_speakers(videos, speakers):
    sound = player.play_sound(videos.main, 1.0, 2.0)
    assert sound is not None and speakers[0].latency == 0.1  # at least 0.1 s queued, however little the card asks
    try:
        assert sound.position() is None  # the speakers have not started yet
        sleep_until(lambda: (sound.position() or 0) > 1.0)  # it holds at the start until the first sound comes
        before = time.monotonic(), sound.position()
        time.sleep(0.3)
        after = time.monotonic(), sound.position()
        assert abs((after[1] - before[1]) - (after[0] - before[0])) < 0.03
        sleep_until(lambda: sound.position() > 2.2)  # after the sound runs out, its clock goes on for the picture
    finally:
        sound.close()
    left = np.frombuffer(bytes(speakers[0].played), np.int16).reshape(-1, 2)[:, 0]
    loud = np.flatnonzero(np.abs(left) > 1000)
    assert abs((loud[-1] - loud[0]) / 48000 - 1.0) < 0.01  # the 440 Hz tone from 1.0 to 2.0 s, and nothing more


def test_without_speakers_the_picture_plays_alone(qapp, videos, monkeypatch, caplog):
    import sounddevice

    def no_device(**_):
        raise sounddevice.PortAudioError("Error querying device -1")

    monkeypatch.setattr("sounddevice.query_devices", no_device)
    assert player.play_sound(videos.main, 0.0, 1.0) is None
    assert "without sound" in caplog.text
    frames: list[float] = []
    ended: list[bool] = []
    playback = Playback(max_side=160)
    playback.frame.connect(lambda _image, at: frames.append(at))
    playback.ended.connect(lambda: ended.append(True))
    started = time.monotonic()
    playback.play(probe(videos.main), 0.0, 0.5)
    wait_until(lambda: ended)
    assert frames[0] == 0.0 and frames[-1] > 0.45 and time.monotonic() - started >= 0.5


def test_the_sound_library_loads():
    import sounddevice

    assert "PortAudio" in sounddevice.get_portaudio_version()[1]


def test_start_makes_the_joined_video_with_the_real_engine(qapp, videos, tmp_path):
    from app.video.probe import probe

    ws = VideosWorkspace(VideoWorker())
    try:
        ws.add_videos_from([videos.main, videos.portrait])
        ws.list.setCurrentRow(0)
        ws.insert_card(TitleCard("Day 2"))
        ws.list.setCurrentRow(0)
        ws._set_trim(start=1.0, end=3.0)
        ws.quality.setCurrentIndex(2)  # a set quality: Auto has its own tests
        ws.out_root = tmp_path / "out"
        ws.start_run()
        wait_until(lambda: ws.last_run is not None, timeout=120)
        run = ws.last_run
        assert run.errors == () and len(run.results) == 1
        made = probe(run.results[0].dst)
        assert run.results[0].dst.name == "main and 1 more.mp4"
        # 2 s of the landscape clip against 6 s of the portrait one: the frame is portrait
        assert (made.width, made.height) == (720, 1280) and abs(made.duration - (2.0 + 3.0 + 6.0)) < 0.1
    finally:
        ws.worker.wait()
        ws.shutdown()


def test_videos_on_a_memory_card_are_saved_in_the_home_folder(workspace, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr("app.jobs.plan.unwritable", lambda out: None if out.is_relative_to(tmp_path) else "denied")
    workspace.add_videos_from([tmp_path / "beach.mp4"])
    assert workspace.out_root.parent == tmp_path / "home" / VIDEOS_FOLDER


def test_videos_at_the_top_of_a_drive_are_saved_in_the_home_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert default_out_root(Path(tmp_path.anchor), VIDEOS_FOLDER, "Videos") == tmp_path / VIDEOS_FOLDER / (
        "Videos (processed)")


def test_a_folder_nothing_can_be_saved_in_says_so(workspace, tmp_path):
    workspace.add_videos_from([tmp_path / "beach.mp4"])
    (tmp_path / "file").write_text("x")
    workspace.out_root = tmp_path / "file" / "out"
    workspace.start_run()
    assert not workspace.worker.running
    assert workspace.status.text().startswith("Nothing can be saved in ")


def test_hidden_files_in_a_folder_of_videos_are_left_out(workspace, tmp_path):
    (tmp_path / "._beach.mp4").write_bytes(b"x")
    assert workspace.add_videos_from([tmp_path]) == ["broken.mp4 is not a video this app can read."]


def test_many_unreadable_videos_are_counted(workspace, tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "probe", lambda p: fake_probe(tmp_path / "broken.mp4"))
    workspace.add_videos_from([tmp_path / f"{i}.mp4" for i in range(40)])
    for i in range(40):
        (tmp_path / f"{i}.mp4").write_bytes(b"x")
    workspace.add_videos_from([tmp_path / f"{i}.mp4" for i in range(40)])
    assert workspace.status.text() == "broken.mp4 is not a video this app can read. " * 2 + "And 38 more like it."
