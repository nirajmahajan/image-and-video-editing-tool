from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from app.video.model import VideoError
from app.video.probe import frame_at, probe
from tests.video_fixtures import Videos, frame


def test_probe_reads_size_after_rotation_audio_and_hdr(videos: Videos) -> None:
    main = probe(videos.main)
    assert (main.width, main.height, main.fps, main.rotation) == (1280, 720, Fraction(30), 0)
    assert (main.has_audio, main.hdr, main.codec) == (True, False, "h264")
    assert main.duration == pytest.approx(6.0, abs=0.05)
    assert main.size_bytes == videos.main.stat().st_size
    portrait = probe(videos.portrait)
    assert (portrait.width, portrait.height, portrait.rotation) == (720, 1280, 90)
    assert not probe(videos.silent).has_audio
    assert probe(videos.full_hd).fps == 25
    hlg = probe(videos.hlg)
    assert (hlg.hdr, hlg.codec, hlg.transfer) == (True, "hevc", "arib-std-b67")


def test_probe_refuses_a_file_that_is_not_a_video(tmp_path: Path) -> None:
    notes = tmp_path / "notes.mp4"
    notes.write_text("not a video")
    with pytest.raises(VideoError, match=r"^notes\.mp4 is not a video"):
        probe(notes)
    with pytest.raises(VideoError, match="gone.mp4"):
        probe(tmp_path / "gone.mp4")


def test_frame_at_is_upright_and_fits_the_longest_side(videos: Videos) -> None:
    w, h, data = frame_at(videos.portrait, 1.0, 640)
    assert (w, h, len(data)) == (360, 640, 360 * 640 * 3)
    stored = frame(*frame_at(videos.main, 1.0, 640))
    assert np.abs(frame(w, h, data) - np.rot90(stored, k=-1)).mean() < 3  # turned a quarter clockwise
    assert frame_at(videos.main, 1.0, 4000)[:2] == (1280, 720)  # never enlarged


def test_frame_at_past_the_end_shows_the_last_frame(videos: Videos) -> None:
    last = frame(*frame_at(videos.main, 6 - 1 / 30, 320))
    for seconds in (6.0, 9.0):
        assert np.abs(frame(*frame_at(videos.main, seconds, 320)) - last).mean() < 1
