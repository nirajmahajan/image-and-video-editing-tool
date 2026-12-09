# Image & Video Editing Tool — Design

Rewrite of `nirajmahajan/image-processing-dad`, now `nirajmahajan/image-and-video-editing-tool` (public). Status: approved 2026-12-08. Phase 0 findings (`docs/superpowers/spikes/2026-12-08-phase0-findings.md`) are applied.

## 1. Intent

Niraj's father prepares his photos for Google Photos with a small batch tool Niraj wrote years ago. For each photo the tool stamps an owner line, the place and the date taken in a corner, adds a frame, shrinks the file, and keeps the metadata. The old tool has several problems:
- it loses metadata
- it shows some photos sideways
- it uses wrong colours
- it crashes on common paths
- it runs only on Windows
- it accepts only a hardcoded list of file extensions
- it has a crude form-style UI

The new app is a **general** image (and later video) processing tool. It does this job correctly and pleasantly on Windows and macOS. Nothing in it depends on a camera brand, phone model or file extension. It is free: no payments, no paid signing, no monetisation.

Why each core rule exists:
- **Capture date only:** Google Photos and the stamp must show when the photo was taken. Past runs showed copy or edit dates.
- **No metadata loss:** Google Photos uses the date, GPS and camera details for its timeline, map and info panel.
- **Visually lossless compression:** the father uploads at Original quality, so Google never recompresses and every byte counts against storage.
- **General:** Niraj never wants to come back to add a file type or a device. Format support comes from maintained libraries, and behaviour comes from metadata, not from device names.
- **Deterministic and idempotent:** re-running the tool on its own output must never degrade or double-stamp a photo.
- **Adapts to the machine:** the father's PC is old (256 GB SSD, little RAM). The app sizes its work to whatever machine it runs on.

## 2. Users and platforms

| Item | Value |
|---|---|
| Main user | Father, non-technical, Windows 10/11 x64, old PC |
| Maintainer | Niraj, macOS on Apple Silicon |
| Not supported | Intel Macs, Linux, mobile |
| Inputs | Any image file that the bundled libraries can read, from any camera or phone |
| Destination | Usually Google Photos at Original quality |

## 3. Goals, non-goals, anti-goals

**Goals**
1. Batch-stamp photos with an owner line, place and capture date, and add a well-proportioned frame.
2. Keep every piece of metadata the source had, adjusted only where the pixels changed (size, orientation).
3. Produce the smallest JPEG with no visible loss at 100% zoom, automatically and deterministically.
4. Run on Windows and macOS from one codebase, installed once, updated automatically.
5. Use whatever machine it runs on as fully as is safe, without the user choosing batch sizes.
6. Later: trim, join, crop, resize, change frame rate and compress videos in the same app.

**Non-goals:** retouching, a photo library or catalogue, uploading to Google Photos, mobile apps, paid code signing, Intel Mac builds, any logic specific to a camera brand, phone model or file extension.

**Anti-goals (failure even if everything else works)**
- An original file is changed, moved or deleted.
- Metadata is lost without the summary saying so.
- A stamped date is not the capture date.
- Running the same photo twice gives a different or further-degraded file, or a double stamp.
- A readable image is rejected because of its extension, brand or model.
- The batch runs the PC out of memory or disk, or freezes it for other use.
- Dad needs Niraj on the phone to get through a normal batch.

## 4. Approaches considered

| Area | Options considered | Picked | Why |
|---|---|---|---|
| App shell | (a) Python + PySide6; (b) web UI in Tauri or Electron with a Python sidecar; (c) patch the tkinter app | (a) | One language and one binary to package. Qt covers the photo grid, zoomable preview, drag-and-drop and video playback. (b) adds a second language and two binaries. (c) cannot do preview or video well. |
| Image engine | Pillow + pillow-heif + rawpy (LibRaw); pyvips | Pillow stack | pyvips wheels have no HEIC or raw decoding, so it would add a library without removing any. |
| Metadata | ExifTool; exiv2 (pyexiv2); Pillow alone | ExifTool | The only one that copies MakerNotes, IPTC, XMP and ICC without loss from every container (JPEG, TIFF-based raws, HEIF, PNG, WebP). It also identifies file types by content. |
| Compression | jpegli + SSIMULACRA2 search; libjpeg-turbo or mozjpeg; JPEG XL, AVIF or HEIC output | jpegli JPEG | 20–26% smaller than libjpeg-turbo at equal quality, and a standard JPEG that opens everywhere. Google Photos does not accept JPEG XL. |
| Place names | ExifTool Geolocation (offline); Python reverse-geocoding libraries; online services | ExifTool offline, Nominatim online as an option | ExifTool is already bundled, works offline worldwide and keeps coordinates private. The Python libraries are stale or inaccurate. |
| Video | ffmpeg via subprocess + PyAV; PyAV only; libmpv | ffmpeg + PyAV, Qt playback | Industry standard, with progress reporting. PyAV gives exact frames for trim points. |
| Packaging | PyInstaller + Velopack; Briefcase; Nuitka; run from source | PyInstaller onedir + Velopack | Smart App Control has to be off either way, because it blocks unsigned `.pyd` files even when running from source. A one-click installer with auto-update is then the least effort for the father. |

## 5. Architecture

```
app/
  core/          pure processing, no Qt: probe, dates, places, decode, orient,
                 layout (stamp + frame), encode, metadata, fingerprint
  jobs/          resource-aware scheduler, process pool, cancel, progress events, report
  cli/           command line for tests and power use
  ui/            PySide6 app (Photos workspace; Videos workspace later)
  video/         phase 4
  tools.py       locates bundled tools (exiftool, ffmpeg) and native libraries (jpegli, fssimu2)
tests/
  fixtures/      generator script plus generated files
```

**Rules**
- `core` is deterministic: same input bytes plus same settings give the same output bytes.
- One persistent ExifTool process per worker (`-stay_open`). The old code started two per photo.
- jpegli and fssimu2 are called in-process as shared libraries (ctypes), so candidate encodes never touch the disk. That matters on a slow, small disk.

**Per-photo pipeline**
1. **Probe:** read all metadata with ExifTool (one JSON read), including the content-detected file type and pixel dimensions.
2. **Plan:** decide the source of the date, place, pixels and mode. Detect our own earlier output (§6.10). Group raw + processed files of the same shot (§6.1). Estimate memory from the pixel count.
3. **Decode and orient:** produce upright pixels plus a colour profile (§6.2–6.3).
4. **Resize,** if asked.
5. **Draw** the frame and stamp at the final size, so the text is crisp and proportional.
6. **Encode** according to the compression mode (§6.9).
7. **Write metadata:** copy everything from the source, then apply our adjustments (§6.11).
8. **Verify:** compare source and output tag sets. Any unexpected difference goes in the report.
9. **Set file times:** set the output's file created and modified times to the capture date.

## 6. Behaviour

### 6.1 Inputs
- Accept files and folders (recursive) by drag-and-drop or picker.
- **No extension, brand or model lists anywhere in our code.**
  - Every file is identified by its content (ExifTool's detected file type and MIME type).
  - Decoders are tried in a fixed order, and the first one that succeeds wins:
    1. LibRaw (rawpy) for any camera raw it supports.
    2. Pillow with its plugins: pillow-heif for HEIF/HEIC/AVIF; Pillow itself for JPEG, PNG, TIFF, WebP, BMP, GIF, JPEG 2000, PSD and the rest; a JPEG XL plugin.
  - Raw goes first because TIFF readers would otherwise open a raw file's small embedded thumbnail as if it were the photo.
  - Supporting a new format or camera means upgrading a library, with no code change.
  - A file nothing can read is listed with the reason ("video — Videos workspace", "not an image"). It is never silently dropped.
- **Edge cases, handled by property, not by type:**
  - Animated images (more than one frame plus timing) are copied unchanged.
  - Multi-page documents use page 1.
  - CMYK is converted through its colour profile.
  - Transparency is flattened onto the frame colour.
  - No pixel-count limit: Pillow's decompression-bomb guard is raised for very large images.
- **Sidecars:** an `.xmp` file with the same base name is merged into that photo's output metadata, so keywords, ratings and captions survive.
- **Same shot saved twice (raw + processed):**
  - A raw file and a processed image with the same base name in the same folder, and the same capture time when both have one, are one shot. They produce one output.
  - The processed image's pixels are used, because it is the device's own rendering. The metadata is the union of both files, with the processed file winning on conflicts.
  - Setting: "When a shot has raw and processed files, use: processed (default) / raw".

### 6.2 Decoding
| Kind of file | Pixels from |
|---|---|
| Raw (LibRaw opened it) | If the raw holds an embedded preview at least 90% of the raw's size, that preview: the device's own colours and lens corrections, and fast. Otherwise LibRaw development with the camera's white balance and sRGB output. Setting: "Always develop raw". A raw whose sensor data LibRaw can't decode but which has an embedded preview uses the preview, flagged "raw preview used". |
| Anything else | Pillow with plugins |

**Colour:** the source ICC profile is kept and embedded in the output (e.g. Display P3). Raw development output is sRGB and gets an sRGB profile.
- A file with no ICC profile whose EXIF `InteropIndex` is `R03` (the DCF signal for Adobe RGB) is treated as Adobe RGB and gets that profile.
- HEIF colour given as `nclx` (no ICC) is converted to an equivalent ICC profile.

### 6.3 Orientation
- All decoders produce upright pixels:
  - Pillow output goes through `ImageOps.exif_transpose`.
  - pillow-heif already applies the HEIF rotation.
  - LibRaw applies the raw's flip.
  - A raw's embedded preview uses its own EXIF Orientation when it has one, otherwise the raw's IFD0 Orientation.
- Every output gets `Orientation=1`. No photo is ever rotated twice, and the stamp always lands where the user sees the chosen corner.

### 6.4 Capture date (stamp and sorting)
Use the first value found, in this order. Each step includes sub-seconds and the time-zone offset when present.
1. EXIF `DateTimeOriginal` (+ `SubSecTimeOriginal`, `OffsetTimeOriginal`).
2. XMP `exif:DateTimeOriginal`.
3. XMP `photoshop:DateCreated` / IPTC `DateCreated` + `TimeCreated`.
4. EXIF `CreateDate` (DateTimeDigitized). Cameras and phones write it at capture, and editors don't change it.

**Never used:** EXIF `ModifyDate`, XMP `ModifyDate`/`MetadataDate`, file-system created or modified times, file names.

Every read names the tag's group (`EXIF:DateTimeOriginal`, `XMP-exif:DateTimeOriginal`, …). ExifTool's unqualified names can return a value from another group.

**UI behaviour**
- Each photo shows which field its date came from.
- Photos with no capture date get a "No date" badge. Their date line is left out, the batch does not fail, and nothing is moved.
- The user can type a date for one photo or a selection. It is used for the stamp and written into the metadata (DateTimeOriginal, CreateDate, offset), so Google Photos sorts it correctly.
- **Shift time:** "shift the capture time of the selected photos by ±X". It fixes a device whose clock was wrong. The grid can group or filter by device (make, model and serial from metadata) to select them. It applies to the stamp and to the written metadata.
- **Stamp format:** the user picks one, e.g. `8 Aug 2024`, `08/08/2024`, `8 August 2024`. Times are shown as recorded, with no time-zone conversion.

### 6.5 Place
**Overrides (the user always wins).** Use the first value found, most specific first:
1. A place set on this photo, directly or through a selection in the Timeline view (§7).
2. A place set on its folder in the Folder view (§7). The closest folder up the tree wins.
3. The session default: "Auto (from GPS)" or one custom text for every photo in the session.
4. A place already in the file's IPTC/XMP location fields.
5. A cached result.
6. The offline lookup: ExifTool Geolocation with its worldwide database of places with 500+ people. Take the 5 nearest; prefer the most populous within about 10 km, so a big town is named rather than a tiny hamlet next to it.
7. The optional online lookup: Nominatim, off by default (it sends coordinates to a third party). Names landmarks and neighbourhoods. 1 request/s, cached permanently, coordinates rounded to 3 decimals (about 110 m), clustered per batch.

**Formatting**
- `Place, Region` inside the home country (a setting, defaulting to the country most of the batch's photos are in) and `Place, Country` outside it. Repeated levels are dropped.
- Automatic names are in English. Names typed by hand can be in any script; the bundled Noto fonts cover them.
- GeoNames and OpenStreetMap are credited in About.

**Photos without GPS**
- They borrow the place of the nearest-in-time photo with GPS in the same batch, within 2 hours (after any time shift), flagged "borrowed".
- A review list groups borrowed places by place with an "Accept all" button.
- Otherwise the place line is left out.

**Writing back:** the chosen place is written into IPTC/XMP City, State, Country and Sublocation (setting, on by default). GPS coordinates are never invented.

**Every photo shows where its place came from:** photo, folder, session, file, auto, online or borrowed.

**Overrides persist:**
- They are saved with the session and remembered per input folder (keyed by file content hash, so renamed or moved files keep theirs).
- Re-running a batch reuses them.
- Write-back also keeps them inside the output files.

**The same override mechanism covers every stamp field, not just place (my call):** date, owner text, and an optional free-text caption line (e.g. an event name) can each be set per photo, per folder, or for the session.

### 6.6 Text stamp
- **Template:** lines built from fields: `{owner}` (setting; the old tool's `© RVM` is the first-run default), `{place}`, `{date}`, plus any metadata field from a picker, such as `{camera}`, `{lens}` and `{exposure}`. Fields are inserted from the picker, not typed as codes.
- **Missing fields:** a line whose fields are all missing is dropped. One missing field inside a line is dropped together with its separator.
- **Font:** bundled Noto Sans family, covering Latin, Devanagari and other scripts.
- **Size:** a percentage of the photo's shorter side (default about 2.2%). Line spacing and margins are multiples of the font size.
- **Position:** any corner (default bottom-right), aligned to that corner.
- **Colour:** "Auto" (default) samples the brightness behind the text block and picks white or near-black, with a faint shadow for legibility. Or the user picks a colour from a colour picker (correct RGB). Optional translucent backing box.

### 6.7 Frames
Every size is a fraction of the shorter side after resizing, so all photos look alike regardless of resolution or orientation.

| Style | Look |
|---|---|
| None | — |
| Classic | The old look (outer white line, dark gap, photo), with proportional widths |
| Mat | Even white or colour border, like a gallery print |
| Caption band | Thin border plus a taller bottom band that holds the stamp text, so no text covers the photo |

Frame colour and thickness are adjustable with a slider. The default proportions are tuned visually on test photos of many sizes and aspect ratios.

### 6.8 Resize
Options:
- none (default)
- long edge (presets 4096 / 3072 / 2048 / custom)
- a percentage

Resampling is Lanczos. Images are never enlarged.

### 6.9 Compression modes (all deterministic)
| Mode | Output |
|---|---|
| **Unchanged** | **No pixel changes requested:** the original file is copied byte for byte, or only metadata is added when the user typed a date or place write-back is on. **Pixel changes requested** (stamp, frame, resize): highest-quality JPEG (jpegli, 4:4:4, finest quantisation). An advanced "lossless" option writes PNG instead. |
| **Auto** (default) | Smallest file with no visible loss (below). |
| **Manual** | Quality slider; each step maps to one fixed jpegli distance. |
| **Target size** | Highest quality step whose file fits under N MB. |

**Auto algorithm**
1. **Reference:** the final pixels (after stamp and frame), in sRGB for scoring. Wide-gamut images are converted for scoring only; the output keeps its profile.
2. **Encoder:** jpegli built from a pinned google/jpegli commit, statically linked into our own small C wrapper. Settings: YCbCr 4:4:4, adaptive quantisation on, XYB off, baseline (not progressive), single-threaded.
3. **Candidates:** a fixed, ordered grid `round(1.04**k, 6)` for k = −30…28: 59 distances from 0.308319 to 2.998703, with 1.0 exactly on it. The search only ever picks grid values.
4. **Scoring:** decode each candidate with libjpeg-turbo (Pillow), the decoder viewers use. Compute SSIMULACRA2 with fssimu2 at a pinned commit on 1024×1024 tiles aligned to 16 px; the last tile in a row or column runs to the edge. The score is the worst tile. fssimu2 scores 0.1–1.5 below the reference implementation, so replacing it means setting the pass mark again.
5. **Pass mark:** worst tile ≥ 80 by default; the threshold is a setting. Phase 0 set 90, where nothing differs even at 200%. It moved to 80 after the first real run: on iPhone JPEGs no difference shows at 400%. An iPhone JPEG came out 37% smaller than the original (8% at 90), and the camera samples 24–67% smaller than at 90. On raw sources 80 smooths some fine grain on flat colour (about 40% of it on the Fujifilm test card), seen only zoomed in. Saved settings from 0.1.0 that hold the old default, 90, load as 80.
6. **Search:** score all tiles at distance 1.0. Keep the 8 worst tiles and bisect the grid on them. Verify the winner on all tiles; on failure, step down the grid until it passes. If even the finest step fails (heavy noise), the finest step is used and the report says the photo is below the pass mark.
7. **Guard:** for JPEG input with no pixel changes, keep the original if the saving is under 10%.

**Scope of determinism**
- On a given machine and app version, the same input and settings give byte-identical output.
- Across machines, identical bytes are not guaranteed: CPU-specific maths changes encoder output and can tip a borderline score to the next quality step. In phase 0, Windows x64 and macOS arm64 chose the same step for the same photo, with files 109 bytes apart.
- B → B holds on every machine regardless, because it rests on the fingerprint below, not on re-encoding.
- CI keeps golden outputs per OS.

**Idempotence (B → B)**
- **Tag:** every output carries an XMP tag in the app's namespace with the app version, a settings hash, the steps applied (stamp, frame, resize, mode) and a hash of the image data. The hash is ExifTool's `ImageDataHash` (SHA-256), which metadata edits by other programs don't change.
- **Recognising our own output:** if the tag is present and the image-data hash matches, the file is our own output.
  - Same settings hash: passed through unchanged.
  - Different settings: the app warns "already stamped" and skips stamping and framing by default, so a photo is never stamped twice.
- **The old tool's outputs:** they carry no tag, but their Classic frame has an exact signature: a pure-white outer band of `min(w,h)//300 + 2` px, then a black band of the same width. Files with that signature are flagged "already stamped by the old tool", and stamping and framing are skipped by default.
- **Tag stripped:** a JPEG whose quantisation tables match one of our grid steps is treated as our output. Phase 0 found all 59 steps' tables distinct and independent of the image for the pinned jpegli commit; a test re-checks this whenever jpegli is upgraded.

### 6.10 Motion photos and HDR gain maps
Both are detected by their standard metadata containers, not by device.
- **Motion photos** (JPEG with an appended video described in an XMP Container directory, group `XMP-GContainer`): the video is re-attached after the new JPEG and the container entries are kept, so Google Photos still plays the motion. The trailer to re-attach is the sum of `DirectoryItemLength` and `Padding` of the items after the primary.
- **Gain-map HDR JPEGs:** kept in Unchanged mode with no pixel changes. Dropped when the pixels change, because a frame changes the geometry. The summary reports this.

### 6.11 Metadata write
- **Copy, in one ExifTool call:**
  - `-n -charset iptc=UTF8 -tagsFromFile SRC -all:all -unsafe -MakerNotes`
  - not copied: `--ICC_Profile:all` (the encoder embeds the profile), `--ThumbnailImage --PreviewImage --JpgFromRaw --OtherImage`
  - `-IPTC:CodedCharacterSet=UTF8` when the source has IPTC, so non-Latin captions survive
- **Adjustments applied after the copy:**
  - `IFD0:Orientation=1`
  - updated `ExifIFD:ExifImageWidth/Height`
  - an EXIF thumbnail regenerated from the output pixels, left out when it would push EXIF past one 64 KB segment
  - the `.xmp` sidecar, if any
  - our XMP fingerprint
  - any user-approved date or place
- **Raw + processed shots:** copy from the raw, then from the processed file.
- **MakerNotes over 64 KB:** ExifTool writes a multi-segment EXIF. Phase 0 checked that such outputs open in Pillow, `sips` and Quick Look, and that ExifTool reads every tag back.
- **ExifTool warnings fail the write.** A wrong tag name only warns and exits 0. Minor warnings (`[minor]` prefix) go to the report instead.
- **Verify:** after writing, diff source and output tags.
  - Expected changes are whitelisted: size, orientation, compression, thumbnail, our tags, approved date or place.
  - Anything else missing appears in the summary with the file name.
- **Privacy option:** "Remove GPS from outputs", off by default.

### 6.12 Output
- **Location:** the output root is chosen by the user (default: `<input folder> (processed)` next to the input). The subfolder structure is mirrored, outputs are `.jpg` (or `.png` in lossless mode), and the base name is kept.
- **Other files:** media the photo pipeline doesn't process is copied byte for byte with its file dates kept, so the output folder is complete for upload. This covers videos, animated images, unreadable photos, and the raw half of a raw + processed shot when "use processed" is on. Setting: "Copy videos too" (on). Files that are neither photos nor videos (documents, archives, web pages, unmatched sidecars) are never copied; the report lists them as skipped, "not a photo or video".
- **Name collisions:** if the existing file is byte-identical, it is skipped. Otherwise the new file gets ` (2)`. Earlier outputs are never deleted.
- **Re-running** an interrupted batch skips finished files, because outputs are deterministic.

### 6.13 Adapting to the machine
The user never picks a batch size or worker count.

- **At start:** the app measures CPU cores, total and currently available RAM, and free disk space on the output drive.
- **Memory-aware scheduling:**
  - Each photo's peak memory is estimated from its pixel count (known from the probe, before decoding): 200 MB + 45 bytes per pixel, the upper bound phase 0 measured for decode plus Auto. Re-measured on Windows in phase 1.
  - The scheduler starts photos while the sum of running estimates stays under about 60% of available RAM, with at most (cores − 1) running.
  - A photo too big for the budget runs alone.
  - Available RAM is re-read between photos, so the app backs off if the user opens other programs.
- **Bounded memory per photo:** tile-based scoring and in-memory encoding keep the peak low. Very large images are scored on tiles without holding every candidate decode at once.
- **Disk:**
  - Before starting, the app estimates output size from the input sizes and the chosen mode, and warns if the output drive lacks room.
  - Partial files go to a temp name on the output drive and are renamed when complete.
- **Keeping the PC usable:** workers run at below-normal priority, so the PC stays responsive during a long batch.
- **Progress:** the ETA is learned from the photos finished so far.
- **Cancel:** finishes or abandons the current files cleanly.
- **Report:** the summary screen plus `report.csv` in the output root. Per file: the source of date and place, the mode, the distance chosen, sizes, and warnings.

## 7. UI (Photos workspace)

```
┌───────────────────────────────────────────────────────────────────────────┐
│ Photos | Videos (later)                          Preset: [Google Photos ▾]│
├──────────────┬──────────────────────────────────────┬─────────────────────┤
│ Drop photos  │ ▢ ▢ ▢ ▢ ▢ ▢   thumbnails with badges  │ Stamp               │
│ or folders   │ ▢ ▢ ▢ ▢ ▢ ▢   (no date, no place,     │  Owner [© RVM    ]  │
│              │ ▢ ▢ ▢ ▢ ▢ ▢    borrowed place,        │  Lines [owner][place]│
│ Output:      │                raw preview used)     │        [date]       │
│ [D:\Photos\  │ Selected: preview with 100% zoom and │  Corner ◰ Colour Auto│
│  processed]  │ before/after slider; date and place  │ Frame  [Classic ▾]  │
│              │ editable inline                      │ Size   [Original ▾] │
│              │                                      │ Quality[Auto     ▾] │
├──────────────┴──────────────────────────────────────┴─────────────────────┤
│ 140 photos · 12 without place · 3 without date      [ Start ]  ▓▓▓▓░░ 62% │
└───────────────────────────────────────────────────────────────────────────┘
```

**Four ways to view the photos, switchable above the grid.** All four assign places (and other stamp fields) the same way.

| View | Shows | Assigning |
|---|---|---|
| Grid | All photos as thumbnails with badges | Click, Ctrl/⌘-click or drag a rubber band to select, then "Set place…" |
| Folder | The input folder tree, each folder with its photo count and the place it gives its photos | Pick a folder (or several) and "Set place…": every photo inside gets it unless a deeper folder or the photo itself has its own. Clearing it reverts to the session default. |
| Timeline | All photos sorted by capture time, with date headers. A gap of several hours between consecutive photos starts a new visual group, so trips and outings stand out. | Drag across a run of photos (or shift-click the first and last, or click a group header to take the whole group), then "Set place…" |
| Places | Every place in the session in three groups, in this order: found in the photos (GPS, the file's own location, guessed), added by you (including places saved in earlier sessions), and no place. Picking one shows its photos; guessed photos are shown apart, at the top. | Select photos and "Set place…", or drag them onto a place in the list. "Rename…" gives all of a place's photos your own name for it. "Remove" takes your place off and the photos fall back to the next source (§6.5). "Looks right" accepts the guessed photos. |

**"Set place…" box**
- Free text, with your own places (this session's and saved earlier) listed apart from the places found in the photos.
- An "Auto (from GPS)" option removes the override.

**Session default:** a single control at the top of the Stamp panel: Auto (from GPS) / custom text for all photos.

- **Defaults:** large text and a simple default view; advanced settings collapsed.
- **Settings and presets:** the last settings are remembered. Named presets: "Google Photos" (default), "WhatsApp", "Just compress" (no stamp, no frame), "Print", "Archive". Every stamp line, the owner included, can be left off.
- **Preview:** live preview of stamp and frame on the selected photo, updating within a second.
- **Summary:** done / skipped / warnings, space saved, and buttons to open the output folder and the report.
- **Updates:** a small banner says when a new version is ready; it is applied on the next start.
- **Mockups:** the UI is mocked up and shown to Niraj before phase 2.

## 8. Video (phase 4, designed in detail later)
- **Trim:** at keyframes with no re-encoding, or frame-accurate.
- **Join:** with no re-encoding when clips match, otherwise normalised automatically.
- **Other edits:** crop by dragging a box, resize, change frame rate, rotate, mute or extract audio.
- **Stamp:** the same date/place template, burned in.
- **Compression:** the same four modes. Auto is a VMAF 95 sample search (ab-av1 style). The default codec is H.264 for compatibility; HEVC is an option.
- **HDR clips:** converted to SDR when needed.
- **Metadata:** `-map_metadata 0 -movflags use_metadata_tags`, then an ExifTool QuickTime/Keys copy, verified the same way as photos.
- **Playback:** Qt Multimedia, with PyAV for exact frames at trim points.
- **Hardware:** the same machine-adaptive scheduling as photos, plus hardware encoders when present.

## 9. Packaging and distribution (free only)
**Two ways to run, same code**
- From source with `uv run` (Niraj's Mac; also a fallback anywhere).
- A packaged app for the father's PC.

**One-time setup on the father's PC**
1. Turn Smart App Control off (if it is on).
2. Download `Setup.exe` from the repo's latest GitHub Release.
3. Click "More info → Run anyway" once.

The installer needs no admin rights. It installs per-user, adds Start-menu and desktop icons, and opens the app. Python, ExifTool, jpegli, fssimu2, fonts and the place database are all inside.

**Updates**
- At each launch the app checks GitHub Releases, downloads the update in the background, and applies it on the next start, with a banner saying so.
- The app downloads updates itself, not through a browser, so they don't carry the "from the internet" mark that triggers SmartScreen. No prompts after the first install.

**Release flow for Niraj:** push a version tag. GitHub Actions (free for public repos) runs the tests on Windows and macOS, builds both, and publishes the release.

**Build details**
- PyInstaller `--onedir`, with `freeze_support()` first in `main`. Windows x64 and macOS arm64.
- Velopack produces the installers and handles updates.
- **Bundled:**
  - ExifTool 13.66 or later. The Windows zip includes Perl; macOS uses the system Perl 5.34.1, verified on macOS 26.7.3.
  - jpegli and fssimu2, built in CI from pinned sources:
    - jpegli on Windows with MSVC through the Visual Studio generator (clang-cl fails jpegli's configure), and with jpegli's bundled skcms so no system colour library is needed
    - fssimu2 as one shared library from `src/c_abi.zig` with the ziglang wheel, cross-compiled for Windows
  - ffmpeg/ffprobe later, for video.

**Unsigned**
- On Windows: one SmartScreen prompt, and Smart App Control off.
- On Macs that download the app: System Settings › Privacy & Security › Open Anyway once. Builds made on Niraj's Mac aren't quarantined.

**Licence:** GPL-3.0. The bundled x265 (inside pillow-heif) and the GPL ffmpeg require it for distribution.

## 10. Testing
- **Fixtures, built by us:**
  - A generator script writes synthetic test images in every format the libraries can write (JPEG, PNG, TIFF, WebP, HEIF, AVIF, JPEG XL, BMP, GIF, animated GIF/WebP, CMYK JPEG, 16-bit PNG/TIFF, transparency).
  - ExifTool sets the metadata cases on them: every orientation, P3 and sRGB profiles, GPS and no GPS, every date field alone and in combination, keyword lists, IPTC, sidecars, a motion-photo container, and very large dimensions.
  - The generated files are deterministic and are rebuilt in CI.
- **Real camera raws:** a small set of CC0 raw samples from raw.pixls.us, from a few different makers, about 25–60 MB each and roughly 300 MB in total. Downloaded once into a local and CI cache, never committed. They cover real MakerNotes, embedded previews and raw development.
- **Unit tests:** date chain, place choice and formatting, layout proportions across sizes and aspect ratios, template rendering with missing fields, grid search, scheduler budgets under simulated low RAM.
- **Determinism:** each mode run twice gives identical bytes, and running output B again gives B.
- **Metadata round-trip:** every fixture must show zero unexpected tag losses.
- **Golden-image tests:** for stamp and frame layouts.
- **Visual checks:** Claude inspects rendered outputs (stamp, frame, compression crops at 100%) directly as images.
- **CI:** tests on Windows and macOS for every push.

## 11. Phases
| Phase | Deliverable | Exit check |
|---|---|---|
| 0. Throwaway test | Fixture generator and raw samples; metadata copy on all of them; jpegli/fssimu2 builds; determinism and B → B; table-fingerprint uniqueness; threshold set by Claude comparing 100% crops of originals and Auto outputs at pass marks 85/90/95 (lowest with no visible difference wins, Butteraugli reported alongside); multi-segment EXIF check; PySide6 + PyInstaller smoke build on both OS | Findings written up; design adjusted where needed |
| 1. Photo engine + CLI | `core`, `jobs` and `cli`, with all tests | All fixtures: zero unexpected metadata loss, B → B holds, scheduler stays under budget in a simulated 4 GB machine |
| 2. Photos UI | PySide6 workspace from approved mockups | A real batch end to end on Mac, screenshots reviewed |
| 3. Distribution | Installers, auto-update, CI release | Windows installer and update tested in CI; the father installs it |
| 4. Video | Videos workspace | Designed and approved separately |

## 12. Risks
| Risk | Handling |
|---|---|
| jpegli has no official releases | Pin a commit and build in CI for both OS |
| The pass mark may be too strict or too loose | 80 by default, from visual checks on phone and camera photos; the threshold is a setting |
| Raws LibRaw can't decode yet | Embedded preview fallback, flagged; fixed by upgrading LibRaw |
| Very large images (100–200 MP panoramas) need 4.7–9.2 GB at the phase-0 rate | Phase 1 lowers the per-pixel peak of the Auto search; until then such a photo runs alone and the report warns when it exceeds available RAM |
| Auto mode is slow on an old PC | Memory-aware parallelism, in-process encoding, tile scoring, below-normal priority, ETA shown; Manual mode stays available |

## 13. Left to the builder
- Internal module boundaries beyond §5.
- The exact text-size and frame proportions, tuned visually.
- The thumbnail cache design.
- 8-bit vs 16-bit intermediate pixels (prefer 16-bit into jpegli when the source is raw).
- Exact log format.
