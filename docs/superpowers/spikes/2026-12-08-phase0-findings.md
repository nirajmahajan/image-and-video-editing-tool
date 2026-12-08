# Phase 0 findings

Spike for `docs/superpowers/specs/2026-12-08-image-video-tool-design.md`, run 2026-12-08 on an Apple Silicon Mac (macOS 26, 48 GB RAM) and on GitHub's `windows-latest` runner. The throwaway scripts lived outside the repo; this file keeps what they measured and what was decided.

## Task 1: Tools

| Item | Pinned |
|---|---|
| Python | 3.13 (arm64 on the Mac, x64 on Windows) |
| Image stack | Pillow 13.0.0, pillow-heif 1.9.0, rawpy 0.28.0 (LibRaw 0.22.2), numpy 2.5.5 |
| UI and packaging | PySide6 6.12.1, PyInstaller 6.22.3 |
| ExifTool | 13.66. Mac: the Image-ExifTool tarball (SHA-256 `be9c8de5…3acc`). Windows: `exiftool-13.66_64.zip` (SHA-256 `b9c8cefa…788c`), with `exiftool(-k).exe` renamed to `exiftool.exe`. Both checksums match exiftool.org/checksums.txt. |
| jpegli | google/jpegli `c7d342c25d3587ac0110c915989ad94f414b6c8d`, statically linked into our own C ABI wrapper (`jw_encode`) |
| fssimu2 | gianni-rosato/fssimu2 `9883fc89c5bd2c647abe788fa29e44247d9f69d3`, built with the ziglang 0.17.1 wheel |

## Task 2: Test inputs

| Set | Contents |
|---|---|
| Generated (47 files) | 24 MP photo-like scene as JPEG q95, 16-bit PNG and TIFF; a synthetic noise scene; every format the libraries write (JPEG, PNG 8/16-bit, alpha, grey, TIFF, WebP, HEIC, AVIF, BMP, CMYK JPEG, animated GIF); a file with no extension, a non-image named `.jpg`, a truncated JPEG; orientation 1/3/6/8 for landscape and portrait JPEG and portrait HEIC; P3 JPEG and HEIC; each date field alone, `ModifyDate` alone, all dates different; GPS on land and in the ocean; UTF-8 keywords and IPTC caption; an `.xmp` sidecar; a motion photo |
| Raw samples (7 files, 194 MB, CC0 from raw.pixls.us) | Nikon NEF 45.4 MP, Canon CR3 24 MP, Sony ARW 24 MP, Fujifilm RAF 26 MP, Panasonic RW2 20 MP, iPhone DNG 12 MP, Pixel DNG 11 MP |

## Task 3: Decode, orientation and metadata round trip (53 inputs)

| Check | Result |
|---|---|
| Orientation | Upright for JPEG and HEIC at 1/3/6/8 and for raws with flip 3 and 6. The red mark sat bottom-right on every output. |
| Embedded previews | Used for Nikon (8256×5504), Canon (6000×4000) and iPhone (4032×3024). A preview takes its own EXIF Orientation when it has one, otherwise the raw's IFD0 Orientation. |
| LibRaw development | Sony, Panasonic, Fujifilm and Pixel. LibRaw keeps border pixels the camera crops: 6024×4024 vs 6000×4000, 5220×3912 vs 5184×3888, 6246×4170 vs 6240×4160. |
| Colour | P3 JPEG and HEIC keep their profile and render within 0.15/255 of the source. CMYK converted through its profile shifts at most 1.35/255. |
| Unreadable files | The non-image fails with `UnidentifiedImageError`, the truncated JPEG with `OSError`. Both are reported, none dropped. |
| Tags lost after the copy | Only structure that no longer applies to a JPEG: HEIF/QuickTime boxes, DNG calibration and strip tags, raw sub-IFDs, PNG/GIF/RIFF chunk fields, Adobe APP14. No EXIF, XMP, IPTC, GPS or MakerNotes value was lost. |
| Copy command | Needed four fixes, all now in the design: `-n` (print conversion lost precision), `-charset iptc=UTF8` plus `IPTC:CodedCharacterSet=UTF8` (UTF-8 captions turned into `?`), `-MakerNotes` (CR3 MakerNotes were dropped) and `--ICC_Profile:all` (the encoder writes the profile). |
| ExifTool errors | A wrong tag name exits 0 with only a warning, so warnings must fail the write. The Canon CR3 gives the minor warning "Adjusted MakerNotes base by 822"; its values read back intact. |
| Large MakerNotes | EXIF over 64 KB spills into a second APP1 segment. Pillow, `sips` and Quick Look still open the file, and ExifTool reads everything back. Decision: leave out the regenerated thumbnail when it would push EXIF past one 64 KB segment, so EXIF stays in one segment wherever it fits. |
| Motion photo | The MP4 survives: re-append the original trailer after the new JPEG. Its length is the sum of `DirectoryItemLength` and `Padding` of the items after the primary. The XMP group is `XMP-GContainer`. |
| Dates | ExifTool's unqualified `DateTimeOriginal` can return the XMP or IPTC value. Reads must name the group (`EXIF:DateTimeOriginal`, `XMP-exif:DateTimeOriginal`, …). |
| Adobe RGB without ICC | Some cameras signal Adobe RGB only through DCF `InteropIndex = R03`. Treating that as Adobe RGB is a standard rule, not a device rule. |

## Task 4: Encoder

| Need | pyjpegli 0.3.2 | imagecodecs 2026.11.11 (macOS arm64 wheel) | Own build of jpegli |
|---|---|---|---|
| Set distance | No, only `quality` 0–100 | Built without jpegli (`jpegli_version()` is "n/a") | Yes |
| Force 4:4:4 | No | — | Yes |
| Baseline output | Not settable | — | Yes |
| Embed ICC | No | — | Yes |
| 16-bit input | No | — | Yes |

**Decision:** build jpegli from the pinned commit behind our C wrapper, called through ctypes.

| Check (24 MP) | Result |
|---|---|
| Determinism | 8-bit and 16-bit input at distance 0.5, 1.0 and 2.0: the same SHA-256 twice in one process and once in another |
| Speed | 186–326 ms per encode |
| Quantisation tables | All 59 grid steps give distinct table sets, and the same set for every image. The fallback "a JPEG whose tables match a grid step is ours" is valid for this jpegli commit. |
| Build | Mac: clang + Ninja. Windows: MSVC through the Visual Studio generator, as jpegli's own Windows release job does; clang-cl + Ninja fails jpegli's configure (the atomics check). jpegli's configure needs a CMS, so the wrapper forces its bundled skcms. The encode output is byte-identical with skcms or lcms2. The library depends only on the C++ runtime. |

## Task 5: Metric

| Check | Result |
|---|---|
| fssimu2 vs the reference `ssimulacra2` package (3 pairs) | Differs by 0.12–1.52, always lower (stricter). The plan's ≤ 0.5 check fails. fssimu2's README reports a maximum difference of 1.90 and a rank correlation of 0.999 against libjxl. |
| Speed | 45 ms per 1024×1024 tile |
| Build | One shared library from `src/c_abi.zig`: `-mcpu=baseline` for macOS arm64, `-target x86_64-windows-gnu -mcpu=x86_64_v2` for Windows |

**Decision:** use fssimu2. The pass mark below was set with fssimu2 itself, so replacing the metric implementation means setting the pass mark again.

## Task 6: Auto search

Grid: `1.04**k` for k = −30…28, rounded to 6 decimals: 59 distances from 0.308319 to 2.998703, with 1.0 exactly on it.

| Image | Pass 85: distance, MB | Pass 90: distance, MB, worst tile | Pass 95: distance, MB, worst tile |
|---|---|---|---|
| Nikon 45 MP (preview) | 1.73, 5.40 | 0.92, 6.86, 91.9 | 0.31, 10.08, 94.4 (floor) |
| Canon 24 MP (preview) | 1.48, 3.88 | 1.22, 4.29, 90.2 | 0.31, 6.64, 95.0 (floor) |
| Sony 24 MP | 1.00, 8.01 | 0.60, 12.01, 90.0 | 0.31, 19.30, 93.5 (floor) |
| Fujifilm 26 MP | 0.96, 3.43 | 0.56, 6.18, 90.4 | 0.31, 10.95, 92.9 (floor) |
| Panasonic 20 MP | 0.68, 9.77 | 0.42, 14.79, 90.2 | 0.31, 18.24, 92.3 (floor) |
| iPhone 12 MP (preview) | 0.92, 3.58 | 0.60, 4.63, 90.3 | 0.31, 6.07, 94.0 (floor) |
| Pixel 11 MP | 0.79, 1.55 | 0.47, 2.99, 90.1 | 0.31, 4.60, 92.4 (floor) |
| Photo-like 24 MP | 1.04, 7.65 | 0.60, 11.89, 90.1 | 0.31, 19.10, 93.5 (floor) |
| Synthetic noise 24 MP | 0.56, 8.39 | 0.31, 11.57, 88.6 (floor) | 0.31, 11.57, 88.6 (floor) |
| P3 1 MP | 0.89, 0.35 | 0.65, 0.42, 90.4 | 0.31, 0.56, 94.8 (floor) |

| Check | Result |
|---|---|
| Visual check | Each image's two worst tiles, original beside the 95, 90 and 85 outputs, at 100% and 200%. Pass 85 visibly flattens fine grain (asphalt in the Sony image, paper texture in the Fujifilm one). Pass 90 keeps it, and I saw no difference from the original. |
| Butteraugli cross-check at 90 (libjxl 0.11.2 `butteraugli_main`) | Max 0.96–1.50, 3-norm 0.36–0.55 on the camera images; 2.09 on synthetic noise. I looked at the two worst Butteraugli spots of six images at 300% zoom and saw no difference from the source. The design's "Butteraugli ≤ 1.0" was stricter than what is visible, so it does not override the visual check. |
| Pass 95 | Unreachable for every image above the grid floor |
| Synthetic noise | No grid step reaches 90. The search must stop at the floor and report it. |
| Determinism | Byte-identical output in separate processes |
| B → B | Our XMP namespace `XMP-ivet` holds AppVersion, SettingsHash, Steps and ImageHash. ImageHash is ExifTool's `ImageDataHash` (SHA-256), which metadata writes don't change. Our output fed back in is recognised and passed through with the same SHA-256, also after a third-party metadata edit. |
| Time at pass 90, decode included | 3.8–8.7 s per photo; 22.4 s for the Fujifilm raw, whose development is slow |
| Peak memory, decode included | 28–44 bytes per pixel above a 40 MB process base, highest during the search (Nikon 45 MP: 1.31 GB; Sony 24 MP: 1.12 GB). Search-only runs reached 54 B/px on the 11 MP Pixel image. |

**Decisions:**
- Pass mark 90.
- Scheduler estimate 200 MB + 45 B/px, the upper bound over every run. Measure again on Windows in Phase 1.
- A 100–200 MP image would need 4.7–9.2 GB at this rate. Phase 1 has to lower the per-pixel peak before such files are safe on a 4 GB PC.

## Task 7: Packaging smoke test

| Check | macOS arm64 | Windows x64 (`windows-latest`) |
|---|---|---|
| Build | PyInstaller onedir, 152 MB | PyInstaller onedir, 234 MB (92 MB zipped). jpegli built with MSVC 19.52, fssimu2 cross-compiled by zig. |
| `--selftest` (HEIC decode, Pixel raw decode, Auto in a worker process, ExifTool, offscreen window) | Exit 0. Auto: distance 0.474642, 2.99 MB, worst tile 90.11 | Exit 0. Auto: distance 0.474642, 2.99 MB, worst tile 90.11 |
| Output bytes | Same SHA-256 as the from-source run (`5bf0d356…7807`) | Differs from macOS: 2,993,945 vs 2,993,836 bytes, with the same grid step and worst-tile score. B → B does not depend on equal bytes across machines (design §6.9). |
| GUI | Window shows the upright HEIC, the raw and the result line | Rendered offscreen; the image is in the CI artifact |
| Start time | First launch 54 s, later launches 7.7 s. The first launch of an unsigned app pays macOS's one-time scan. | 14 s for the whole selftest, launch included |

## Open items for Phase 1

- Convert HEIF colour given as `nclx` (no ICC) into an equivalent ICC profile.
- Add an Ultra HDR (gain map) fixture.
- Measure memory and time on Windows, and build fssimu2 for both `x86_64` baseline and `x86_64_v3` with selection at run time.
- Keep C++ objects with destructors out of the `setjmp`/`longjmp` span in the jpegli wrapper.
- `jpegliwrap.dll` needs MSVCP140 and VCRUNTIME140. The CI runner has them installed, so the selftest doesn't show whether the bundle carries them. Link the MSVC runtime statically and check the DLL's imports in CI.

## Phase 1 exit check: memory and time

`tools/measure.py` runs the default settings (Auto, Classic frame, stamp) on each sample in a fresh process, after the tests in CI (run 48080048543). Peak is the process's peak working set on Windows and peak resident size on macOS.

| Sample | Windows x64, 4 cores (CI) | macOS arm64 (CI) |
|---|---|---|
| Pixel DNG 11.4 MP, developed 16-bit | 5.7 s, 277 MB | 6.4 s, 665 MB |
| Ultra HDR JPEG 12.5 MP, Display P3 | 9.2 s, 256 MB | 10.3 s, 454 MB |
| Sony ARW 24.3 MP, developed 16-bit | 9.4 s, 521 MB | 11.0 s, 1058 MB |
| Nikon NEF 45.7 MP, full-size preview | 11.9 s, 648 MB | 13.5 s, 923 MB |
| JPEG 108 MP | 21.7 s, 1466 MB | 21.8 s, 2147 MB |

**Decisions:**
- The first measurement put developed 16-bit raws above the estimate (Sony 1.84 GB on macOS, 77 B/px): Auto's 16-to-8-bit conversion made two whole-image `uint32` temporaries, candidate decodes made an extra copy, the old-tool check made a `float64` gray copy of the whole photo, and the decoded image stayed alive beside the framed one. With those removed the Sony peak is 1.07 GB on the same Mac, and every output is identical.
- macOS keeps freed memory resident: each worker holds about 280 MB whatever the photo, then up to 35 B/px for a developed 16-bit raw and about 14 B/px for an 8-bit photo. Windows returns freed memory: 45 MB, then up to 22 B/px.
- Scheduler estimate per OS: 120 MB + 25 B/px on Windows, 320 MB + 40 B/px elsewhere. CI fails when a sample exceeds it.
- A 108 MP photo needs 1.5 GB on Windows, so it fits a 4 GB PC running it alone.

## Phase 2 exit check

Run 2026-12-09 on the Mac: `python -m app.ui.app Family Metadata Raws` (51 photos: two family trips, the metadata fixtures and nine raws), driven through computer use.

| Step | Result |
|---|---|
| Click IMG_2100, then click IMG_2106 | 7 selected, both ends included |
| Set place on them: typed "Mahabaleshwar, Ma" | One town offered, "Mahabaleshwar, Maharashtra"; the 7 photos read "You set it" |
| App killed, then relaunched | The place was still set |
| Folders view | Day 1 reads "Mahabaleshwar, Maharashtra + 1 more", set by "Several" |
| Places view | "Added by you" has it on 7 photos; "Found in the photos" has it on the 2 photos without GPS that borrowed it |
| Frame set to Mat, then Start | 51 processed, 1 file copied, 212 MB to 80 MB, 31 s. Three notes: two gain maps dropped, one DNG decoder warning |
| Outputs, read with `exiftool -a` | IMG_2100: `IPTC:City` and `XMP-photoshop:City` hold the place; GPS, `DateTimeOriginal`, Make and Model kept; 384×512 became 408×536 with the mat. IMG_2111 (no GPS) carries the borrowed place. The stamp reads "© RVM / Mahabaleshwar, Maharashtra / 2 Nov 2024". |

**Fixed during the check:**
- Photos that borrowed a place lost it when their GPS neighbour was given a place by the user. Such a photo now still lends, and lends the place it shows, so the borrower matches the photos around it.
- Overrides were saved only when the app closed cleanly, so a crash or power cut lost every place set since launch. The session now saves after each change.
- The view switch and the date dialog's tabs ignored a press that checked the button without a click (a screen reader's press). They now follow the button's checked state.
- The Set place dialog kept its height when the list shrank, and spread the gap between its title, intro and box. It now follows the list, with its top kept still.
- Town search found nothing once a comma was typed ("Pune, Ma"). Text after the comma now narrows by region and country, and one keystroke's search reads at most 2,000 rows (36 ms for the worst case on this Mac, against 314 ms before).
- A place every photo of which was guessed read "From GPS · 2 guessed". It now reads "Guessed from a nearby photo".

**Not driven through computer use:** picking a row in a list or tree, the time-shift spin boxes, and accepting a guess. Background clicks reach Qt item views as accessibility presses, which do not select a row, and full-screen control needs approval while Niraj is away. The view tests cover these paths (`test_set_place_dialog_*`, `test_folder_set_place_and_inheritance`, `test_set_date_typed_and_shift`, the Places tests).
