"""Saves clips and title cards as one MP4: Auto finds the quality, ffmpeg encodes, ExifTool copies the metadata."""

from __future__ import annotations

import os
import tempfile
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from app.video import auto
from app.video.ffmpeg import run_ffmpeg
from app.video.graph import build, canvas_for, timeline, video_codec_args, write_cards
from app.video.meta import copy_metadata
from app.video.model import Cancelled, Clip, Codec, DiskFull, Item, RenderResult, VideoError, VideoSettings
from app.video.probe import probe

Progress = Callable[[str, float], None]  # a stage's words, and 0..1 of the whole run
FINDING = "Finding the best quality"
SAVING = "Saving"
AUDIO_BITRATE = "160k"
HDR_AS_HEVC = "HDR videos are saved as HEVC (H.265), which keeps their colours; H.264 can't."
HIGH = {Codec.H264: 18, Codec.HEVC: 20}
NOT_FOUND = "The best quality for {} couldn't be found, so High was used."
DAMAGED = "Part of {} may freeze or skip: a video in it is damaged. Compare it with the original."
# Auto's search reads each second of samples about this many times (reference, encodes, scores)
# for every time the save reads a second of the video.
SEARCH_COST = 12
ENCODE_SHARE = 0.98  # of what is left after the search; the metadata copy takes the rest


def output_size(items: Sequence[Item], settings: VideoSettings) -> tuple[int, int]:
    """The saved video's frame size; raises VideoError as render would (no clips, HDR mixed with normal)."""
    canvas = canvas_for([(i, probe(i.src)) for i in items if isinstance(i, Clip)], settings.same_size)
    return canvas.width, canvas.height


def render(items: Sequence[Item], dst: Path, settings: VideoSettings, progress: Progress,
           cancel: threading.Event) -> RenderResult:
    """Saves `items` as `dst`; raises VideoError with a message for the user, or Cancelled. Originals are untouched."""
    infos = {i.src: probe(i.src) for i in items if isinstance(i, Clip)}
    tl = timeline(items, infos, settings)
    codec, warnings = settings.codec, []
    if tl.canvas.hdr_transfer and codec is Codec.H264:
        codec = Codec.HEVC
        warnings.append(HDR_AS_HEVC)
    part = dst.with_name(dst.name + ".part")
    try:
        with tempfile.TemporaryDirectory(prefix="ivet-video-") as tmp:
            folder = Path(tmp)
            if settings.crf is None:
                sampled = auto.samples(tl)
                search = SEARCH_COST * sampled.seconds
                share = search / (search + tl.seconds)
                try:
                    crf, vmaf = auto.find_crf(sampled, codec, folder, cancel, lambda f: progress(FINDING, share * f))
                except DiskFull:
                    raise
                except VideoError:  # a sample fell on a damaged part
                    crf, vmaf = HIGH[codec], None
                    warnings.append(NOT_FOUND.format(dst.name))
            else:
                share, crf, vmaf = 0.0, settings.crf, None
            progress(SAVING, share)
            g = build(tl, write_cards(tl, folder), tl.has_audio)
            audio = ["-map", g.audio, "-c:a", "aac", "-b:a", AUDIO_BITRATE, "-flags:a", "+bitexact"] if g.audio else []
            problems = run_ffmpeg(
                [*g.inputs, "-filter_complex", g.filter, "-map", g.video, *audio,
                 *video_codec_args(codec, crf, tl.canvas), "-map_metadata", str(g.first_clip_input),
                 "-map_chapters", "-1", "-movflags", "+faststart", "-fflags", "+bitexact", "-f", "mp4", str(part)],
                cancel, tl.seconds, lambda f: progress(SAVING, share + (1 - share) * ENCODE_SHARE * f))
        if problems.strip():
            warnings.append(DAMAGED.format(dst.name))
        first = tl.segments[g.first_clip_input]
        assert isinstance(first.item, Clip)
        warnings += copy_metadata(first.item.src, part, first.start)
        if cancel.is_set():
            raise Cancelled
        try:
            os.replace(part, dst)
        except OSError as e:
            raise VideoError(f"{dst.name} couldn't be saved: {e.strerror or e}") from e
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    progress(SAVING, 1.0)
    return RenderResult(dst, crf, vmaf, sum(i.size_bytes for i in infos.values()), dst.stat().st_size, tl.seconds,
                        tuple(warnings))
