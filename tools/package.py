"""Builds the packaged app and its installers.

  package.py build              PyInstaller: dist/ImageVideoTool (Windows) or dist/ImageVideoTool.app (macOS)
  package.py selftest OUT.json  runs the built app's selftest; fails when any part does
  package.py selftest-packed OUT.json   the same, on the Mac app in the portable zip that `pack` made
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
PACK_TITLE = "Image and Video Tool"  # vpk puts the title into XML without escaping it, so it can't hold "&"
BUNDLE_ID = "io.github.nirajmahajan.imagevideotool"
ICONS = ROOT / "build" / "icons"
DIST = ROOT / "dist"
RELEASES = ROOT / "build" / "releases"
MAC = sys.platform == "darwin"
REPO = "https://github.com/nirajmahajan/image-and-video-editing-tool"
# The packaged app's selftest runs on the system's own Qt platform, which loads the platform plugin users need and
# renders with the system's fonts; offscreen on Windows finds no fonts and draws boxes.
NATIVE_QT = {"QT_QPA_PLATFORM": "cocoa" if MAC else "windows"}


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


def packed_mac_exe() -> Path:
    """The app inside the portable zip vpk made, as signed by vpk; ditto keeps the bundle's symlinks and signature."""
    unpacked = ROOT / "build" / "portable"
    shutil.rmtree(unpacked, ignore_errors=True)
    subprocess.run(["ditto", "-x", "-k", str(RELEASES / f"{NAME}-osx-Portable.zip"), str(unpacked)], check=True)
    return next(unpacked.glob("*.app")) / "Contents" / "MacOS" / NAME


def selftest(out: Path, exe: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    code = subprocess.run([str(exe), "--selftest", str(out)], env={**os.environ, **NATIVE_QT}, timeout=600).returncode
    report = json.loads(out.read_text(encoding="utf-8"))
    print(json.dumps(report, indent=1))
    if code or report["errors"]:
        sys.exit(f"The built app's selftest failed with exit code {code}")


def previous(releases: Path = RELEASES) -> None:
    token = ["--token", os.environ["GITHUB_TOKEN"]] if os.environ.get("GITHUB_TOKEN") else []
    subprocess.run(["vpk", "download", "github", "--repoUrl", REPO, *token, "--outputDir", str(releases)], check=True)


def pack(version: str, releases: Path = RELEASES) -> None:
    """Installer and update packages for `version`; a full package of an earlier version in `releases` adds a delta."""
    args = ["--packId", NAME, "--packVersion", version, "--packTitle", PACK_TITLE, "--packDir", str(built_app()),
            "--outputDir", str(releases)]
    env = dict(os.environ)
    if MAC:
        # vpk adds its updater to the bundle, which breaks PyInstaller's signature; "-" signs it again, ad hoc.
        args += ["--mainExe", NAME, "--signEntitlements", str(ROOT / "packaging" / "app.entitlements")]
        env["VPK_SIGN_APP_IDENTITY"] = "-"
    else:
        args += ["--mainExe", f"{NAME}.exe", "--runtime", "win-x64", "--icon", str(ICONS / "app.ico"),
                 "--shortcuts", "Desktop,StartMenuRoot", "--noPortable"]
    subprocess.run(["vpk", "pack", *args], check=True, env=env)


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["build"]:
            print(build())
        case ["selftest", out]:
            selftest(Path(out), built_exe())
        case ["selftest-packed", out]:
            selftest(Path(out), packed_mac_exe())
        case ["previous"]:
            previous()
        case ["pack", version]:
            pack(version)
        case _:
            sys.exit(__doc__)
