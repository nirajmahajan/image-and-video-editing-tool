from __future__ import annotations

import threading
from fractions import Fraction
from pathlib import Path

import pytest

from app.video.auto import CRF_RANGE, TARGET_VMAF, find_crf, samples, vmaf_at
from app.video.graph import timeline
from app.video.model import Clip, Codec, TitleCard, VideoSettings
from app.video.probe import VideoInfo, probe
from app.video.render import render
from tests.video_fixtures import Videos


def fake(path: str, seconds: float) -> VideoInfo:
    return VideoInfo(Path(path), seconds, 1920, 1080, Fraction(30), 0, True, "h264", False, 1000)


def test_long_videos_are_sampled_in_four_spread_pieces() -> None:
    info = fake("long.mp4", 60.0)
    tl = timeline([TitleCard("Hi"), Clip(info.path)], {info.path: info}, VideoSettings())
    assert [(s.start, s.frames, s.fade_in) for s in samples(tl).segments] == [
        (6.0, 90, 0), (21.0, 90, 0), (36.0, 90, 0), (51.0, 90, 0)]


def test_short_videos_are_their_own_sample() -> None:
    a, b = fake("a.mp4", 5.0), fake("b.mp4", 0.4)
    tl = timeline([Clip(a.path, 1.0), TitleCard("Hi"), Clip(b.path)], {a.path: a, b.path: b}, VideoSettings())
    assert [(s.info and s.info.path.name, s.start, s.frames) for s in samples(tl).segments] == [
        ("a.mp4", 1.0, 120), ("b.mp4", 0.0, 12)]


@pytest.mark.slow
def test_auto_picks_the_highest_crf_meeting_vmaf_95(videos: Videos, tmp_path: Path) -> None:
    sampled = samples(timeline([Clip(videos.main, 0, 3)], {videos.main: probe(videos.main)}, VideoSettings()))
    cancel = threading.Event()
    crf, score = find_crf(sampled, Codec.H264, tmp_path, cancel, lambda f: None)
    low, high = CRF_RANGE[Codec.H264]
    assert low < crf < high  # the fixture is chosen to land inside the range
    assert score >= TARGET_VMAF
    assert vmaf_at(crf + 1, Codec.H264, tmp_path / "samples.nut", sampled, tmp_path, cancel) < TARGET_VMAF


@pytest.mark.slow
def test_auto_output_is_the_same_bytes_twice(videos: Videos, tmp_path: Path) -> None:
    def save(name: str) -> bytes:
        result = render([Clip(videos.main, 0, 3)], tmp_path / name, VideoSettings(), lambda stage, f: None,
                        threading.Event())
        assert result.vmaf is not None and result.vmaf >= TARGET_VMAF
        return result.dst.read_bytes()

    assert save("a.mp4") == save("b.mp4")


@pytest.mark.slow
def test_auto_works_on_a_clip_shorter_than_a_sample(videos: Videos, tmp_path: Path) -> None:
    result = render([Clip(videos.main, 1.0, 1.5)], tmp_path / "out.mp4", VideoSettings(codec=Codec.HEVC),
                    lambda stage, f: None, threading.Event())
    low, high = CRF_RANGE[Codec.HEVC]
    assert low <= result.crf <= high and result.vmaf is not None
