"""Builds the packaged app and its installers.

  package.py build              PyInstaller: dist/ImageVideoTool (Windows) or dist/ImageVideoTool.app (macOS)
  package.py selftest OUT.json  runs the built app's selftest; fails when any part does
  package.py previous           vpk: the latest published release into build/releases, so the next pack adds a delta
  package.py pack VERSION       vpk: installer and update packages for VERSION into build/releases
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "ImageVideoTool"  # Velopack installs into %LocalAppData%\ImageVideoTool, apart from the app's own data
TITLE = "Image & Video Tool"
BUNDLE_ID = "io.github.nirajmahajan.imagevideotool"
ICONS = ROOT / "build" / "icons"
DIST = ROOT / "dist"
RELEASES = ROOT / "build" / "releases"


MAC = sys.platform == "darwin"
REPO = "https://github.com/nirajmahajan/image-and-video-editing-tool"


def built_app() -> Path:
    return DIST / (f"{NAME}.app" if MAC else NAME)


def built_exe() -> Path:
    return built_app() / "Contents" / "MacOS" / NAME if MAC else built_app() / f"{NAME}.exe"


def build() -> Path:
    subprocess.run([sys.executable, str(ROOT / "tools" / "make_icons.py"), str(ICONS)], check=True,
                   env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    shutil.rmtree(DIST, ignore_errors=True)
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(DIST),
                    "--workpath", str(ROOT / "build" / "pyinstaller"), str(ROOT / "packaging" / "app.spec")],
                   check=True, env={**os.environ, "IVET_ICON_DIR": str(ICONS)})
    return built_app()


def selftest(out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    code = subprocess.run([str(built_exe()), "--selftest", str(out)], timeout=600).returncode
    report = json.loads(out.read_text(encoding="utf-8"))
    print(json.dumps(report, indent=1))
    if code or report["errors"]:
        sys.exit(f"The built app's selftest failed with exit code {code}")


def previous(releases: Path = RELEASES) -> None:
    subprocess.run(["vpk", "download", "github", "--repoUrl", REPO, "--outputDir", str(releases)], check=True)


def pack(version: str, releases: Path = RELEASES) -> None:
    """Installer and update packages for `version`; a full package of an earlier version in `releases` adds a delta."""
    icon = ICONS / ("app.icns" if MAC else "app.ico")
    args = ["--packId", NAME, "--packVersion", version, "--packTitle", TITLE, "--packDir", str(built_app()),
            "--mainExe", f"{NAME}" if MAC else f"{NAME}.exe", "--icon", str(icon), "--outputDir", str(releases)]
    if MAC:
        args += ["--bundleId", BUNDLE_ID]
    else:
        args += ["--shortcuts", "Desktop,StartMenuRoot"]
    subprocess.run(["vpk", "pack", *args], check=True)


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["build"]:
            print(build())
        case ["selftest", out]:
            selftest(Path(out))
        case ["previous"]:
            previous()
        case ["pack", version]:
            pack(version)
        case _:
            sys.exit(__doc__)
