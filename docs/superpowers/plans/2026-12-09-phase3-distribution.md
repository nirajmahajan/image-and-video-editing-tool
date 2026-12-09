# Phase 3: Distribution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Dad installs the app from one `Setup.exe` on the repo's GitHub Releases page, and every later version reaches him by itself.

**Architecture:** PyInstaller `--onedir` freezes the app; Velopack's `vpk` packs that folder into an installer plus update packages; the app calls Velopack first thing at start (install hooks, applying a downloaded update) and checks GitHub Releases in the background once the window is up. One CI workflow builds and tests the installers on every push and publishes them when a `v*` tag is pushed.

**Tech Stack:** PyInstaller 6.22.3, Velopack 1.2.161 (`velopack` Python package and the `vpk` .NET tool), GitHub Actions, GitHub Releases.

**Spec:** `docs/superpowers/specs/2026-12-08-image-video-tool-design.md` §7 (Updates), §9 (Packaging and distribution), §11 (phase 3 exit: "Windows installer and update tested in CI; the father installs it").

**Execution:** native, by me (the user said "Start on your own").

## Global Constraints

- Free only: no paid signing, no paid hosting. GitHub Releases on the public repo hosts the downloads.
- Windows x64 and macOS arm64.
- The installer needs no admin rights, installs per user, adds Start-menu and desktop icons, and opens the app.
- Updates download in the background and apply at the next start, with a banner saying so. No prompts after the first install.
- `freeze_support()` comes first in `main`.
- Python, ExifTool, jpegli, fssimu2, fonts, the place database and ffmpeg are all inside the package.
- Licence GPL-3.0.

## Decisions taken here

| Decision | Choice | Reason |
|---|---|---|
| Velopack package id | `ImageVideoTool` | Velopack installs into `%LocalAppData%\<packId>`. The app keeps its data in `%LocalAppData%\image-and-video-editing-tool`, so the two must differ or an uninstall would delete the user's places and caches. |
| Version source | `app/__init__.py` `__version__`, read by `pyproject.toml` through Hatch | One place to bump. The release job refuses a tag that differs from it. |
| Update source | GitHub Releases of `nirajmahajan/image-and-video-editing-tool`; `IVET_UPDATE_SOURCE` (a folder or URL) replaces it | CI installs and updates from a local folder; the variable sits beside `IVET_APP_DIR`. |
| Running from source | No Velopack calls at all | `uv run` on Niraj's Mac must not try to update itself. |
| Checking the frozen app | `--selftest OUT.json` on the app's own exe | The windowed exe has no console. CI runs it on the raw build, the installed app and the updated app. |
| Banner | One line under the top bar: "Version X is ready. It opens the next time you start the app." with a close button | Spec §7 Updates. |
| App icon | One SVG in `app/ui/assets`, rendered to `.ico` and `.icns` at build time | The window and the installer show the same icon; no binary icons in git. |
| Where Velopack starts | `packaging/start.py`, after `freeze_support()` and before the window's imports | A silent install runs the app once with `--veloapp-install` and allows it 30 seconds. |
| Mac signature | `vpk pack` with `VPK_SIGN_APP_IDENTITY=-` and `packaging/app.entitlements` | vpk adds its updater to the `.app`, which breaks PyInstaller's ad-hoc signature; with no identity vpk signs nothing. |
| Mac ffmpeg | Martin Riedl's static 9.1 build, SHA-256 pinned, checked with `otool -L` | Homebrew's is not static, and a Mac app opened from Finder has no Homebrew on its PATH. |
| Windows packages | `--runtime win-x64`, no portable zip | Without the runtime vpk ships the x86 updater; Dad installs with Setup.exe only. |
| Publishing | One job uploads Windows as a draft, then the Mac packages with `--merge --publish` | Two jobs creating the same release at once is not safe. |

## Review Focus

- **No internet on Dad's PC at launch:** the app opens normally and says nothing; the check runs again at the next launch.
- **Uninstall or update keeps the user's data:** places set by hand, prefs and caches live outside the install folder and survive an update.
- **A batch is running when the update finishes downloading:** nothing restarts; the banner only says the new version opens next time.
- **The installed app spawns worker processes:** a frozen Auto encode in a `spawn` worker must work, or every Start fails.
- **Console windows:** no console flashes up from ExifTool, ffmpeg or the workers in the windowed app.

---

### Task 1: One version, and the packaging dependencies

**Files:**
- Modify: `pyproject.toml`, `uv.lock`

- [ ] `pyproject.toml`: `dynamic = ["version"]`, `[tool.hatch.version] path = "app/__init__.py"`; add `velopack==1.2.161` to dependencies and `pyinstaller==6.22.3` to the dev group; `uv lock`.
- [ ] `uv sync`, full suite green.

### Task 2: Updates and the banner

**Files:**
- Create: `app/updates.py`, `tests/test_updates.py`
- Modify: `app/ui/app.py`, `app/ui/window.py`, `app/ui/theme.py`

**Interfaces:**
- Produces: `handle_install_events() -> None`; `download_update() -> str | None` (the version waiting for the next start, or None); `MainWindow.show_update_ready(version: str) -> None`.

- [ ] Tests: from source, both functions touch no Velopack; frozen with a fake `UpdateManager` that has an update, `download_update()` downloads it and returns its version; a pending update returns its version without a new check; an error from Velopack is logged and gives None; `IVET_UPDATE_SOURCE` is passed as the source; the banner shows the version and closes.
- [ ] Implement. `app.py`: `freeze_support()`, then `handle_install_events()`, then the window; a daemon thread runs `download_update()` and a Qt signal brings the version to the window.

### Task 3: App icon

**Files:**
- Create: `app/ui/assets/app-icon.svg`, `tools/make_icons.py`
- Modify: `app/ui/app.py` (window icon)

- [ ] Draw the icon; render it at 16–1024 px and look at every size before keeping it.
- [ ] `tools/make_icons.py OUT_DIR` writes `app.ico` (16, 24, 32, 48, 64, 128, 256) and `app.icns`.

### Task 4: Self-test of the frozen app

**Files:**
- Create: `app/selftest.py`, `tests/test_selftest.py`
- Modify: `app/ui/app.py`

**Interfaces:**
- Produces: `run(out: Path) -> int`, writing JSON with `version`, `installed_version`, `update` (when `IVET_UPDATE_SOURCE` is set), `exiftool`, `auto` (status and size of a generated photo through the real batch in a `spawn` worker), `video` (ffprobe of a clip ffmpeg made), `sound` (PortAudio version), `window` (path of an offscreen render of the main window), `errors`.

- [ ] Test runs `run()` from source and checks every key and an exit code of 0.
- [ ] `app.py`: `--selftest OUT` runs it instead of the window.

### Task 5: Freeze with PyInstaller

**Files:**
- Create: `packaging/app.spec`, `tools/package.py`

**Interfaces:**
- Produces: `tools/package.py build` writes `dist/ImageVideoTool/` (Windows) or `dist/ImageVideoTool.app` (macOS); `tools/package.py pack VERSION` runs `vpk pack` into `build/releases/`.

- [ ] Bundle `app/_native`, `app/_vendor`, `app/ui/assets`, `app/core/ivet.config`; windowed; icon from Task 3.
- [ ] Build on this Mac, run `--selftest` on the frozen app, look at the window render.

### Task 6: ffmpeg inside the Mac package

**Files:**
- Modify: `tools/fetch.py`, `.github/workflows/ci.yml`

- [ ] A pinned, SHA-256-checked macOS arm64 ffmpeg and ffprobe in `app/_vendor/ffmpeg`; CI stops installing Homebrew's.

### Task 7: CI builds, installs and updates; tags publish

**Files:**
- Create: `tools/installer_test.py`
- Modify: `.github/workflows/ci.yml`

- [ ] `package` job, Windows and macOS: build, `--selftest` on the build, `vpk pack`, upload the packages as an artifact.
- [ ] Windows: pack version A, silent install, `--selftest` on the installed app reports A; pack version B into the same folder; the installed app with `IVET_UPDATE_SOURCE` downloads B; the next start applies it; `--selftest` reports B; uninstall.
- [ ] `release` job, tags only, after `test` and `package`: refuse a tag that differs from `__version__`, then `vpk upload github` from both systems into one release.

### Task 8: Install guide and release steps

**Files:**
- Create: `README.md`

- [ ] Dad's one-time setup (Smart App Control, download `Setup.exe`, More info → Run anyway), the Mac's Open Anyway, running from source, and the release steps for Niraj.
