# Phase 0 (Throwaway Spike) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prove or refute the design's risky assumptions with real files before any product code is written. The output is a findings document plus design corrections.

**Architecture:** Throwaway scripts live in `../spike/`, outside the repo, with their own uv environment. Only the findings document and design edits are committed. Each task answers one question with a measured result.

**Tech Stack:**
- Python 3.13 (arm64) via uv
- Pillow, pillow-heif, rawpy, numpy
- ExifTool 13.66+ (official tarball)
- pyjpegli and imagecodecs (jpegli candidates)
- fssimu2 built with the `ziglang` wheel, plus the `ssimulacra2` package as a reference
- PySide6 and PyInstaller

**Spec:** `docs/superpowers/specs/2026-12-08-image-video-tool-design.md`

## Roadmap (one plan per phase, each written when the previous phase ends)

| Phase | Plan file | Written |
|---|---|---|
| 0 Spike | this file | now |
| 1 Photo engine + CLI | `2026-12-xx-phase1-engine.md` | after Phase 0 findings, because encoder and metric bindings decide the interfaces |
| 2 Photos UI | `2026-12-xx-phase2-ui.md` | after Phase 1 |
| 3 Distribution | `2026-12-xx-phase3-distribution.md` | after Phase 2 |
| 4 Video | separate design + plan | after Phase 3 |

## Global Constraints

- **Platforms:** Windows x64 and macOS arm64. No Intel Mac.
- **Free only:** no paid services or signing.
- **No logic keyed to file extension, camera brand or phone model.** Types come from content (ExifTool `File:FileType`/`MIMEType`) and decoder success.
- **Capture-date chain:** `DateTimeOriginal` → XMP `exif:DateTimeOriginal` → XMP `photoshop:DateCreated` / IPTC `DateCreated`+`TimeCreated` → EXIF `CreateDate`. Never `ModifyDate`, file times or names.
- **Auto compression settings:** jpegli, YCbCr 4:4:4, adaptive quantisation on, XYB off, baseline, single-threaded. Grid of distances 0.3–3.0 in ~4% steps. Pass mark: SSIMULACRA2 worst 1024×1024 tile ≥ 90 to start.
- **Commands on this Mac:** native arm64 tools via `arch -arm64`. Never run bare `python3`; use the venv's interpreter.

## Review Focus

- **Portrait raw or HEIC:** a viewer shows it upright, never rotated twice (Task 3).
- **Wide-gamut (P3) input:** the output keeps its profile and colours don't shift (Task 3).
- **Encoding the same image twice, in two separate processes:** byte-identical results (Task 4).
- **A very large image (≥ 45 MP):** Auto completes within the memory budget of a 4 GB machine (Task 6).
- **An output fed back in:** recognised and passed through unchanged (Task 6).

---

### Task 1: Spike environment and tools

**Files:**
- Create: `../spike/pyproject.toml`, `../spike/vendor/` (ExifTool, fssimu2 build)

- [x] **Step 1:** In `../spike`, create a uv project pinned to `/opt/homebrew/opt/python@3.13/bin/python3.13`. Add pillow, pillow-heif, rawpy, numpy, pyjpegli, imagecodecs, ssimulacra2, ziglang, PySide6 and pyinstaller.
- [x] **Step 2:** Download the latest Image-ExifTool tarball from exiftool.org into `vendor/` and unpack it. Check: `vendor/exiftool/exiftool -ver` prints ≥ 13.66.
- [x] **Step 3:** Clone gianni-rosato/fssimu2 at its latest commit and build the shared library with `python -m ziglang build`. Check: a `.dylib` exists and exports the C ABI functions named in its `c_abi_example`.
- [x] **Step 4:** Record the exact versions and commit hashes in `../spike/VERSIONS.md`.

### Task 2: Test inputs

**Files:**
- Create: `../spike/make_fixtures.py`, `../spike/fixtures/`

- [x] **Step 1:** Write `make_fixtures.py`. It writes synthetic photos (a natural-looking gradient + noise + edges scene, 6000×4000 and 1200×800) in JPEG, PNG (8- and 16-bit, with alpha), TIFF, WebP, HEIC, AVIF, BMP, GIF (animated) and CMYK JPEG. It then uses ExifTool to set the metadata cases:
  - orientation 1, 3, 6 and 8
  - a P3 ICC profile
  - GPS
  - each date field alone (and `ModifyDate` alone, which must be ignored)
  - an XMP keyword list
  - IPTC caption
  - a motion-photo container: a JPEG with an appended MP4 and the XMP `Container:Directory`
- [x] **Step 2:** Download about 5 CC0 raw samples from raw.pixls.us, from different makers (≤ ~300 MB total), into `fixtures/raw/`. At least one must be portrait-oriented and one must have large MakerNotes.
- [x] **Step 3:** Check: `exiftool -T -FileType -Orientation -DateTimeOriginal fixtures/**` lists every fixture with the intended values.

### Task 3: Decode, orientation and metadata round-trip

**Files:**
- Create: `../spike/roundtrip.py`

- [x] **Step 1:** For every fixture:
  1. Identify the type with ExifTool.
  2. Decode, trying rawpy first and then Pillow + pillow-heif. Use a raw's embedded preview when it is at least 90% of the raw's size.
  3. Make the pixels upright.
  4. Draw a red square in the visual bottom-right corner.
  5. Save as JPEG with the ICC profile.
  6. Run `exiftool -tagsFromFile SRC -all:all -unsafe -icc_profile -Orientation#=1 -ExifIFD:ExifImageWidth#=W -ExifIFD:ExifImageHeight#=H DST`.
- [x] **Step 2:** Diff the tags (`exiftool -j -G1 -a -n`) between source and output. Classify each difference as expected or lost.
- [x] **Step 3:** Render every output with macOS `qlmanage -t` and look at the thumbnails. Check: the red square is in the bottom-right of every image, and P3 colours match the source when shown side by side.
- [x] **Step 4:** Check: for raws with large MakerNotes, the output opens in Pillow, `sips` and Quick Look, and ExifTool reads the MakerNotes back.
- [x] **Step 5:** Check: the motion-photo output still holds the MP4 at the offset its XMP container declares (`exiftool -b -EmbeddedVideoFile` or a manual offset read).

### Task 4: jpegli encoder choice

**Files:**
- Create: `../spike/encoders.py`

- [x] **Step 1:** For pyjpegli and imagecodecs, find out whether each can do the following on macOS arm64, and record the answers:
  - set distance
  - force 4:4:4
  - baseline output
  - embed ICC
  - accept 16-bit input
  - run single-threaded
- [x] **Step 2:** Determinism check. Encode the 6000×4000 fixture at distances 0.5, 1.0 and 2.0, twice in-process and once more in a separate process. Check: SHA-256 is identical for all three runs of each distance.
- [x] **Step 3:** Speed check. Record the time per 24 MP encode.
- [x] **Step 4:** Quantisation-table check. Extract the DQT tables (Pillow `im.quantization`) for every grid distance. Check: whether each grid step has a unique table set. If it does, the stripped-tag fallback is valid.
- [x] **Step 5:** Choose an encoder. If neither pip package meets Steps 1–2, building jpegli from a pinned commit becomes a Phase 1 task.

### Task 5: SSIMULACRA2 binding

**Files:**
- Create: `../spike/metric.py`

- [x] **Step 1:** Write a ctypes binding to the fssimu2 shared library: `score(ref: np.ndarray, dist: np.ndarray) -> float` for 8-bit sRGB arrays.
- [x] **Step 2:** Correctness check against the `ssimulacra2` Python package on 3 image pairs. Check: the absolute difference is ≤ 0.5.
- [x] **Step 3:** Speed check on a 1024×1024 tile. Record ms per tile.

### Task 6: Auto search, threshold and B → B

**Files:**
- Create: `../spike/auto.py`

- [x] **Step 1:** Implement the search from design §6.9 with the chosen encoder and metric:
  1. Score all tiles at distance 1.0.
  2. Keep the 8 worst tiles and bisect the grid on them.
  3. Verify the winner on all tiles.
  4. Step down the grid if it fails.
- [x] **Step 2:** Run it on the raw samples and the photo-like fixtures at pass marks 85, 90 and 95. Record the size, time and peak RSS for each.
- [x] **Step 3:** For each image, crop the worst tile region at 100% from the original and from each pass mark's output, place the crops side by side, and look at them. Choose the lowest pass mark with no visible difference, and write the evidence into the findings.
- [x] **Step 4:** Run the same search twice in separate processes. Check: identical bytes.
- [x] **Step 5:** Write the XMP fingerprint (settings hash + image-data hash via ExifTool `ImageDataHash`) into the output, then feed the output back in. Check: it is detected and passed through unchanged (identical SHA-256).
- [x] **Step 6:** Simulate a 4 GB budget by running the 45 MP search with an RSS sample loop. Check: peak RSS per image, to set the scheduler estimate (bytes per pixel).

### Task 7: Packaging smoke test

**Files:**
- Create: `../spike/smoke_app.py`, `.github/workflows/spike-build.yml` (removed again after the spike)

- [x] **Step 1:** Write a PySide6 window that opens one HEIC and one raw through the Task 3 decode path, shows them, and runs one Auto encode in a `ProcessPoolExecutor` (with `freeze_support()`).
- [x] **Step 2:** On the Mac, build it with PyInstaller `--onedir` (bundling ExifTool and the fssimu2 library), run it, and take a screenshot. Check: the window shows both images, and the encode completes.
- [x] **Step 3:** Push the branch with a workflow that builds the same app on `windows-latest`, runs it headless with `--selftest` (decode + encode + exit 0), and uploads the folder as an artifact. Check: the job is green.

### Task 8: Findings and design corrections

**Files:**
- Create: `docs/superpowers/spikes/2026-12-08-phase0-findings.md`
- Modify: `docs/superpowers/specs/2026-12-08-image-video-tool-design.md` (only where findings contradict it)

- [x] **Step 1:** Write the findings: one table per task, with the measured numbers and the decisions (encoder, metric binding, pass mark, scheduler bytes-per-pixel, MakerNotes handling, fingerprint fallback validity).
- [x] **Step 2:** Edit the design where a finding changes it.
- [ ] **Step 3:** Remove the spike workflow and commit the findings, design edits and this plan.
