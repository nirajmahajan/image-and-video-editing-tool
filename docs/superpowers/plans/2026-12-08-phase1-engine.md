# Phase 1 (Photo Engine + CLI) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A tested photo engine and command line that turn a folder of photos into stamped, framed, visually lossless JPEGs with every piece of metadata kept, on macOS arm64 and Windows x64.

**Architecture:** `app/core` holds pure, deterministic per-photo steps with no Qt. `app/jobs` plans a batch and runs photos in a memory-aware process pool. `app/cli` drives both. jpegli and fssimu2 are our own shared libraries called through ctypes; ExifTool runs as one `-stay_open` process per worker.

**Tech Stack:** Python 3.13 (uv), Pillow 13.0.0 (with raqm), pillow-heif 1.9.0, rawpy 0.28.0, numpy 2.5.5, fontTools, psutil, pytest; ExifTool 13.66 + Geolocation500; jpegli `c7d342c` behind `native/jpegli_wrap.cc`; fssimu2 `9883fc89`.

**Spec:** `docs/superpowers/specs/2026-12-08-image-video-tool-design.md` (approved, Phase 0 findings applied). Measured facts: `docs/superpowers/spikes/2026-12-08-phase0-findings.md`.

## Global Constraints

- **Platforms:** Windows x64 and macOS arm64. On the Mac run native arm64 (`arch -arm64`), always through `.venv/bin/python`, never bare `python3`.
- **No logic keyed to file extension, camera brand or phone model.** Types come from ExifTool's content-detected `File:FileType`/`File:MIMEType` and from which decoder succeeds. The only name-based rules are the `.xmp` sidecar and the raw + processed pairing, both by base name.
- **Originals are never written.** Every write goes to a temp file on the output drive, then is renamed.
- **Determinism:** the same input bytes and settings give the same output bytes on one machine.
- **Capture date chain:** `DateTimeOriginal` → XMP `exif:DateTimeOriginal` → XMP `photoshop:DateCreated` / IPTC `DateCreated`+`TimeCreated` → EXIF `CreateDate`. Never `ModifyDate`, file times or names. Every read names the group.
- **Auto:** jpegli 4:4:4, adaptive quantisation on, XYB off, baseline, optimised Huffman; grid `round(1.04**k, 6)` for k = −30…28; 1024 px tiles aligned to 16 px, last tile runs to the edge; 8 worst tiles; pass mark 90; finest step plus a "below pass mark" flag when nothing passes.
- **Metadata copy:** `-n -charset iptc=UTF8 -tagsFromFile SRC -all:all -unsafe -MakerNotes --ICC_Profile:all --ThumbnailImage --PreviewImage --JpgFromRaw --OtherImage`, then `-IPTC:CodedCharacterSet=UTF8` when the source has IPTC. ExifTool warnings fail the write except `[minor]` ones.
- **Memory estimate:** 200 MB + 45 bytes per pixel; up to 60% of available RAM in flight, at most cores − 1 workers.
- **Dependencies:** pinned in `pyproject.toml`/`uv.lock`; downloaded tools pinned by URL and SHA-256.
- **Licence:** GPL-3.0.

## Review Focus

- **A folder holding `IMG_1.NEF`, `IMG_1.JPG` (the same shot) and `IMG_1.MOV`:** one photo output for the shot, the video copied unchanged, nothing dropped (Task 13).
- **A photo with no date and no GPS:** processed without a date or place line, flagged in the report, never failing the batch (Tasks 7, 14).
- **Output folder inside the input folder, or a second run into the same output:** our outputs are not re-processed as new inputs, and a re-run skips finished files (Task 13).
- **A file the decoders can't read but ExifTool can (a video, a PDF, a truncated JPEG):** copied unchanged with its reason in the report, never silently missing (Tasks 13, 14).
- **Paths with spaces and non-ASCII characters on Windows (`D:\Fotos\Pune – दिवाळी\IMG 1.jpg`):** read, written and passed to ExifTool intact (Tasks 3, 14).

---

## File structure

```
pyproject.toml            uv project; console script `ivet = app.cli.main:main`
.gitignore                rewritten for a Python project (old image-type list removed)
native/
  CMakeLists.txt          jpegli wrapper build (skcms forced)
  jpegli_wrap.cc          C ABI over jpegli
  build.py                builds the wrapper and fssimu2 for the host into app/_native/
tools/fetch.py            downloads pinned ExifTool, Geolocation500 and Noto fonts into app/_vendor/
app/
  __init__.py             __version__
  tools.py                paths of bundled tools, libraries, fonts and the geo database
  core/
    native.py             jpegli_encode, ssimulacra2
    exiftool.py           ExifTool session
    probe.py              Probe
    settings.py           Settings, settings_hash
    dates.py              capture date
    places.py             place resolution, offline/online lookup, formatting, borrowing
    decode.py             decode, orient, colour
    layout.py             stamp text and frames
    encode.py             compression modes and the Auto search
    metadata.py           copy, adjust, verify, motion-photo trailer
    fingerprint.py        our tag, own-output and old-tool detection
    pipeline.py           one photo end to end
  jobs/
    plan.py               inputs → jobs, pairing, output paths
    scheduler.py          memory-aware pool, progress, cancel
    report.py             report.csv and summary
  cli/main.py             command line
tests/
  conftest.py             generated fixtures, raw cache, shared ExifTool
  fixtures/make_fixtures.py
  fixtures/raws.json
  test_*.py               one file per module
.github/workflows/ci.yml  tests on macos-latest and windows-latest
```

---

### Task 1: Project skeleton, native libraries and tools

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `native/CMakeLists.txt`, `native/jpegli_wrap.cc`, `native/build.py`, `tools/fetch.py`, `app/__init__.py`, `app/tools.py`, `.github/workflows/ci.yml`
- Delete: `main.py`, `utils/`, `requirements.txt` (the old tool; its behaviour is replaced, history keeps it)
- Test: `tests/test_tools.py`

**Interfaces:**
- Produces: `app.tools.exiftool_cmd() -> list[str]` (`[exe]` on Windows, `["/usr/bin/perl", script]` on macOS); `app.tools.native_lib(name: Literal["jpegliwrap", "ssimu2"]) -> Path`; `app.tools.font_dir() -> Path`; `app.tools.geo_dir() -> Path`; `app.tools.BASE: Path` (`sys._MEIPASS` when frozen, else the repo root).

- [x] **Step 1:** Write `pyproject.toml` (requires-python `==3.13.*`; deps Pillow 13.0.0, pillow-heif 1.9.0, rawpy 0.28.0, numpy 2.5.5, psutil 7.2.2, fonttools; dev: pytest, ziglang 0.17.1, cmake, ninja) and `uv lock`. Rewrite `.gitignore`: `.venv/`, `__pycache__/`, `build/`, `dist/`, `app/_native/`, `app/_vendor/`, `tests/.cache/`.
- [x] **Step 2:** Copy `native/` from the spike, with one change in `jw_encode`: the row pointer is a plain `JSAMPROW rows[1]`, so no object with a destructor lives across `setjmp` and `longjmp` (done). `native/build.py` builds `jpegliwrap` (macOS: clang + Ninja, arm64; Windows: Visual Studio generator, `-A x64`, Release, `-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded` so the DLL carries its own C++ runtime; after building, `build.py` runs `dumpbin /dependents` and fails if any `MSVCP*` or `VCRUNTIME*` import remains) from a jpegli clone at `c7d342c25d3587ac0110c915989ad94f414b6c8d` with submodules `third_party/highway`, `third_party/libjpeg-turbo`, `third_party/skcms`, and fssimu2 at `9883fc89c5bd2c647abe788fa29e44247d9f69d3` with `python -m ziglang build-lib -dynamic -O ReleaseFast src/c_abi.zig -lc` (`-mcpu=baseline` on macOS; on Windows two builds, `-target x86_64-windows-gnu -mcpu=x86_64` as `ssimu2.dll` and `-mcpu=x86_64_v3` as `ssimu2_v3.dll`). Output: `app/_native/`.
- [x] **Step 3:** `tools/fetch.py` downloads, checks SHA-256 and unpacks into `app/_vendor/`: ExifTool 13.66 (macOS tarball `be9c8de5…3acc`; Windows zip `b9c8cefa…788c`, renaming `exiftool(-k).exe` to `exiftool.exe`), `Geolocation500-20261203.zip` from exiftool.org, and Noto Sans + Noto Sans Devanagari (regular and bold) from the notofonts GitHub releases. Record every URL and hash in the script.
- [x] **Step 4:** Write `tests/test_tools.py`:
  - `test_exiftool_runs`: `subprocess.run([*exiftool_cmd(), "-ver"])` prints `13.66`.
  - `test_native_libs_load`: `ctypes.CDLL(native_lib(n))` succeeds for both names.
  - `test_fonts_and_geo_present`: `font_dir()` holds the four `.ttf` files; `geo_dir()/"Geolocation.dat"` exists.
- [x] **Step 5:** Implement `app/tools.py`. On Windows with an x86-64-v3 CPU (AVX2 + FMA + BMI2, read through `IsProcessorFeaturePresent`), `native_lib("ssimu2")` returns `ssimu2_v3.dll`. Run `uv run --python 3.13 python native/build.py && .venv/bin/python tools/fetch.py && .venv/bin/python -m pytest tests/test_tools.py -q` → 3 passed.
- [x] **Step 6:** `.github/workflows/ci.yml`: on push and pull request, matrix `macos-latest`, `windows-latest`; set up uv, Python 3.13, MSVC (Windows); run `native/build.py`, `tools/fetch.py`, then `pytest -q -n 2`. Cache `tests/.cache/` keyed by `tests/fixtures/raws.json`.
- [x] **Step 7:** Commit: "Replaced the old tool with the Phase 1 project skeleton".

### Task 2: Native bindings

**Files:**
- Create: `app/core/native.py`
- Test: `tests/test_native.py`

**Interfaces:**
- Consumes: `app.tools.native_lib`
- Produces: `jpegli_encode(pixels: np.ndarray, distance: float, icc: bytes | None) -> bytes` (H×W×3 or H×W, uint8 or uint16; settings fixed as in Global Constraints); `ssimulacra2(ref: np.ndarray, dist: np.ndarray) -> float` (H×W×3 uint8 sRGB, same shape); `NativeError(Exception)`.

- [x] **Step 1:** Tests:
  - `test_encode_deterministic`: three encodes of one 1200×800 image at distance 1.0 are byte-identical.
  - `test_encode_embeds_icc`: `Image.open(BytesIO(out)).info["icc_profile"] == icc`.
  - `test_encode_is_444_baseline`: Pillow reports `layers == 3`, all sampling factors 1, and no progressive flag.
  - `test_encode_accepts_uint16_and_gray`: both return a decodable JPEG of the right size and mode.
  - `test_encode_rejects_bad_input`: a 4-channel array raises `NativeError`.
  - `test_ssimulacra2_identical_is_100` and `test_ssimulacra2_orders_quality`: score at distance 0.5 > score at distance 3.0.
- [x] **Step 2:** Run `pytest tests/test_native.py` → fails (module missing).
- [x] **Step 3:** Implement with ctypes argtypes for every function; pass `strides[0]` for row stride; free with `jw_free`.
- [x] **Step 4:** Run → 7 passed. Commit: "Added jpegli and fssimu2 bindings".

### Task 3: ExifTool session

**Files:**
- Create: `app/core/exiftool.py`
- Test: `tests/test_exiftool.py`

**Interfaces:**
- Produces: `class ExifTool` (context manager) with `run(*args: str) -> str`, `read(path: Path, *tags: str) -> dict[str, Any]` (one file, `-j -G1 -a -n -struct`, keys `Group:Tag`), `read_many(paths: list[Path], *tags: str) -> list[dict]`, `last_minor_warnings: list[str]`; `ExifToolError(Exception)`. Arguments go through `-@ argfile` lines in UTF-8 with `-charset filename=UTF8`, so any path works. Windows: `CREATE_NO_WINDOW`.

- [x] **Step 1:** Tests:
  - `test_read_returns_grouped_tags`: on a generated JPEG, `"ExifIFD:DateTimeOriginal"` is present.
  - `test_warning_raises`: `run("-XMP-Container:Directory=x", path)` raises `ExifToolError` whose message contains the warning.
  - `test_minor_warning_collected`: on the Canon CR3 sample, copying its tags succeeds and `last_minor_warnings` is non-empty.
  - `test_unicode_path_with_spaces`: a copy of a fixture at `tmp_path / "Pune – दिवाळी" / "IMG 1.jpg"` reads and writes correctly.
  - `test_session_reused`: 50 reads in one session start one process (`psutil` child count stays 1).
- [x] **Step 2:** Run → fails. **Step 3:** Implement with `-stay_open True -@ -`, `-echo4 {ready}` sentinels and `-execute{n}`; read stderr per call. **Step 4:** Run → 5 passed. Commit: "Added a persistent ExifTool session".

### Task 4: Test fixtures

**Files:**
- Create: `tests/fixtures/make_fixtures.py`, `tests/fixtures/raws.json`, `tests/conftest.py`
- Test: `tests/test_fixtures.py`

**Interfaces:**
- Produces: pytest session fixtures `fixtures_dir -> Path` (generated once into `tests/.cache/generated`, keyed by the generator's hash), `raw(name: str) -> Path` (downloads from `raws.json` into `tests/.cache/raw`, checks SHA-256), `et -> ExifTool` (session-scoped).

- [x] **Step 1:** Port the spike generator. Add what Phase 0 lacked: a JPEG XL file (only if Pillow reports a JXL plugin), an animated WebP, a 16-bit TIFF, an Ultra HDR gain-map JPEG (from the libultrahdr sample set, pinned by SHA in `raws.json`), a HEIC with `nclx` colour and no ICC, a JPEG with `InteropIndex=R03` and no ICC, an old-tool Classic-frame output (white band `min(w,h)//300 + 2` px, then black), a 12000×9000 JPEG, a raw + processed pair with the same base name, and an `.MOV` named like a photo.
- [x] **Step 2:** `raws.json`: the seven Phase 0 raws with raw.pixls.us URLs and SHA-256 (Pixel: `6b921558944db5fdb4f1c63dc64919b6666ef700857a187e18500099c6e7c6c6`).
- [x] **Step 3:** `test_fixtures_have_intended_tags`: for each fixture, ExifTool reads the type, orientation and dates the manifest says. Run → passes. Commit: "Added generated fixtures and the raw cache".

### Task 5: Probe and settings

**Files:**
- Create: `app/core/probe.py`, `app/core/settings.py`
- Test: `tests/test_probe.py`, `tests/test_settings.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Probe`: `path`, `file_type: str | None`, `mime: str | None`, `width`, `height`, `orientation: int | None`, `animated: bool` (GIF/APNG frame count > 1 or an animated WebP's duration; multi-page TIFFs are not animated), `gps: tuple[float, float] | None`, `has_icc: bool`, `interop_index: str | None`, `motion_video: bool`, `gain_map: bool`, `has_iptc: bool`, `tags: Mapping[str, Any]`, property `pixels`; `container_items(tags) -> list[dict]` (XMP Container directory items).
  - `probe(et: ExifTool, path: Path) -> Probe` and `probe_many(et, paths) -> list[Probe]` (one ExifTool call per 200 files).
  - `@dataclass(frozen=True) class Settings` with every option of design §6.4–6.13 and the defaults it names, plus `StampStyle`, `FrameStyle` and `class Mode(StrEnum)` (used by layout and encode). Stamp-field values (owner, place, date, caption) are not settings: they live in `Overrides` (Task 7), whose session level holds the owner text; `settings_hash(s: Settings, stamp_lines: tuple[str, ...]) -> str` (SHA-256 of canonical JSON of the fields that change pixels or metadata, plus the photo's resolved stamp lines).

- [x] **Step 1:** Tests: `test_probe_types_by_content` (`not_an_image.jpg` → `file_type` not JPEG; `no_extension` → JPEG), `test_probe_gps_signs` (south/west references give negative values), `test_probe_motion_and_gain_map`, `test_probe_animated`, `test_settings_hash_stable_and_sensitive` (same → same hash; different stamp lines → different; output folder change → same).
- [x] **Step 2–4:** Fail, implement, pass. Commit: "Added probing and settings".

### Task 6: Capture date

**Files:**
- Create: `app/core/dates.py`
- Test: `tests/test_dates.py`

**Interfaces:**
- Produces: `@dataclass(frozen=True) class CaptureDate`: `value: datetime` (aware when an offset is recorded), `subsec: str | None`, `source: Literal["EXIF DateTimeOriginal", "XMP exif:DateTimeOriginal", "XMP photoshop:DateCreated", "IPTC DateCreated", "EXIF CreateDate", "typed"]`; `capture_date(p: Probe) -> CaptureDate | None`; `shift(d: CaptureDate, delta: timedelta) -> CaptureDate`; `format_date(d: CaptureDate, fmt: str) -> str` (formats `"8 Aug 2024"`, `"08/08/2024"`, `"8 August 2024"`).

- [x] **Step 1:** Tests, one per date fixture: each field alone gives its own source; `ModifyDate` alone gives `None`; all-different gives `DateTimeOriginal`; IPTC date + time combine; offset and sub-seconds carried; a malformed `0000:00:00 00:00:00` is skipped to the next field.
- [x] **Step 2–4:** Fail, implement with group-qualified keys (`ExifIFD:`/`IFD0:`, `XMP-exif:`, `XMP-photoshop:`, `IPTC:`), pass. Commit: "Added the capture-date chain".

### Task 7: Places

**Files:**
- Create: `app/core/places.py`
- Test: `tests/test_places.py`

**Interfaces:**
- Consumes: `Probe`, `CaptureDate`, `ExifTool`, `app.tools.geo_dir`
- Produces:
  - `class PlaceSource(StrEnum)`: `PHOTO, FOLDER, SESSION, FILE, AUTO, ONLINE, BORROWED` (a cached result keeps the source it was found by).
  - `@dataclass(frozen=True) class Place`: `text: str`, `source: PlaceSource`, `city`, `region`, `country`, `country_code` (each `str | None`).
  - `@dataclass class FieldOverrides`: `photo: dict[str, str]` (key: file content SHA-256), `folder: dict[Path, str]`, `session: str | None` (`None` = Auto). `Overrides = dict[Literal["place", "date", "owner", "caption"], FieldOverrides]`: the same mechanism for every stamp field.
  - `resolve_override(fo: FieldOverrides, path: Path, content_hash: str) -> tuple[str, PlaceSource] | None` (photo, then nearest folder up the tree, then session).
  - `class OverrideStore`: `load(input_root: Path) -> Overrides` and `save(input_root: Path, o: Overrides)`, kept as JSON in the user's app-data folder (never in the input folder), one file per input root.
  - `class Geolocator`: `lookup(lat: float, lon: float) -> Place | None` through `-api GeoDir=<geo_dir> -api "geolocation=LAT,LON,num=5" -api GeolocMaxDist=10`, choosing the most populous of the results; results cached in a JSON file keyed by coordinates rounded to 3 decimals.
  - `class OnlineGeocoder` (Nominatim, off by default, 1 request/s, permanent cache).
  - Helpers: `empty_overrides() -> Overrides`, `content_hash(path) -> str`, `file_place(p: Probe) -> Place | None`, `format_place(p: Place, home_country: str | None) -> str`.
  - `resolve_places(items: list[tuple[Path, str | None, Probe, CaptureDate | None]], overrides: Overrides, geo: Geolocator, online: OnlineGeocoder | None, home_country: str | None) -> dict[Path, Place | None]`.

- [x] **Step 1:** Tests:
  - `test_lookup_prefers_populous`: 18.5204, 73.8567 → city "Pune", region "Maharashtra".
  - `test_ocean_gives_none`.
  - `test_override_order`: photo beats folder beats session beats file IPTC/XMP beats auto; the nearest folder up the tree wins.
  - `test_format_home_vs_abroad`: home country India → "Pune, Maharashtra"; abroad → "Paris, France"; repeated levels dropped.
  - `test_home_country_defaults_to_majority`.
  - `test_borrow_within_two_hours`: a photo without GPS 90 min after a GPS photo borrows its place with source `BORROWED`; 3 h after borrows nothing.
  - `test_override_keyed_by_content`: renaming the file keeps its photo override.
  - `test_overrides_cover_other_fields`: a folder-level owner and a session caption resolve the same way as places.
  - `test_override_store_roundtrip`: saved overrides load back for the same input root and nothing is written inside it.
- [x] **Step 2–4:** Fail, implement, pass. Commit: "Added place resolution".

### Task 8: Decode, orientation and colour

**Files:**
- Create: `app/core/decode.py`
- Test: `tests/test_decode.py`

**Interfaces:**
- Produces: `@dataclass(frozen=True) class Decoded`: `pixels: np.ndarray` (upright, read-only; H×W×3 uint8 or uint16, or H×W for gray), `icc: bytes | None` (None: the source had no profile, its pixels are sRGB and the output stays untagged), `how: str` (`"raw preview"`, `"raw developed"`, `"raw preview (raw data unreadable)"` or `"pillow <FORMAT>"`), `raw_preview_used: bool` (True only when the raw data could not be developed); `decode(p: Probe, flatten_on: tuple[int, int, int], always_develop: bool = False) -> Decoded`; `DecodeError(Exception)` with a user-facing `reason`. `app.core.icc.nclx_profile(color_primaries, transfer_characteristics) -> bytes | None`.
- Decisions made while building it:
  - LibRaw is tried on every file and rejects non-raws cleanly, so no format list routes files.
  - A raw's embedded preview follows the raw's own orientation (LibRaw's flip); its own EXIF Orientation counts only when the raw has none or the preview is stored already turned. In all seven samples the two agree.
  - Development uses the sRGB curve (`gamma=(2.4, 12.92)`) so the embedded sRGB profile describes it. X-Trans sensors keep LibRaw's full 3-pass demosaic (33 s for 24 MP on this Mac) because the 1-pass one is visibly softer.
  - Pillow reads 16-bit RGB PNG and TIFF as 8-bit; only developed raws and 16-bit gray stay uint16.
  - Gray with transparency is flattened onto the frame colour's luma and stays gray, so a gray profile stays valid.

- [x] **Step 1:** Tests:
  - `test_orientation_upright` over the eight landscape orientations and the portrait JPEG and HEIC fixtures: the green marker ends top-right and the red one bottom-right.
  - `test_raw_preview_rule_and_orientation` per raw: Nikon, Canon and iPhone use the preview; Sony, Panasonic, Fujifilm and Pixel are developed to uint16 sRGB; the preview, decoded alone, turns the same way as the development.
  - `test_unreadable_raw_data_falls_back_to_preview`, `test_unicode_path_raw`.
  - `test_p3_profile_kept`, `test_nclx_gets_icc`, `test_r03_gets_adobe_rgb`, `test_untagged_stays_untagged`, `test_cmyk_converted`, `test_alpha_flattened_on_frame_colour`, `test_gray_stays_gray`, `test_16_bit_gray_kept_16_bit`, `test_first_frame_of_animations_and_pages`, `test_pixels_read_only`.
  - `test_unreadable_reason` (text, truncated JPEG and video give three distinct reasons), `test_damaged_heic_reason`, `test_file_gone_before_decoding`.
- [x] **Step 2–4:** Fail, implement, pass. Commit: "Added decoding".

### Task 9: Stamp and frames

**Files:**
- Create: `app/core/layout.py`, `tests/golden/` (reference PNGs)
- Modify: `native/build.py` (FriBiDi), `app/tools.py` and `app/__init__.py` (preload it)
- Test: `tests/test_layout.py`

**Interfaces:**
- Consumes: `StampStyle`, `FrameStyle`, `Resize` from `app.core.settings`; `CaptureDate`, `format_date`; `Place`.
- Produces: `stamp_fields(p: Probe, date: CaptureDate | None, place: Place | None, owner: str | None, caption: str | None, date_fmt: str) -> dict[str, str | None]` (`owner`, `place`, `date`, `caption`, `camera`, `lens`, `exposure`); `render_lines(template: tuple[str, ...], fields: Mapping[str, str | None]) -> tuple[str, ...]`; `resize(pixels: np.ndarray, spec: Resize) -> np.ndarray` (Lanczos, never enlarges, keeps uint16); `compose(pixels: np.ndarray, icc: bytes | None, lines: tuple[str, ...], stamp: StampStyle, frame: FrameStyle) -> tuple[np.ndarray, bytes | None]` (the picture and the profile its pixels are in).
- Decisions made while building it:
  - Pillow shapes Devanagari only when it can load FriBiDi, which Windows and a clean Mac lack (this Mac had Homebrew's). `native/build.py` compiles FriBiDi 1.0.18 with zig into `app/_native/`, and `app/__init__.py` preloads it before Pillow's font module looks it up by name. `layout.py` refuses to import without shaping.
  - Noto Sans Bold and Noto Sans Devanagari Bold; text is split into runs by font coverage, with spaces, punctuation, digits and marks staying in their run.
  - Font size is fractional (`short side × size_pct / 100`), so text scales exactly with the photo. Line pitch 1.25, margin 1.0 and caption-band padding 0.8 font sizes.
  - Default thickness: Classic 0.4% per band (white line, black gap; the old tool's look), Mat 3%, Caption band 1.5% sides with the band sized to the text.
  - Auto colour: white text with a dark soft shadow when the mean luma behind the text is below 0.62, otherwise near-black with a light one. The backing box is the shadow colour at 40%.
  - User colours are sRGB and converted into the picture's profile. Gray stays gray unless a frame or text colour is not neutral; then it becomes RGB (through the gray profile when there is one).
  - `{lens}` reads `ExifIFD:LensModel` only: the probe reads numbers (`-n`), and makers that keep the lens in MakerNotes give IDs there.

- [x] **Step 1:** Tests: `test_missing_field_drops_separator`, `test_golden_layouts` (each frame kind on landscape and portrait), `test_devanagari_shaped` (shaped `क्ष` is narrower than unshaped, plus a golden), `test_sizes_proportional` (1200×800, 6000×4000 and 4000×6000: text and frame sizes over the shorter side agree within 1.5 px), `test_auto_colour`, `test_band_text_below_photo`, `test_long_text_fits_narrow_photo`, `test_wide_gamut_frame_colour_converted`, `test_gray_stays_gray_unless_colour_needed`, `test_sixteen_bit_kept`, `test_resize`, `test_stamp_fields_from_metadata`; `test_complex_script_shaping_available` in `test_tools.py`.
- [x] **Step 2–4:** Fail, implement, look at every golden, pass. Commit: "Added stamp, frame and resize layout".

### Task 10: Compression

**Files:**
- Create: `app/core/encode.py`
- Test: `tests/test_encode.py`

**Interfaces:**
- Consumes: `jpegli_encode`, `ssimulacra2`
- Produces: `GRID: tuple[float, ...]`, `ONE: int` (the index of 1.0, 30) (uses `Mode` from `app.core.settings`); `@dataclass(frozen=True) class Encoded`: `data: bytes`, `distance: float`, `worst: float | None`, `below_pass_mark: bool`; `encode(pixels: np.ndarray, icc: bytes | None, mode: Mode, *, pass_mark: float = 90.0, manual_step: int | None = None, target_bytes: int | None = None, lossless_png: bool = False) -> Encoded` (`lossless_png` only with `UNCHANGED`: a PNG with the ICC profile, `distance` 0; `manual_step` is a `GRID` index, 0 = finest); `tiles(w: int, h: int) -> list[tuple[int, int, int, int]]`.

- [x] **Step 1:** Tests:
  - `test_grid`: 59 values, first 0.308319, last 2.998703, contains 1.0.
  - `test_tiles_cover_without_duplicates`: for widths/heights 1000, 1024, 2050, 6000 the tiles cover every pixel once per axis start, starts are multiples of 16, no duplicate start.
  - `test_auto_matches_phase0`: Pixel sample → distance 0.474642 and worst ≥ 90.
  - `test_auto_uses_finest_step_when_nothing_passes`: with pass mark 99.5 → distance 0.308319, `below_pass_mark=True`. (Uniform noise passes 90 at 0.360689, so content alone cannot force this path.)
  - `test_auto_deterministic_across_processes`.
  - `test_unchanged_is_finest_step` and `test_manual_step_maps_to_grid`.
  - `test_target_size_fits`: the result is ≤ target and the next finer step is > target.
  - `test_wide_gamut_scored_in_srgb`: a P3 image is converted for scoring only and the output keeps its P3 profile.
  - `test_lossless_png`: decoding the PNG gives the input pixels exactly and the ICC profile is embedded.
- [x] **Step 2–4:** Fail, implement (scoring decodes with Pillow; wide gamut converted with ImageCms only when a 4,096-colour probe moves a value by more than 1), pass. Commit: "Added compression modes".

  Decisions: scoring is 8-bit sRGB (16-bit rounded, gray stacked to RGB); Pillow cannot write 16-bit RGB PNG, so `png` has its own writer for that case (Up filter, iCCP); gray and 16-bit inputs also go through Auto.

### Task 11: Metadata write and verify

**Files:**
- Create: `app/core/metadata.py`
- Modify: `tools/fetch.py` (writes `app/_vendor/exiftool/tag_rules.json`), `app/tools.py`, `app/core/exiftool.py`
- Test: `tests/test_metadata.py`

**Interfaces:**
- Produces: `write_metadata(et: ExifTool, src: Path, dst: Path, *, size: tuple[int, int], thumbnail: bytes, sidecar: Path | None, processed_twin: Path | None, extra: Mapping[str, str], remove_gps: bool) -> Written` (`Written`: `warnings: list[str]` (minor ExifTool warnings), `thumbnail_kept: bool`, `losses: list[str]` (`"Group:Tag lost"` / `"Group:Tag changed"`)); the motion-photo trailer is rebuilt inside it. `read_all(et, path) -> dict[str, Any]` (`Family0:Family1:Tag` keys); `unexpected_losses(expected, actual, rules: TagRules) -> list[str]`; `tag_rules() -> TagRules`; `EXPECTED_LOSS_GROUPS: frozenset[str]`.

- [x] **Step 1:** Tests:
  - `test_roundtrip_no_unexpected_loss` (every readable photo fixture) and `test_roundtrip_no_unexpected_loss_raw` (every raw, the Ultra HDR motion photo and the Apple gain-map JPEG): `losses == []`; raws give only `[minor]` warnings.
  - `test_orientation_and_size_follow_the_pixels`, `test_iptc_utf8_survives`, `test_makernotes_survive_cr3`, `test_gps_precision_exact`.
  - `test_thumbnail_dropped_when_exif_would_overflow`: a JPEG with a 60,000-character description gets one EXIF APP1 segment ≤ 65,533 bytes and no thumbnail; a small JPEG keeps a thumbnail. (The Nikon sample's EXIF fits with a thumbnail, because ExifTool does not copy its unsafe MakerNotes entries.)
  - `test_sidecar_merged`: the description, date and city from `IMG_0001.xmp` are in the output.
  - `test_processed_twin_wins_and_raw_fills_in`, `test_xmp_namespaces_exiftool_cannot_write_are_kept`.
  - `test_motion_photo_plays`: the output ends with the source MP4 bytes after the JPEG's EOI, and the directory lists Primary and MotionPhoto with the video's length.
  - `test_gain_map_dropped_motion_kept`: the Ultra HDR motion photo keeps its video and HDR+ maker note; the gain map item, `hdrgm` XMP and MPF are gone.
  - `test_written_date_and_place`: `extra` values appear in `ExifIFD:DateTimeOriginal`, `IPTC:City`, `XMP-photoshop:City`.
  - `test_remove_gps` and `test_remove_gps_from_the_motion_video`: no GPS tags in the photo or its embedded video, and nothing else lost.
  - `test_unexpected_losses_rules`, `test_tag_rules_come_from_exiftool`; `test_minor_warning_any_case` and `test_nothing_to_copy_is_not_an_error` in `test_exiftool.py`.
- [x] **Step 2–4:** Fail, implement, pass. Commit: "Added the metadata copy and check".

  Decisions:
  - **Which tags must survive** comes from ExifTool's own tag tables, written to `tag_rules.json` by `tools/fetch.py` for the pinned ExifTool. EXIF: the (IFD, tag) pairs of `Exif::Main`/`GPS::Main` that are writable and not unsafe or protected, so raw and DNG structure tags are not losses. MakerNotes: writable, not unsafe or protected (raw-container data such as CR3 boxes, SR2 and the RAF header is filed under MakerNotes but is not). XMP and IPTC: every tag. Other families are the source container's (HEIF boxes, PNG chunks) and have no place in a JPEG.
  - **XMP is copied twice:** first as a whole packet, which keeps namespaces ExifTool cannot copy tag by tag (Apple's matte namespace), then tag by tag with our edits; one command cannot do both, because the packet copy overrides the edits. A packet over 64 KB skips the first copy; the tag copy splits it into extended XMP.
  - **Motion photos and gain maps:** the trailer is cut by the directory lengths and paddings (padding follows its item); the gain map item is dropped, the rest is re-appended after the new JPEG, and the directory is written fresh (copying it as well would append to the list). `hdrgm` XMP is removed; MPF is never copied. The older MicroVideo layout is handled by its offset. With "Remove GPS", the embedded video's location is removed too.
  - **Values** compare as numbers within 1e-4 relative when both sides are numbers or number lists (ExifTool prints long numbers as strings; APEX shutter speed moves in the fifth digit), otherwise exactly.
  - **ExifTool messages:** `[Minor]` and `[minor]` both count as minor; "No writable tags set from" (a source with nothing to copy) is not a problem.

### Task 12: Fingerprint and own-output detection

**Files:**
- Create: `app/core/fingerprint.py`, `app/core/ivet.config` (ExifTool config defining `XMP-ivet`; every `ExifTool()` session loads it)
- Test: `tests/test_fingerprint.py`

**Interfaces:**
- Produces: `@dataclass(frozen=True) class Fingerprint`: `app_version`, `settings_hash`, `steps: tuple[str, ...]`, `image_hash`, method `tag_values() -> dict[str, str]` (for `write_metadata(extra=...)`); `read_fingerprint(tags: Mapping) -> Fingerprint | None` (pass `probe.tags`); `image_hash(et: ExifTool, path: Path) -> str`; `class Origin(StrEnum)`: `NEW, OURS_SAME, OURS_OTHER, OURS_UNTAGGED, OLD_TOOL`; `origin(et, p: Probe, current_hash: str) -> Origin` (never `OLD_TOOL`); `grid_step(path) -> int | None`; `old_tool_frame(pixels: np.ndarray) -> bool` (the pipeline calls it after decoding and sets `OLD_TOOL`).

- [x] **Step 1:** Tests: `test_tag_roundtrip`; `test_image_hash_ignores_metadata_edits`; `test_ours_same_passes_through` (B → B byte-identical through the full pipeline is in Task 14); `test_untagged_detected_by_tables` (first, middle and last step, colour and grey); `test_other_files_are_new`; `test_grid_tables_distinct_and_independent_of_the_image`; `test_old_tool_frame_detected` and `test_plain_photo_not_old_tool`.
- [x] **Step 2–4:** Fail, implement, pass. Commit: "Added output fingerprints".

  Decisions:
  - A file with our tag whose image hash no longer matches (edited in another program) is `OURS_OTHER`, not new: it still carries our stamp and frame, and a photo is never stamped twice. Only a matching hash with the same settings passes through.
  - The old tool's frame needs pixels, so it is checked after decoding rather than at planning time. The band width is solved from the framed size (`(min(w, h) − 4x) // 300 + 2 = x`), and the bands are judged by percentiles to allow for JPEG ringing.
  - Grid tables are computed once per process by encoding a 16×16 colour and grey image at every step.

### Task 13: Batch planning

**Files:**
- Create: `app/jobs/plan.py`, `app/core/files.py`
- Modify: `app/core/decode.py` (`reader`), `app/core/dates.py` (`typed_date`), `app/core/places.py` (borrowing)
- Test: `tests/test_plan.py`

**Interfaces:**
- Consumes: `probe_many`, `capture_date`, `resolve_places`, `origin`, `stamp_fields`, `render_lines`, `settings_hash`
- Produces:
  - `@dataclass(frozen=True) class PhotoJob`: `src` (the file whose pixels are used), `dst`, `probe` (src's own), `metadata_from: tuple[Path, ...]` (copied in order, later files winning: a shot's raw, then its processed file; `(src,)` for a single file), `sidecar: Path | None`, `date: CaptureDate | None`, `place: Place | None`, `stamp_lines: tuple[str, ...]`, `origin: Origin`.
  - `@dataclass(frozen=True) class CopyJob` (`src`, `dst`, `reason`) with `copy()`: byte for byte through `dst.part`, keeping the source's created and modified times, never replacing a file.
  - `@dataclass(frozen=True) class Batch`: `photos`, `copies`, `skipped: tuple[tuple[Path, str], ...]`, `out_root`, `bytes_needed`, `bytes_free`, property `short_of_space`.
  - `plan_batch(inputs: list[Path], settings: Settings, overrides: Overrides, et: ExifTool, app_dir: Path, disk_free=...) -> Batch`; `PlanError` with a user-facing message.
  - `pixel_steps(settings, origin, stamp_lines) -> tuple[str, ...]` (`"stamp"`, `"frame"`, `"resize"`; an already-stamped photo is not stamped or framed again) and `keeps_bytes(settings, origin, steps) -> bool`, shared with the pipeline.
  - `app.core.files`: `part_path`, `publish(part, dst)`, `copy_file`, `file_times(path) -> (created_ns, modified_ns)`, `set_file_times(path, created_ns, modified_ns)`, `same_bytes`.
  - `app.core.decode.reader(path) -> "libraw" | "pillow" | None` (from the header only); `app.core.dates.typed_date(text) -> CaptureDate`.

- [x] **Step 1:** Tests: `test_default_out_root` (folder and single-file inputs); `test_raw_processed_pair_one_output` (`IMG_1.dng` + `IMG_1.jpg` + `IMG_1.MOV`: one photo job; the raw half and the MOV are copied; `use_raw` flips the pixel source and the JPEG is not copied); `test_pair_needs_same_capture_time`; `test_animated_and_multipage`; `test_copies_keep_file_times`; `test_unreadable_and_video_copied_with_reason` (a truncated JPEG is still planned: its header reads); `test_out_root_inside_input_ignored` (and an output folder that contains the input is refused); `test_collision_identical_skipped_else_numbered`; `test_finished_output_skipped_on_rerun`; `test_disk_estimate_warns`; `test_sidecar_merged_not_copied`; `test_overrides_reach_stamp`; `test_output_suffix_follows_mode`; `test_hidden_files_left_out`.
- [x] **Step 2–4:** Fail, implement, pass. Commit: "Added batch planning".

  Decisions:
  - A file is a photo when LibRaw or Pillow opens its header; ExifTool's MIME type marks videos, the probe marks animation. Nothing else is decided by name except sidecars (`IMG_1.xmp` or `IMG_1.jpg.xmp`, identified as XMP by content) and raw + processed pairs (same folder, same base name, one LibRaw file and one Pillow file).
  - The raw half of a pair is copied when the processed file supplies the pixels (spec §6.12), so the pair gives one photo job and one more copy than the plan first listed.
  - Inputs are mirrored from their common folder; the default output root is `<that folder> (processed)` beside it. Inputs on different drives are mirrored under each input folder's name. An output folder equal to or above an input is refused; one inside an input is skipped while walking.
  - Hidden files and folders (dot names, Windows hidden or system attribute) are left out entirely: they are operating-system litter, not photos.
  - Output names: Unchanged mode with no pixel change and our own same-settings outputs keep the source's extension (the file itself is the output); otherwise `.jpg`, or `.png` in lossless mode. Names are claimed in source-path order, case-blind; an existing file at the name is skipped when it already holds the result (same bytes for copies and pass-throughs, our tag with the same settings hash for photos) and otherwise the next ` (n)` is tried. The settings hash is enough for resume; re-hashing every finished output's image data would re-read the whole folder.
  - A shot's photo overrides are keyed by the content hash of its processed file, which stays the same whichever half supplies the pixels; content hashes are computed only when some photo override exists.
  - Date, place and stamp lines come from the shot's merged tags (raw, then processed, then sidecar), the same order `write_metadata` uses.
  - Free space is checked against a rough upper bound: 0.6 / 1.0 / 2.0 bytes per pixel for Auto / Manual / Unchanged JPEG, 3.0 for lossless PNG, the target size in Target mode, the source size when the bytes are kept, plus every copy.
  - Fixed in passing: only photos without GPS borrow a nearby photo's place (spec §6.5); a photo whose GPS names no place (at sea) keeps none.

### Task 14: One photo end to end

**Files:**
- Create: `app/jobs/pipeline.py` (beside the planner, whose `PhotoJob` it consumes)
- Modify: `app/core/metadata.py` (`update_kept`), `app/core/encode.py` (`thumbnail_jpeg`), `app/core/dates.py` (`exif_date_tags`), `app/core/places.py` (`place_tags`; two-letter country codes), `app/jobs/plan.py` (`keeps_bytes` takes the probe; `keepable`)
- Test: `tests/test_pipeline.py`

**Interfaces:**
- Produces: `@dataclass(frozen=True) class FileResult` (renamed from `PhotoResult` in Task 15, since copies report through it too) (`src`, `dst: Path | None`, `status: Literal["done", "passed", "skipped", "failed"]`, `mode: str` (the mode's value, or `"original kept"` when the output is the source file itself), `distance: float | None`, `bytes_in`, `bytes_out: int | None`, `date_source`, `place_source`, `warnings: tuple[str, ...]`); `process_photo(job: PhotoJob, settings: Settings, et: ExifTool) -> PhotoResult`. Writes to `dst.with_name(dst.name + ".part")`, then publishes without replacing anything; sets file created and modified times to the capture date. Never raises for one photo's failure: the result says `failed` with the reason.

- [x] **Step 1:** Tests: `test_b_to_b` (a Pixel DNG, then its output: identical SHA-256, status `passed`); `test_b_to_b_with_written_back_place`; `test_already_stamped_not_restamped`; `test_unchanged_no_pixel_change_copies_bytes` (and with a typed date only metadata changes and `ImageDataHash` stays equal); `test_auto_guard_keeps_small_saving_original`; `test_no_date_no_place_still_done`; `test_original_untouched`; `test_output_dated_by_capture`; `test_failure_leaves_no_part_file` (a truncated JPEG is reported and copied unchanged; a failure while writing metadata leaves nothing); `test_gain_map_dropped_and_reported`; `test_motion_photo_keeps_video`; `test_unreadable_raw_uses_preview`; `test_unicode_paths_end_to_end`; `test_place_written_back_and_gps_removed` (Auto and Unchanged); `test_lossless_png_output`; `test_noise_below_pass_mark_reported`.
- [x] **Step 2–4:** Fail, implement, pass. Commit: "Added the per-photo pipeline".

  Decisions:
  - The output is the source file itself when nothing changes its pixels (Unchanged with no stamp, frame or resize; Auto's guard on a JPEG saving under 10%). Only the sidecar's XMP, a typed date, a written-back place, GPS removal and our fingerprint are applied to it, so its image data stays identical (`ImageDataHash` equal) while its bytes differ by those tags. The fingerprint is needed: without it a re-run sees a new file at the output name and writes `name (2)` beside it.
  - With "Remove GPS" on, a motion photo is re-encoded rather than kept, because the GPS inside its appended video can only be removed by rebuilding the file (`write_metadata` does that).
  - A kept file whose metadata ExifTool cannot write gets a warning, except when GPS removal was asked for: then the photo fails rather than publish a file that still carries GPS.
  - The old tool's frame is checked only when a stamp or frame would be drawn; when found, nothing is drawn and the result says so.
  - Typed dates are written as EXIF `DateTimeOriginal`, `CreateDate`, sub-seconds and offsets (cleared when the typed date has none). Written-back places fill IPTC and XMP city, state, country and sub-location, clearing the levels the place lacks; the country code goes to XMP only, because IPTC's field holds three-letter codes and would pad `IN` to `IN `, which made a re-run treat home photos as abroad and stamp them differently.
  - A photo that fails to decode after planning is copied unchanged under its own name, as other unreadable files are.
  - The EXIF thumbnail is made from the final pixels: at most 160 px, 8-bit sRGB.
  - Target size counts MB as Windows Explorer does (2^20 bytes).

### Task 15: Scheduler and report

**Files:**
- Create: `app/jobs/scheduler.py`, `app/jobs/report.py`
- Test: `tests/test_scheduler.py`, `tests/test_report.py`

**Interfaces:**
- Produces: `estimate_bytes(pixels: int) -> int` (`120_000_000 + 25 * pixels` on Windows, `320_000_000 + 40 * pixels` elsewhere, from `tools/measure.py`); `admits(running: list[int], candidate: int, available: int) -> bool` (60% of available RAM; with nothing running any photo starts); `@dataclass(frozen=True) class Progress` (`done`, `total`, `current: tuple[Path, ...]`, `eta_s: float | None`); `run_batch(batch: Batch, settings: Settings, on_progress: Callable[[Progress], None], cancel: threading.Event, available_ram: Callable[[], int] = psutil-based, cores: int | None = os.cpu_count(), work=process_photo) -> list[FileResult]` (copies first, then photos; copies report with mode `"copied"` and their reason as the warning); `write_report(results, skipped, out_root) -> Path`.

- [x] **Step 1:** Tests: `test_budget_respected` (8 GB available, 12/24/45 MP mix: running estimates stay under 60% whenever more than one runs, and more than one does run); `test_big_photo_runs_alone`; `test_backs_off_when_ram_drops`; `test_crashed_worker_retried_alone_then_failed`; `test_workers_below_normal_priority`; `test_copies_run_first`; `test_cancel_stops_cleanly` (no `.part` files; finished outputs decode completely); `test_resume_skips_finished`; `test_report_columns`.
- [x] **Step 2–4:** Fail, implement, pass. Commit: "Added the memory-aware scheduler and report".

  Decisions:
  - Photos start in batch order; when the next one does not fit the memory budget, the scheduler waits rather than skipping ahead, so a big photo is never starved and runs alone. Available RAM is read again before every start.
  - Cancel lets running photos finish (each writes through `.part` and publishes whole) and starts nothing new; killing workers mid-photo would gain seconds and risk half-written ExifTool temp files.
  - A worker process that dies (a native crash, or the system killing it) takes the pool down: every photo that was running is retried once by itself in a fresh pool, and a photo that kills its worker again is reported as failed. The batch goes on.
  - One ExifTool per worker, started by the pool initializer and closed at exit; workers run at below-normal priority (Windows priority class, nice 10 elsewhere, never raised).
  - The ETA is pixels left divided by pixels finished per second so far.
  - The estimate bounds `tools/measure.py` on each OS. On macOS a worker holds about 280 MB whatever the photo (the process and the 1024 px tile scorer, whose freed memory the allocator keeps resident), then a developed 16-bit raw adds up to 35 bytes a pixel and an 8-bit photo about 14. Windows' heap returns freed blocks, so its peaks are 2–3× lower (45 MB base, up to 22 B/px); one shared estimate would run photos one at a time on a small Windows PC that fits three. CI runs the tool after the tests and fails when a sample's peak exceeds the estimate.
  - `report.csv` is UTF-8 with a byte-order mark so Excel on Windows shows non-Latin names; an earlier run's report is kept and the new one is numbered `report (2).csv`. Skipped files are rows with status `skipped`.

### Task 16: Command line and Phase 1 exit check

**Files:**
- Create: `app/cli/__init__.py`, `app/cli/main.py`
- Modify: `app/tools.py` (`app_data_dir`), `app/jobs/scheduler.py` (workers ignore Ctrl+C), `app/jobs/pipeline.py` (kept outputs carry the fingerprint)
- Test: `tests/test_cli.py`

**Interfaces:**
- Produces: `main(argv: list[str] | None = None) -> int`, installed as the `ivet` console script. Usage: `ivet process INPUT... [--out DIR] [--owner TEXT] [--place TEXT] [--place-for PATH=TEXT]... [--date-format FMT] [--corner tl|tr|bl|br] [--frame none|classic|mat|band] [--resize long:N|pct:N|none] [--mode auto|unchanged|manual:STEP|target:MB] [--online-places] [--no-write-back] [--remove-gps] [--use-raw]`. Prints the plan, progress lines on stderr and the summary. Exit codes: `0` nothing failed, `1` at least one file failed, `2` usage or planning error.
- Produces: `app_data_dir() -> Path` in `app/tools.py`: `IVET_APP_DIR` when set, else `%LOCALAPPDATA%\image-and-video-editing-tool` on Windows and `~/Library/Application Support/image-and-video-editing-tool` elsewhere. Holds the place caches.

- [x] **Step 1:** Tests: `test_cli_end_to_end` over the whole fixture tree plus raws (exit 1 with `truncated.jpg` the only failure; every input but the attached sidecar has a report row; every `done` row's output exists; zero `metadata:` warnings; no `.part` files); `test_cli_rerun_is_noop` (default settings, and Unchanged with no frame or owner: the second run writes nothing new); `test_cli_place_for_folder`; `test_cli_rejects_bad_options`; `test_cli_missing_input`.
- [x] **Step 2–4:** Fail, implement, pass.

  Decisions:
  - `--mode manual:STEP` takes the grid index (0 is the finest step), the same scale the UI slider will use.
  - The command line takes overrides only from its options; it does not load overrides stored by the UI.
  - The first Ctrl+C stops starting new photos and lets running ones finish; a second one quits at once. Workers ignore Ctrl+C so the first one does not kill them mid-photo.
  - A truncated file is a failure (exit 1) even though it is copied unchanged, so a script notices it.
  - The exit check's measurement found the peak above the estimate for developed 16-bit raws (Sony 24 MP: 1.84 GB). Auto now converts to its scoring space in 256-row bands, decodes candidates without an extra copy, the old-tool check reads only the border strips, and the decoded image is released once a drawn copy replaces it. The Sony peak fell to 1.07 GB with identical outputs.

- [x] **Step 5: Exit check.** On the Mac and in CI on Windows: the full suite passes, including zero unexpected metadata loss over all fixtures, B → B, and the 4 GB scheduler simulation. Measure Windows memory per pixel and time per photo in CI and record them in the findings file. Look at the stamped and framed outputs of every orientation and frame kind as images before calling the phase done.
- [x] **Step 6:** Commit: "Added the command line".

  Exit check results: the suite passes on macOS and in CI on Windows; memory and time are in the findings file. The visual check covered every orientation (JPEG and HEIC), alpha, gray, CMYK, Display P3 and a 24 MP photo with each frame kind: all upright, stamps proportional and readable, mats even, bands sized to their lines.
