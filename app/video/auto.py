"""Auto quality: the highest CRF whose encode of a few samples still scores a mean VMAF of 95 against them."""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from app.video.ffmpeg import run_ffmpeg
from app.video.graph import Canvas, Segment, Timeline, build, round_even, video_codec_args
from app.video.model import Codec, VideoError

TARGET_VMAF = 95.0
CRF_RANGE = {Codec.H264: (16, 32), Codec.HEVC: (18, 34)}
WHOLE_UP_TO_S = 12.0  # videos this short are their own sample
SAMPLE_S = 3.0
SAMPLES = 4
VMAF_MODEL = "vmaf_v0.6.1"
VMAF_FIT = (1920, 1080)  # bigger samples are scored at this size, as the model was trained
_SCORE = re.compile(r"VMAF score: ([0-9.]+)")


def samples(tl: Timeline) -> Timeline:
    """The parts of the clips that are scored, without title cards, fades or sound."""
    clips = tl.clip_segments()
    total = sum(s.frames for s in clips)
    pieces: list[tuple[Segment, int, int]] = []  # segment, first frame, frames
    if total <= WHOLE_UP_TO_S * tl.canvas.fps:
        pieces = [(s, 0, s.frames) for s in clips]
    else:
        length = round(SAMPLE_S * tl.canvas.fps)
        for k in range(SAMPLES):
            at = total * (2 * k + 1) // (2 * SAMPLES)
            for seg in clips:
                if at < seg.frames:
                    break
                at -= seg.frames
            frames = min(length, seg.frames)
            pieces.append((seg, min(max(0, at - frames // 2), seg.frames - frames), frames))
    fps = tl.canvas.fps
    parts = tuple(replace(s, start=s.start + float(first / fps), frames=n, fade_in=0, fade_out=0)
                  for s, first, n in pieces)
    return replace(tl, segments=parts, has_audio=False)


def write_reference(sampled: Timeline, dst: Path, cancel: threading.Event,
                    progress: Callable[[float], None] = lambda f: None) -> None:
    """The samples through the output's own filters, losslessly (FFV1)."""
    g = build(sampled, {}, audio=False)
    run_ffmpeg([*g.inputs, "-filter_complex", g.filter, "-map", g.video, "-c:v", "ffv1", "-level", "3",
                "-slices", "16", "-f", "nut", str(dst)], cancel, sampled.seconds, progress)


def _vmaf_filter(canvas: Canvas) -> str:
    # Both sides get the same frame-count timestamps, or the scorer pairs frames off by one now and then.
    fps = canvas.fps
    chain = f"setpts=N*{fps.denominator}/({fps.numerator}*TB)"
    if canvas.width > VMAF_FIT[0] or canvas.height > VMAF_FIT[1]:
        scale = min(VMAF_FIT[0] / canvas.width, VMAF_FIT[1] / canvas.height)
        chain += f",scale={round_even(canvas.width * scale)}:{round_even(canvas.height * scale)}:flags=bicubic"
    return (f"[0:v]{chain}[distorted];[1:v]{chain}[reference];[distorted][reference]"
            f"libvmaf=model=version={VMAF_MODEL}:n_threads={os.cpu_count() or 1}")


def vmaf_at(crf: int, codec: Codec, reference: Path, sampled: Timeline, folder: Path, cancel: threading.Event,
            progress: Callable[[float], None] = lambda f: None) -> float:
    """Mean VMAF of the samples encoded at `crf`."""
    encoded = folder / f"crf{crf}.mp4"
    try:
        run_ffmpeg(["-i", str(reference), *video_codec_args(codec, crf, sampled.canvas), "-f", "mp4", str(encoded)],
                   cancel, sampled.seconds, lambda f: progress(f / 2))
        log = run_ffmpeg(["-i", str(encoded), "-i", str(reference), "-lavfi", _vmaf_filter(sampled.canvas),
                          "-f", "null", "-"], cancel, sampled.seconds, lambda f: progress(0.5 + f / 2), "info")
    finally:
        encoded.unlink(missing_ok=True)
    if not (scores := _SCORE.findall(log)):
        raise VideoError("The quality check didn't give a score. Choose a quality instead of Auto.")
    return float(scores[-1])


def find_crf(sampled: Timeline, codec: Codec, folder: Path, cancel: threading.Event,
             progress: Callable[[float], None]) -> tuple[int, float]:
    """The highest CRF in the codec's range scoring at least TARGET_VMAF, and its score.

    When no CRF in the range scores that, the lowest is used anyway.
    """
    lo, hi = CRF_RANGE[codec]
    steps = 1 + (hi - lo + 1).bit_length() + 1  # the reference, the search, and the lowest CRF when all fail
    scores: dict[int, float] = {}
    reference = folder / "samples.nut"
    write_reference(sampled, reference, cancel, lambda f: progress(f / steps))

    def score(crf: int) -> float:
        done = 1 + len(scores)
        scores[crf] = vmaf_at(crf, codec, reference, sampled, folder, cancel, lambda f: progress((done + f) / steps))
        return scores[crf]

    while lo < hi:
        mid = (lo + hi + 1) // 2
        if score(mid) >= TARGET_VMAF:
            lo = mid
        else:
            hi = mid - 1
    if lo not in scores:
        score(lo)
    progress(1.0)
    return lo, scores[lo]
