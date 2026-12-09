# Image & Video Tool

Stamps the date, place and owner on photos, frames them and makes them smaller without a visible difference, keeping every piece of their metadata. It also trims, crops, joins and compresses videos.

## Install on Windows

Once, on a new PC:

1. **Smart App Control** (Windows 11 only): open Start, type `Smart App Control`, open it and choose **Off**. The app is not code-signed, and Smart App Control blocks unsigned apps. Windows cannot turn it back on without a reset.
2. Download **`ImageVideoTool-win-Setup.exe`** from the [latest release](https://github.com/nirajmahajan/image-and-video-editing-tool/releases/latest).
3. Open it. When Windows says "Windows protected your PC", click **More info**, then **Run anyway**.

The app installs for this Windows user only, with no administrator password. It adds icons to the Start menu and the desktop, then opens.

**Updates** come by themselves: the app checks for a new version each time it opens and downloads it in the background. A blue line under the top bar says when it is ready, and the new version opens the next time you start the app.

**Uninstall** from Settings › Apps › Installed apps › Image and Video Tool. The remembered places and settings stay in `%LOCALAPPDATA%\image-and-video-editing-tool` until you delete that folder.

## Install on a Mac (Apple silicon)

1. Download **`ImageVideoTool-osx-Setup.pkg`** from the [latest release](https://github.com/nirajmahajan/image-and-video-editing-tool/releases/latest) and open it.
2. macOS refuses it the first time, because it is not signed. Open System Settings › Privacy & Security, scroll down, click **Open Anyway** and confirm.

## Run from source

```bash
uv sync
uv run python native/build.py
uv run python tools/fetch.py
uv run ivet-gui
```

## Release a new version

1. Set the new version in `app/__init__.py`, for example `__version__ = "0.2.0"`, then commit and push.
2. Tag that commit and push the tag:

   ```bash
   git tag v0.2.0
   git push origin v0.2.0
   ```

GitHub Actions runs the tests on Windows and macOS, builds both installers, checks that the Windows one installs and updates, and publishes the release. Installed apps download it the next time they open.

## Licence

GPL-3.0. The bundled ffmpeg and x265 require it.
