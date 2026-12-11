from __future__ import annotations

import shutil
import subprocess
import threading
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.core.exiftool import ExifTool
from app.video.ffmpeg import ffmpeg_path
from app.video.graph import canvas_for, crop_box
from app.video.meta import shifted
from app.video.model import Cancelled, Clip, Codec, Crop, Item, RenderResult, TitleCard, VideoError, VideoSettings
from app.video.probe import VideoInfo, frame_at, probe
from app.video.render import DAMAGED, HDR_AS_HEVC, output_size, render
from tests.video_fixtures import CREATION_DATE, Videos, frame, sound, streams

QUICK = VideoSettings(crf=18)
FRAME = 1 / 30


def save(items: list[Item], folder: Path, settings: VideoSettings = QUICK) -> RenderResult:
    return render(items, folder / "out.mp4", settings, lambda stage, f: None, threading.Event())


def at(path: Path, seconds: float, max_side: int = 4096) -> np.ndarray:
    return frame(*frame_at(path, seconds, max_side))


def colour(pixels: np.ndarray) -> np.ndarray:
    return pixels.reshape(-1, 3).mean(axis=0)


def rms(samples: np.ndarray) -> float:
    return float(np.sqrt(np.mean(samples ** 2)))


def length(path: Path, kind: str = "video") -> float:
    return float(streams(path)[kind]["duration"])


def fake(width: int, height: int, fps: int = 30, seconds: float = 10.0, hdr: bool = False) -> VideoInfo:
    return VideoInfo(Path("fake.mp4"), seconds, width, height, Fraction(fps), 0, True, "h264", hdr, 1000,
                     transfer="arib-std-b67" if hdr else "")


def test_trim_keeps_the_frames_between_start_and_end(videos: Videos, tmp_path: Path) -> None:
    out = save([Clip(videos.main, 2.0, 4.5)], tmp_path).dst
    assert length(out) == pytest.approx(2.5, abs=FRAME)
    assert int(streams(out)["video"]["nb_frames"]) == 75

    def bar(path: Path, seconds: float) -> np.ndarray:  # the leftmost colour bar, whose hue turns over time
        return colour(at(path, seconds, 320)[40:, :40])

    first = bar(out, 0)
    assert np.abs(first - bar(videos.main, 2.0)).max() <= 3
    assert np.abs(first - bar(videos.main, 1.5)).max() > 10
    assert np.abs(bar(out, 2.5 - FRAME) - bar(videos.main, 4.5 - FRAME)).max() <= 3


def test_crop_keeps_that_region(videos: Videos, tmp_path: Path) -> None:
    out = save([Clip(videos.main, 1.0, 2.0, Crop(100, 50, 640, 360))], tmp_path).dst
    assert (probe(out).width, probe(out).height) == (640, 360)
    assert np.abs(at(out, 0) - at(videos.main, 1.0)[50:410, 100:740]).mean() < 4
    # On a phone's portrait clip the crop is in the upright picture.
    out = render([Clip(videos.portrait, 1.0, 2.0, Crop(0, 640, 720, 640))], tmp_path / "portrait.mp4", QUICK,
                 lambda stage, f: None, threading.Event()).dst
    assert (probe(out).width, probe(out).height) == (720, 640)
    assert np.abs(at(out, 0) - at(videos.portrait, 1.0)[640:1280, 0:720]).mean() < 4


def test_join_same_size_scales_every_clip_into_one_frame(videos: Videos, tmp_path: Path) -> None:
    out = save([Clip(videos.main, 0, 1), Clip(videos.full_hd, 0, 1), Clip(videos.portrait, 0, 1)], tmp_path).dst
    video = streams(out)["video"]
    assert (video["width"], video["height"], video["r_frame_rate"], video["nb_frames"]) == (1920, 1080, "30/1", "90")
    assert np.abs(colour(at(out, 0.5)) - colour(at(videos.main, 0.5))).max() <= 3
    portrait = at(out, 2.5)
    assert portrait[:, :600].max() < 20 and portrait[:, -600:].max() < 20  # black bars beside the picture
    picture = portrait[:, 656:1264]  # 720x1280 scaled to 608x1080, centred
    assert np.abs(colour(picture) - colour(at(videos.portrait, 0.5))).max() <= 4


def test_join_keeping_sizes_centres_each_clip_unscaled(videos: Videos, tmp_path: Path) -> None:
    out = save([Clip(videos.main, 0, 1), Clip(videos.portrait, 0, 1)], tmp_path,
               VideoSettings(crf=18, same_size=False)).dst
    assert (probe(out).width, probe(out).height) == (1280, 1280)
    landscape = at(out, 0.5)
    assert landscape[:280].max() < 20 and landscape[1000:].max() < 20
    assert np.abs(landscape[280:1000] - at(videos.main, 0.5)).mean() < 4
    portrait = at(out, 1.5)
    assert portrait[:, :280].max() < 20 and portrait[:, 1000:].max() < 20
    assert np.abs(portrait[:, 280:1000] - at(videos.portrait, 0.5)).mean() < 4


def test_title_card_shows_between_clips_with_fades(videos: Videos, tmp_path: Path) -> None:
    items: list[Item] = [Clip(videos.main, 0, 2), TitleCard("Goa 2024", "Day one", 2.0), Clip(videos.full_hd, 0, 2)]
    out = save(items, tmp_path, VideoSettings(crf=18, fade=0.5)).dst
    assert length(out) == pytest.approx(6.0, abs=FRAME)
    card = at(out, 3.0)
    assert np.median(card) < 30 and card.max() > 200  # light text on a dark card
    bright = at(out, 1.0).mean()
    assert at(out, 2 - FRAME).mean() < bright / 5  # the clip fades to black
    assert at(out, 2.0).max() < 30  # and the card fades in from black
    assert at(out, 4.0).mean() < at(out, 5.0).mean() / 5  # the next clip fades in
    assert rms(sound(out, 1.96, 0.03)) < rms(sound(out, 1.0, 0.03)) / 3  # with its sound


def test_join_with_a_silent_clip_keeps_audio_in_step(videos: Videos, tmp_path: Path) -> None:
    out = save([Clip(videos.main, 0, 2), Clip(videos.silent, 0, 2), Clip(videos.main, 2, 4)], tmp_path).dst
    assert length(out, "audio") == pytest.approx(length(out), abs=0.03)
    assert rms(sound(out, 0.1, 1.8)) > 0.05
    assert rms(sound(out, 2.1, 1.8)) < 0.001
    assert rms(sound(out, 4.1, 1.8)) > 0.05
    # The silence sits exactly where the silent clip does.
    assert rms(sound(out, 1.92, 0.05)) > 0.05 and rms(sound(out, 2.03, 0.05)) < 0.01
    assert rms(sound(out, 3.92, 0.05)) < 0.01 and rms(sound(out, 4.03, 0.05)) > 0.05


def test_metadata_dates_move_by_the_trim_start_and_gps_stays(videos: Videos, et: ExifTool, tmp_path: Path) -> None:
    result = save([Clip(videos.main, 2.0, 4.0)], tmp_path)
    tags = et.read(result.dst, "Keys:all", "QuickTime:CreateDate", "QuickTime:ModifyDate", "Track1:TrackCreateDate")
    assert tags["Keys:CreationDate"] == shifted(CREATION_DATE, 2) == "2024:05:01 10:20:32+05:30"
    assert tags["QuickTime:CreateDate"] == tags["QuickTime:ModifyDate"] == "2024:05:01 04:50:32"
    assert tags["Track1:TrackCreateDate"] == "2024:05:01 04:50:32"
    source = et.read(videos.main, "Keys:all")
    for tag in ("Keys:GPSCoordinates", "Keys:Make", "Keys:Model"):
        assert tags[tag] == source[tag]
    assert result.warnings == ()


def test_dates_shift_keeping_their_precision_and_time_zone() -> None:
    assert shifted("2024:12:31 23:59:59+05:30", 1.4) == "2025:01:01 00:00:00+05:30"
    assert shifted("2024:05:01 10:20:30.250Z", 0.5) == "2024:05:01 10:20:30.750Z"
    assert shifted("2024:05:01 10:20:30", 0.4) == "2024:05:01 10:20:30"
    assert shifted("0000:00:00 00:00:00", 3) is None
    assert shifted("iPhone 15", 3) is None


def test_rotated_clip_comes_out_upright_without_rotation_tag(videos: Videos, et: ExifTool, tmp_path: Path) -> None:
    out = save([Clip(videos.portrait, 0, 1)], tmp_path).dst
    video = streams(out)["video"]
    assert (video["width"], video["height"]) == (720, 1280)
    assert not any("rotation" in s for s in video.get("side_data_list", []))
    assert et.read(out, "Track1:MatrixStructure")["Track1:MatrixStructure"] == "1 0 0 0 1 0 0 0 1"
    assert np.abs(at(out, 0.5) - at(videos.portrait, 0.5)).mean() < 4


@pytest.mark.parametrize("crf", [None, 18])
def test_cancel_leaves_no_file(videos: Videos, tmp_path: Path, crf: int | None) -> None:
    cancel = threading.Event()
    with pytest.raises(Cancelled):
        render([Clip(videos.main), Clip(videos.full_hd)], tmp_path / "out.mp4", VideoSettings(crf=crf),
               lambda stage, f: cancel.set(), cancel)
    assert list(tmp_path.iterdir()) == []


def test_mixing_hdr_and_normal_clips_is_refused_plainly(videos: Videos, tmp_path: Path) -> None:
    items: list[Item] = [Clip(videos.main, 0, 1), Clip(videos.hlg)]
    with pytest.raises(VideoError, match="^Joining HDR and normal videos is not supported yet"):
        save(items, tmp_path)
    with pytest.raises(VideoError, match="^Joining HDR and normal videos"):
        output_size(items, QUICK)
    assert list(tmp_path.iterdir()) == []


def test_hdr_clip_stays_hdr_as_10_bit_hevc(videos: Videos, tmp_path: Path) -> None:
    result = save([Clip(videos.hlg, 0, 1)], tmp_path, VideoSettings(codec=Codec.H264, crf=24))
    video = streams(result.dst)["video"]
    assert (video["codec_name"], video["pix_fmt"], video["codec_tag_string"]) == ("hevc", "yuv420p10le", "hvc1")
    assert (video["color_transfer"], video["color_primaries"], video["color_space"]) == (
        "arib-std-b67", "bt2020", "bt2020nc")
    assert result.warnings == (HDR_AS_HEVC,)


def test_joined_frame_takes_the_shape_of_most_of_the_video() -> None:
    wide, tall = fake(1920, 1080, seconds=8), fake(1080, 1920, seconds=6)
    a, b, c = Clip(Path("a.mp4")), Clip(Path("b.mp4")), Clip(Path("c.mp4"))
    size = lambda clips: (lambda cv: (cv.width, cv.height))(canvas_for(clips, True))  # noqa: E731
    assert size([(a, wide), (b, tall), (c, fake(1280, 720, seconds=5))]) == (1920, 1080)
    assert size([(a, fake(1280, 720, seconds=3)), (b, tall)]) == (1080, 1920)
    assert size([(Clip(Path("a.mp4"), 0, 2), wide), (b, tall)]) == (1080, 1920)  # a trim counts what is kept
    assert size([(a, fake(1920, 1080, seconds=6)), (b, tall)]) == (1920, 1080)  # a tie goes to the first clip


def test_odd_sizes_round_to_even_frames(tmp_path: Path) -> None:
    assert canvas_for([(Clip(Path("a.mp4")), fake(853, 480))], True).width == 852
    assert crop_box(Clip(Path("a.mp4"), crop=Crop(1, 3, 101, 99)), fake(853, 480)) == Crop(0, 2, 100, 98)
    odd = tmp_path / "odd.mp4"
    subprocess.run([str(ffmpeg_path()), "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=853x480:r=25:d=1",
                    "-c:v", "libx264", "-pix_fmt", "yuv444p", str(odd)], check=True)
    out = render([Clip(odd), TitleCard("Odd")], tmp_path / "out.mp4", QUICK, lambda stage, f: None,
                 threading.Event()).dst
    assert (probe(out).width, probe(out).height) == (852, 480)


def test_variable_frame_rate_clip_keeps_its_trim_length(tmp_path: Path) -> None:
    vfr = tmp_path / "vfr.mp4"  # frames 1/30 s apart, then 1/10 s apart, as phones do when it gets dark
    subprocess.run([str(ffmpeg_path()), "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=4",
                    "-f", "lavfi", "-i", "sine=f=440:r=48000:d=4", "-vf", r"select=lt(n\,60)+not(mod(n\,3))",
                    "-fps_mode", "vfr", "-c:v", "libx264", "-c:a", "aac", str(vfr)], check=True)
    out = save([Clip(vfr, 0.5, 3.5)], tmp_path).dst
    assert length(out) == pytest.approx(3.0, abs=FRAME)
    assert length(out, "audio") == pytest.approx(3.0, abs=0.03)
    assert streams(out)["video"]["r_frame_rate"] == "30/1"


def test_awkward_file_names_work(videos: Videos, tmp_path: Path) -> None:
    folder = tmp_path / "Holi, 2024 [Mom's] गोवा"
    folder.mkdir()
    src = folder / "it's a clip, गोवा; 100%.mp4"
    shutil.copy(videos.main, src)
    result = render([Clip(src, 0, 1), TitleCard("गोवा"), Clip(src, 1, 2)], folder / "out, Mom's.mp4", QUICK,
                    lambda stage, f: None, threading.Event())
    assert length(result.dst) == pytest.approx(5.0, abs=FRAME)


def test_a_cut_short_video_is_saved_with_a_warning_and_its_metadata(videos: Videos, tmp_path: Path) -> None:
    whole = tmp_path / "whole.mp4"
    subprocess.run([str(ffmpeg_path()), "-v", "error", "-stream_loop", "4", "-i", str(videos.main), "-map_metadata",
                    "0", "-c", "copy", "-movflags", "+faststart", str(whole)], check=True)
    cut = tmp_path / "cut.mp4"
    cut.write_bytes(whole.read_bytes()[: whole.stat().st_size * 6 // 10])
    result = save([Clip(cut)], tmp_path, VideoSettings())
    assert length(result.dst) == pytest.approx(30, abs=0.3)
    assert DAMAGED.format("out.mp4") in result.warnings
    assert not [w for w in result.warnings if "couldn't be copied" in w]


@pytest.mark.parametrize("name", ["100%f.mp4", "%d shots %03d.mp4"])
def test_metadata_is_kept_whatever_the_video_is_called(videos: Videos, tmp_path: Path, et: ExifTool,
                                                       name: str) -> None:
    src = Path(shutil.copy(videos.main, tmp_path / name))
    result = save([Clip(src)], tmp_path)
    assert result.warnings == ()
    assert et.read(result.dst, "Keys:CreationDate")["Keys:CreationDate"] == CREATION_DATE


def test_a_picture_is_not_a_video(tmp_path: Path) -> None:
    for name in ("a.jpg", "a.png", "a.mp4"):
        Image.new("RGB", (64, 48)).save(tmp_path / name, "PNG" if name.endswith("png") else "JPEG")
        with pytest.raises(VideoError, match="is a picture"):
            probe(tmp_path / name)


def test_a_title_card_with_tabs_and_line_breaks(videos: Videos, tmp_path: Path) -> None:
    result = save([TitleCard("One\tTwo\nThree", "a\r\nb", 1.0), Clip(videos.silent, 0, 1)], tmp_path)
    assert length(result.dst) == pytest.approx(2, abs=FRAME)
