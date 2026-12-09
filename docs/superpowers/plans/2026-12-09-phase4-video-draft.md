# Phase 4 Video First Draft Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Videos workspace next to Photos that trims, crops, Auto-compresses and joins videos, with optional title cards between clips.

**Architecture:** `app/video/` is a Qt-free engine that builds ffmpeg commands, runs them with progress and cancel, finds the Auto quality by a VMAF sample search, and copies metadata with ExifTool. `app/ui/videos.py` is the workspace; a `VideoWorker` thread runs the engine. Preview frames and silent playback come from ffmpeg too, so the draft adds no dependency.

**Tech Stack:** Python 3.13, PySide6 6.12.1 (Essentials), ffmpeg 8+ with libx264, libx265 and libvmaf, ExifTool 13.66, Pillow for title cards.

**Spec:** `docs/superpowers/specs/2026-12-08-image-video-tool-design.md` §8. Niraj asked on 2026-12-08 for an overnight first draft: trim, crop, Auto compression ("minimal size with no observable loss"), join with an option to match resolution "so that the size of the video stays constant", and labels between clips with transitions. Auto mode is for video only; photos are unchanged.

## Global Constraints

- No new Python dependency. ffmpeg and ffprobe are found as `app/_vendor/ffmpeg/ffmpeg[.exe]`, else on `PATH`.
- Windows CI gets a pinned ffmpeg build through `tools/fetch.py` (sha256-checked); macOS CI installs Homebrew's.
- Auto target: mean VMAF 95 over the samples (model `vmaf_v0.6.1`), the spec's number.
- Default codec H.264 (`libx264`, preset `medium`); HEVC (`libx265`) is the option. Audio AAC 160 kb/s.
- Outputs are `.mp4` with `+faststart`. A `.part` file is renamed into place; nothing half-written is left on cancel or error.
- Originals are never changed.
- Encoders run at below-normal priority, as the photo workers do.
- Lines ≤ 120. Lint: `uvx --from ruff==0.14.0 ruff check --select F app tests tools`.
- Tests: `KUBECONFIG=/dev/null arch -arm64 .venv/bin/python -m pytest -q -n 2 <files>`.

## Decisions (Claude's calls, to discuss with Niraj)

- **Join, "same size" on (default):** every clip is scaled to fit one frame, with black bars where the shape differs, at one frame rate (the highest, at most 60). The frame takes the shape of most of the kept time (landscape or portrait; a tie goes to the first clip), at the largest size that shape comes in.
- **Join, "same size" off:** no clip is scaled. The frame is the largest width × the largest height, and each clip sits centred at its own pixel size. One file can't change size midway without breaking common players, so "off" keeps each clip's pixels rather than letting the frame size jump.
- **Title cards:** white text on near-black at the output frame size, 3 s by default. The card fades in and out over 0.5 s, and clips next to a card fade to and from black, with audio fading too. That is the transition.
- **Auto samples:** a clip of 12 s or less is one sample. Otherwise up to 4 samples of 3 s, spread evenly. Each is rendered losslessly (FFV1) through the same filters as the output, then encoded at candidate CRFs. The highest CRF whose mean VMAF ≥ 95 wins (binary search: x264 CRF 16–32, x265 CRF 18–34). Title cards are not sampled. Samples larger than 1920×1080 are scaled to fit 1080p for VMAF, as ab-av1 does.
- **HDR:** without zscale or libplacebo there is no tone mapping. All-HDR inputs are kept HDR as 10-bit HEVC with their colour tags; a mix of HDR and normal clips is refused with a plain message.
- **Metadata:**
  - The output takes the first clip's metadata: `-map_metadata`, then ExifTool copying Keys, ItemList, UserData and XMP plus the movie dates.
  - The dates are moved later by the trim start, so the creation time is when the kept part began.
  - Rotation is not copied, because the pixels are already upright.
  - The output is read back and every source tag that went missing becomes a warning.
- **Preview:** ffmpeg decodes a frame at a time for scrubbing, and pipes raw frames for playback. Playback is silent in this draft; sound needs Qt Multimedia (PySide6-Addons), to decide tomorrow.

## Files

| File | Responsibility |
|---|---|
| `app/video/__init__.py` | empty |
| `app/video/ffmpeg.py` | Finds ffmpeg/ffprobe; runs a command with `-progress`, below-normal priority and cancel |
| `app/video/probe.py` | `VideoInfo`, `probe()`, `frame_at()` |
| `app/video/model.py` | `Crop`, `Clip`, `TitleCard`, `Item`, `Codec`, `VideoSettings`, `RenderResult`, `VideoError` |
| `app/video/graph.py` | Builds the filter graph and input arguments for a list of items: canvas size, per-segment chains, cards, fades, concat |
| `app/video/cards.py` | Renders a title card PNG with Pillow and the bundled Noto fonts |
| `app/video/auto.py` | Sample extraction, VMAF scoring, CRF search |
| `app/video/meta.py` | ExifTool copy, date shift, read-back check |
| `app/video/render.py` | `render(items, dst, settings, progress, cancel) -> RenderResult` |
| `app/ui/videos.py` | Videos workspace: clip list, preview with trim range and crop box, output panel, run bar |
| `app/ui/player.py` | `FrameSource`: async frame-at-time and silent playback from ffmpeg into `QImage`s |
| `app/ui/workers.py` | `VideoWorker` |
| `app/ui/window.py` | Enables the Videos tab and switches workspaces |
| `tools/fetch.py`, `.github/workflows/ci.yml` | ffmpeg for CI |
| `tests/video_fixtures.py`, `tests/test_video_*.py`, `tests/test_ui_videos.py` | Tests |

## Interfaces

```python
# app/video/model.py
@dataclass(frozen=True)
class Crop:            # display pixels, after the clip's rotation; even x, y, w, h
    x: int; y: int; w: int; h: int

@dataclass(frozen=True)
class Clip:
    src: Path
    start: float = 0.0           # seconds
    end: float | None = None     # None: to the end
    crop: Crop | None = None

@dataclass(frozen=True)
class TitleCard:
    title: str
    subtitle: str = ""
    seconds: float = 3.0

Item = Clip | TitleCard

class Codec(StrEnum):
    H264 = "h264"
    HEVC = "hevc"

@dataclass(frozen=True)
class VideoSettings:
    codec: Codec = Codec.H264
    crf: int | None = None       # None: Auto
    same_size: bool = True
    fade: float = 0.5

@dataclass(frozen=True)
class RenderResult:
    dst: Path
    crf: int
    vmaf: float | None           # mean sample VMAF when Auto chose the CRF
    bytes_in: int                # the sources' total size
    bytes_out: int
    seconds: float               # the output's length
    warnings: tuple[str, ...]

class VideoError(Exception): ...  # its message is shown to the user as is

# app/video/probe.py
@dataclass(frozen=True)
class VideoInfo:
    path: Path
    duration: float
    width: int; height: int      # as displayed, after rotation
    fps: Fraction
    rotation: int                # 0, 90, 180, 270
    has_audio: bool
    codec: str
    hdr: bool
    size_bytes: int

def probe(path: Path) -> VideoInfo                      # VideoError when unreadable
def frame_at(path: Path, seconds: float, max_side: int) -> tuple[int, int, bytes]  # RGB24, upright

# app/video/render.py
Progress = Callable[[str, float], None]   # a stage's words ("Finding the best quality", "Saving"), 0..1 overall
def render(items: Sequence[Item], dst: Path, settings: VideoSettings, progress: Progress,
           cancel: threading.Event) -> RenderResult  # VideoError; `Cancelled` when cancel was set
def output_size(items: Sequence[Item], settings: VideoSettings) -> tuple[int, int]  # for the UI's summary
```

---

### Task 1: Engine (`app/video/`), fixtures, CI ffmpeg

**Files:** `app/video/*`, `tests/video_fixtures.py`, `tests/test_video_probe.py`, `tests/test_video_render.py`, `tests/test_video_auto.py`, `tools/fetch.py`, `.github/workflows/ci.yml`.

- [ ] **Step 1: Fixtures.** Make clips with ffmpeg `lavfi` (`testsrc2` with a `sine` tone):
  - 1280×720 at 30 fps, 6 s, with Keys `CreationDate`, GPS, Make and Model written by ExifTool;
  - a portrait phone clip, 1280×720 tagged with a 90° display rotation;
  - a clip with no audio;
  - a 1920×1080 at 25 fps clip;
  - a 10-bit HLG HEVC clip.
  Cache them under `tests/.cache/video/`.
- [ ] **Step 2: Tests.**
  - `test_probe_reads_size_after_rotation_audio_and_hdr`.
  - `test_trim_keeps_the_frames_between_start_and_end`: the length is within one frame, and the first frame matches `frame_at(src, start)` by mean colour within 3 levels.
  - `test_crop_keeps_that_region`.
  - `test_auto_picks_the_highest_crf_meeting_vmaf_95`: the mean is ≥ 95 at the chosen CRF and < 95 at CRF+1, unless at the range's end.
  - `test_auto_output_is_the_same_bytes_twice`.
  - `test_join_same_size_scales_every_clip_into_one_frame`.
  - `test_join_keeping_sizes_centres_each_clip_unscaled`.
  - `test_title_card_shows_between_clips_with_fades`: a dark frame with light text at the card's midpoint; the length is the sum of the parts.
  - `test_join_with_a_silent_clip_keeps_audio_in_step`.
  - `test_metadata_dates_move_by_the_trim_start_and_gps_stays`.
  - `test_rotated_clip_comes_out_upright_without_rotation_tag`.
  - `test_cancel_leaves_no_file`.
  - `test_mixing_hdr_and_normal_clips_is_refused_plainly`.
- [ ] **Step 3: Implement**, then run the tests until they pass.
- [ ] **Step 4: CI ffmpeg.**
  - Windows: a pinned BtbN `win64-gpl` build in `tools/fetch.py`, unpacked to `app/_vendor/ffmpeg/`.
  - macOS: `brew install ffmpeg` in the workflow.
- [ ] **Step 5: Commit** "Added the video engine".

### Task 2: Videos workspace UI

**Files:** `app/ui/videos.py`, `app/ui/player.py`, `app/ui/workers.py`, `app/ui/window.py`, `tests/test_ui_videos.py`.

- [ ] **Step 1: Tests.**
  - `test_adding_videos_lists_them_with_length_and_size`.
  - `test_trim_handles_set_start_and_end`.
  - `test_crop_box_drag_sets_an_even_crop_in_video_pixels`.
  - `test_title_card_added_between_clips_and_edited`.
  - `test_join_or_separate_changes_what_start_makes`.
  - `test_run_shows_progress_and_the_result` (fake engine).
  - `test_videos_tab_switches_workspace`.
- [ ] **Step 2: Implement** against the engine's interface, then pass the tests.
- [ ] **Step 3: Render** the workspace at 1440×900 and 1180×700, critique it, fix, and render again.

**UI decisions (Claude's calls):**

- **Order:** each list row has Move up and Move down; dragging a row works too.
- **New items:** a title card or added videos go after the selected item.
- **Save as (two or more clips):** "One video" or "Separately".
  - Separately leaves title cards out.
  - One clip with a title card is always joined to it.
- **Output names:**
  - A joined video is "<first clip> and N more.mp4".
  - Separate videos keep each clip's name with `.mp4`.
  - A name already taken gets " (2)", so earlier outputs are never replaced.
  - Outputs go to "<folder> (processed)" beside the first clip's folder, as photos do.
- **Quality choices:**
  - Auto (default).
  - High: CRF 18 for H.264, 20 for HEVC.
  - Balanced: 23 / 26.
  - Small: 28 / 30.
- **One run at a time:** Photos and Videos never run together; each Start waits, with a line saying why. Old PCs have too little memory for both.
- **Trimming:** drag the handles, or use Start here and End here at the frame shown. A clip keeps at least 0.2 s.
- **Cropping:** Crop shows a box over the whole picture, which is resized from its corners or moved. A crop of the whole picture counts as no crop.
- [ ] **Step 4: Commit** "Added the Videos workspace".

### Task 3: End to end

- [ ] Real app on the Mac:
  - Add the fixture clips and a phone video.
  - Trim one clip, crop another, and add two title cards.
  - Join with same size on, then save separately with Auto.
  - Check the outputs with ffprobe and ExifTool, and look at frames.
- [ ] The full suite passes locally, and in CI on both OS.
- [ ] Write up the results and what is left to decide. Commit and push.

## Review Focus

- **Variable frame rate phone clips:** the output's length still matches the trim, and audio stays in step; normalise with `fps=` in the graph.
- **Odd sizes (1080×1350, 853×480):** crops and canvases round to even numbers, or libx264 refuses them.
- **Clips with no audio next to clips with audio:** silence is generated so the concat stays in step.
- **Very short clips (under 1 s) or a trim shorter than a sample:** Auto still works, with one sample of the whole clip.
- **Paths with spaces, commas, Devanagari or apostrophes:** files go to ffmpeg as arguments, never inside a filter string.

## Results (2026-12-09)

**Departures from the plan, made while building (Claude's calls):**

- **Windows ffmpeg:** the FFmpeg-Builds n9.1 "shared" build (187 MiB, against 328 MiB for the static one), pinned by sha256. BtbN/FFmpeg-Builds now redirects to FFmpeg-Builds/FFmpeg-Builds; it is the same repository (id 292087234). Its configure line includes libvmaf.
- **Metadata:**
  - No `-movflags use_metadata_tags`; it wrote junk Keys. ExifTool copies Keys, ItemList, UserData and XMP instead.
  - The movie, track and media dates all move by the trim start. The source's Encoder tag is not copied.
- **Colour tags:** set per frame with `setparams`, because ffmpeg 9 ignores the `-color_*` output options.
- **Auto samples:** spread across all joined clips, not per clip. 12 s or less in all is scored whole.
- **VMAF:** both inputs get frame-count timestamps; without that, frames were paired wrongly and even CRF 16 scored 76.
- **HDR:** HLG joined with PQ is refused, as HDR joined with normal video is. HDR title cards are drawn at paper-white level.

**Demo edit:**

- Sources: three phone-style clips (1920×1080, 1280×720, and 1080×1920 portrait), 17.0 MB in all.
- Beach was trimmed to 2.0–6.5 s and cropped to 1440×864, with a title card after it.

| Output | Took (M-series Mac) | CRF / mean VMAF | Size | Frame | Length |
|---|---|---|---|---|---|
| Joined, Auto, H.264 | 29 s | 18 / 95.1 | 7.4 MB | 1440×864 | 18.5 s (audio 18.5 s) |
| Joined, Auto, HEVC | 43 s | 19 / 95.2 | 6.3 MB | 1440×864 | 18.5 s |
| Joined, sizes kept, CRF 23 | 5 s | – | 4.5 MB | 1440×1920 | 18.5 s |
| Beach alone, Auto | 32 s | 20 / 95.6 | 3.5 MB (from 6.6) | 1920×1080 | 8.0 s |

- **Metadata:** the joined video kept the first clip's GPS, make and model. Its Keys CreationDate moved from 10:14:00 to 10:14:02+05:30.
- **Frames checked by eye:**
  - The crop fills the frame.
  - The title card fades in from black.
  - The 16:9 clip gets thin bars top and bottom.
  - The portrait clip is pillarboxed.

**Open for discussion:**

- **Sound while previewing:** decided: playback has sound. ffmpeg decodes it and PortAudio (`sounddevice`, about 1.3 MB with its dependencies) plays it; the picture follows the sound's clock.
- **Auto's time on an old PC:** the search encodes about 12 s of samples 5–6 times before the save. On Dad's PC that is likely several minutes for one video.
- **"Same size" off:** each clip keeps its pixels inside one frame as large as the largest width and height. A file can't change size midway in players Dad uses.
