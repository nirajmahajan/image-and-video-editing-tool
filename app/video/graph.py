"""Lays clips and title cards out on one frame size, frame rate and sound format, as an ffmpeg filter graph."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from app.video.cards import write_card
from app.video.model import Clip, Codec, Crop, Item, TitleCard, VideoError, VideoSettings
from app.video.probe import VideoInfo

MAX_FPS = Fraction(60)
AUDIO_RATE = 48000
AUDIO_FORMAT = f"aformat=sample_fmts=fltp:sample_rates={AUDIO_RATE}:channel_layouts=stereo"
HDR_MIX = ("Joining HDR and normal videos is not supported yet. "
           "Save the HDR videos on their own, or leave them out of the join.")
HDR_KINDS = "Joining HDR videos of different kinds (HLG and PQ) is not supported yet. Save them separately."
# Title text levels that look like paper white rather than full brightness on HDR screens.
HDR_WHITE = {"arib-std-b67": 191, "smpte2084": 148}
# ffprobe's colour space names as the scale filter spells them.
SCALE_MATRIX = {"bt709": "bt709", "smpte170m": "smpte170m", "bt470bg": "bt470", "fcc": "fcc",
                "smpte240m": "smpte240m", "bt2020nc": "bt2020", "bt2020c": "bt2020"}
HD_HEIGHT = 720  # untagged videos this tall are BT.709 by convention, smaller ones BT.601


def floor_even(v: float) -> int:
    return max(2, int(v) // 2 * 2)


def round_even(v: float) -> int:
    return max(2, round(v / 2) * 2)


@dataclass(frozen=True)
class Canvas:
    width: int
    height: int
    fps: Fraction
    hdr_transfer: str  # every clip's HDR transfer, or "" for normal video

    @property
    def pixel_format(self) -> str:
        return "yuv420p10le" if self.hdr_transfer else "yuv420p"

    @property
    def colours(self) -> str:
        """Tags every frame with the output's colours; the encoder takes them from the frames."""
        if self.hdr_transfer:
            return f"setparams=color_primaries=bt2020:color_trc={self.hdr_transfer}:colorspace=bt2020nc:range=tv"
        return "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"


@dataclass(frozen=True)
class Segment:
    """One item on the output's timeline, `frames` long at the canvas's frame rate."""

    item: Item
    info: VideoInfo | None  # None for a title card
    start: float  # where the kept part of a clip begins in its source
    frames: int
    fade_in: int = 0  # frames
    fade_out: int = 0


@dataclass(frozen=True)
class Timeline:
    canvas: Canvas
    segments: tuple[Segment, ...]
    has_audio: bool
    same_size: bool

    @property
    def frames(self) -> int:
        return sum(s.frames for s in self.segments)

    @property
    def seconds(self) -> float:
        return float(self.frames / self.canvas.fps)

    def clip_segments(self) -> list[Segment]:
        return [s for s in self.segments if s.info is not None]


def crop_box(clip: Clip, info: VideoInfo) -> Crop:
    """The kept region in upright pixels: the clip's crop kept inside the frame, every value even."""
    if clip.crop is None:
        return Crop(0, 0, floor_even(info.width), floor_even(info.height))
    c = clip.crop
    x = min(max(0, c.x), info.width - 2) // 2 * 2
    y = min(max(0, c.y), info.height - 2) // 2 * 2
    return Crop(x, y, floor_even(min(c.w, info.width - x)), floor_even(min(c.h, info.height - y)))


def kept_seconds(clip: Clip, info: VideoInfo) -> float:
    end = info.duration if clip.end is None else min(clip.end, info.duration)
    return max(0.0, end - max(0.0, clip.start))


def canvas_for(clips: Sequence[tuple[Clip, VideoInfo]], same_size: bool) -> Canvas:
    if not clips:
        raise VideoError("Add a video first.")
    hdr = {info.hdr for _, info in clips}
    if len(hdr) > 1:
        raise VideoError(HDR_MIX)
    transfers = {info.transfer for _, info in clips} if True in hdr else {""}
    if len(transfers) > 1:
        raise VideoError(HDR_KINDS)
    sizes = [(b.w, b.h) for b in (crop_box(c, i) for c, i in clips)]
    if same_size:
        # The frame takes the shape most of the video has, at the largest size that shape comes in.
        tall = sum(kept_seconds(c, i) for (c, i), (w, h) in zip(clips, sizes) if h > w)
        wide = sum(kept_seconds(c, i) for (c, i), (w, h) in zip(clips, sizes) if h <= w)
        portrait = tall > wide if tall != wide else sizes[0][1] > sizes[0][0]
        width, height = max((s for s in sizes if (s[1] > s[0]) == portrait), key=lambda s: s[0] * s[1])
    else:
        width, height = max(w for w, _ in sizes), max(h for _, h in sizes)
    return Canvas(width, height, min(max(info.fps for _, info in clips), MAX_FPS), transfers.pop())


def timeline(items: Sequence[Item], infos: Mapping[Path, VideoInfo], settings: VideoSettings) -> Timeline:
    """Raises VideoError when there is no clip, HDR and normal clips are mixed, or a trim keeps nothing."""
    canvas = canvas_for([(i, infos[i.src]) for i in items if isinstance(i, Clip)], settings.same_size)
    fps = canvas.fps

    def fade(frames: int) -> int:
        return min(round(settings.fade * fps), frames // 2) if settings.fade > 0 else 0

    segments = []
    for n, item in enumerate(items):
        if isinstance(item, TitleCard):
            frames = max(1, round(item.seconds * fps))
            segments.append(Segment(item, None, 0.0, frames, fade(frames), fade(frames)))
            continue
        info = infos[item.src]
        start = min(max(0.0, item.start), info.duration)
        if kept_seconds(item, info) <= 0:
            raise VideoError(f"The trim of {item.src.name} keeps nothing. Move its end after its start.")
        frames = max(1, round(kept_seconds(item, info) * fps))
        after_card = n > 0 and isinstance(items[n - 1], TitleCard)
        before_card = n + 1 < len(items) and isinstance(items[n + 1], TitleCard)
        segments.append(Segment(item, info, start, frames, fade(frames) if after_card else 0,
                                fade(frames) if before_card else 0))
    return Timeline(canvas, tuple(segments), any(s.info.has_audio for s in segments if s.info), settings.same_size)


def write_cards(tl: Timeline, folder: Path) -> dict[int, Path]:
    """Each title card as a PNG at the output's size, by segment index."""
    white = HDR_WHITE.get(tl.canvas.hdr_transfer, 255)
    paths = {}
    for n, seg in enumerate(tl.segments):
        if isinstance(seg.item, TitleCard):
            paths[n] = folder / f"card{n}.png"
            write_card(seg.item, tl.canvas.width, tl.canvas.height, paths[n], white)
    return paths


@dataclass(frozen=True)
class Graph:
    inputs: tuple[str, ...]  # ffmpeg input arguments; file paths only ever appear here
    filter: str
    video: str  # output pad labels
    audio: str | None
    first_clip_input: int


def _seconds(v: float | Fraction) -> str:
    return f"{float(v):.6f}"


def _fit(w: int, h: int, width: int, height: int) -> tuple[int, int]:
    if (w, h) == (width, height):
        return w, h
    scale = min(width / w, height / h)
    return min(width, round_even(w * scale)), min(height, round_even(h * scale))


def _video_fades(seg: Segment) -> list[str]:
    fades = [f"fade=t=in:s=0:n={seg.fade_in}"] if seg.fade_in else []
    return fades + ([f"fade=t=out:s={seg.frames - seg.fade_out}:n={seg.fade_out}"] if seg.fade_out else [])


def _clip_video(n: int, seg: Segment, tl: Timeline) -> str:
    assert isinstance(seg.item, Clip) and seg.info is not None
    info, c = seg.info, tl.canvas
    in_range = "pc" if info.full_range else "tv"
    colours = f"in_range={in_range}:out_range=tv"
    if not c.hdr_transfer:
        guess = "bt709" if min(info.width, info.height) >= HD_HEIGHT else "smpte170m"
        colours += f":in_color_matrix={SCALE_MATRIX.get(info.matrix or guess, 'bt709')}:out_color_matrix=bt709"
    # Square pixels, upright (ffmpeg turns rotated clips before the graph), in the output's colours.
    chain = [f"fps={c.fps}:start_time=0", f"scale={info.width}:{info.height}:{colours}"]
    box = crop_box(seg.item, info)
    if (box.w, box.h) != (info.width, info.height):
        chain.append(f"crop={box.w}:{box.h}:{box.x}:{box.y}")
    w, h = _fit(box.w, box.h, c.width, c.height) if tl.same_size else (box.w, box.h)
    if (w, h) != (box.w, box.h):
        chain.append(f"scale={w}:{h}:flags=lanczos")
    if (w, h) != (c.width, c.height):
        chain.append(f"pad={c.width}:{c.height}:{(c.width - w) // 4 * 2}:{(c.height - h) // 4 * 2}:color=black")
    chain += [f"format={c.pixel_format}", c.colours, "setsar=1", "tpad=stop=-1:stop_mode=clone",
              f"trim=end_frame={seg.frames}", *_video_fades(seg)]
    return f"[{n}:v:0]{','.join(chain)}[v{n}]"


def _card_video(n: int, seg: Segment, c: Canvas) -> str:
    matrix = "bt2020" if c.hdr_transfer else "bt709"
    chain = [f"scale={c.width}:{c.height}:out_color_matrix={matrix}:out_range=tv", f"format={c.pixel_format}",
             c.colours, "setsar=1", "tpad=stop=-1:stop_mode=clone", f"trim=end_frame={seg.frames}", *_video_fades(seg)]
    return f"[{n}:v:0]{','.join(chain)}[v{n}]"


def _audio(n: int, seg: Segment, fps: Fraction) -> str:
    end = [f"atrim=end_sample={round(seg.frames * AUDIO_RATE / fps)}"]
    if seg.fade_in:
        end.append(f"afade=t=in:ss=0:d={_seconds(seg.fade_in / fps)}")
    if seg.fade_out:
        end.append(f"afade=t=out:st={_seconds((seg.frames - seg.fade_out) / fps)}:d={_seconds(seg.fade_out / fps)}")
    if seg.info is not None and seg.info.has_audio:
        # Silence where the clip's sound starts late or ends early keeps it in step with the picture.
        source = f"[{n}:a:0]aresample={AUDIO_RATE}:async=1:first_pts=0,{AUDIO_FORMAT},apad"
    else:
        source = f"anullsrc=r={AUDIO_RATE}:cl=stereo,{AUDIO_FORMAT}"
    return f"{source},{','.join(end)}[a{n}]"


def build(tl: Timeline, cards: Mapping[int, Path], audio: bool) -> Graph:
    """The inputs and filter graph that make the timeline; `cards` are the title cards' PNGs by segment index."""
    inputs: list[str] = []
    chains: list[str] = []
    fps = tl.canvas.fps
    for n, seg in enumerate(tl.segments):
        seconds = _seconds(seg.frames / fps)
        if isinstance(seg.item, TitleCard):
            inputs += ["-loop", "1", "-framerate", str(fps), "-t", seconds, "-i", str(cards[n])]
            chains.append(_card_video(n, seg, tl.canvas))
        else:
            if seg.start > 0:
                inputs += ["-ss", _seconds(seg.start)]
            inputs += ["-t", seconds, "-i", str(seg.item.src)]
            chains.append(_clip_video(n, seg, tl))
        if audio:
            chains.append(_audio(n, seg, fps))
    count = len(tl.segments)
    if count == 1:
        video, sound = "[v0]", "[a0]" if audio else None
    else:
        pads = "".join(f"[v{n}]" + (f"[a{n}]" if audio else "") for n in range(count))
        chains.append(f"{pads}concat=n={count}:v=1:a={int(audio)}[v]" + ("[a]" if audio else ""))
        video, sound = "[v]", "[a]" if audio else None
    first = next(n for n, s in enumerate(tl.segments) if s.info is not None)
    return Graph(tuple(inputs), ";".join(chains), video, sound, first)


def video_codec_args(codec: Codec, crf: int, canvas: Canvas) -> list[str]:
    """Encoder options for the canvas; HDR canvases need HEVC, which the caller picks."""
    if codec is Codec.H264:
        encoder = ["-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-tag:v", "avc1"]
    else:  # hvc1: the tag Apple's players need
        encoder = ["-c:v", "libx265", "-preset", "medium", "-crf", str(crf), "-tag:v", "hvc1",
                   "-x265-params", "log-level=error"]
    return [*encoder, "-pix_fmt", canvas.pixel_format, "-flags:v", "+bitexact"]
