"""Downloads the pinned ExifTool, place database, fonts and ffmpeg into app/_vendor/."""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / "app" / "_vendor"
DOWNLOADS = ROOT / "build" / "downloads"

NOTO = "https://raw.githubusercontent.com/notofonts/notofonts.github.io/265bd13935d6ceead9fd47043e435612dccb7efa/fonts"
OFL = "https://raw.githubusercontent.com/notofonts"
# A month-end build: BtbN keeps those, and deletes the daily ones after about two weeks.
FFMPEG = "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45"
# Martin Riedl's static, GPL macOS builds; a versioned folder, which stays.
FFMPEG_MAC = "https://ffmpeg.martin-riedl.de/download/macos/arm64/1795207104_9.1"


def unpack_exiftool_tar(archive: Path, dest: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp, tarfile.open(archive) as tar:
        tar.extractall(tmp, filter="data")
        top = Path(tmp) / "Image-ExifTool-13.66"
        shutil.copy2(top / "exiftool", dest / "exiftool")
        shutil.copytree(top / "lib", dest / "lib")


def unpack_exiftool_zip(archive: Path, dest: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(archive) as z:
        z.extractall(tmp)
        top = Path(tmp) / "exiftool-13.66_64"
        shutil.copy2(top / "exiftool(-k).exe", dest / "exiftool.exe")
        shutil.copytree(top / "exiftool_files", dest / "exiftool_files")


def unpack_geolocation(archive: Path, dest: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(archive) as z:
        z.extractall(tmp)
        shutil.copytree(Path(tmp) / "Geolocation500", dest, dirs_exist_ok=True)


def unpack_ffmpeg_zip(archive: Path, dest: Path) -> None:
    """ffmpeg.exe and ffprobe.exe with the libraries they share, and the licence they are distributed under."""
    needed = {"bin/ffmpeg.exe", "bin/ffprobe.exe", "LICENSE.txt"}
    with zipfile.ZipFile(archive) as z:
        for member in z.infolist():
            inner = member.filename.partition("/")[2]
            if inner in needed or (inner.startswith("bin/") and inner.endswith(".dll")):
                with z.open(member) as src, (dest / Path(inner).name).open("wb") as out:
                    shutil.copyfileobj(src, out)
                needed.discard(inner)
    if needed:
        sys.exit(f"{archive.name}: missing {', '.join(sorted(needed))}")


def unpack_mac_tool(name: str) -> Callable[[Path, Path], None]:
    """One static macOS program from its zip; it may link only to the system's own libraries."""

    def unpack(archive: Path, dest: Path) -> None:
        with zipfile.ZipFile(archive) as z:
            member = next(m for m in z.namelist() if Path(m).name == name)
            (dest / name).write_bytes(z.read(member))
        (dest / name).chmod(0o755)
        links = subprocess.run(["otool", "-L", str(dest / name)], capture_output=True, text=True, check=True).stdout
        foreign = [line.split()[0] for line in links.splitlines()[1:]
                   if not line.strip().startswith(("/usr/lib/", "/System/Library/"))]
        if foreign:
            sys.exit(f"{name} links to libraries outside macOS: {', '.join(foreign)}")

    return unpack


def copy_as(name: str) -> Callable[[Path, Path], None]:
    return lambda archive, dest: shutil.copy2(archive, dest / name)


@dataclass(frozen=True)
class Asset:
    folder: str
    url: str
    sha256: str
    unpack: Callable[[Path, Path], None]
    platform: str | None = None


ASSETS = (
    Asset("exiftool", "https://sourceforge.net/projects/exiftool/files/Image-ExifTool-13.66.tar.gz/download",
          "be9c8de50a16c122b19737d3793db9c4b8846aaaa6443f75ad358e3b405e3acc", unpack_exiftool_tar, "darwin"),
    Asset("exiftool", "https://sourceforge.net/projects/exiftool/files/exiftool-13.66_64.zip/download",
          "b9c8cefa6884698f645bca9f676596c9f06840b25261f43f32dd2b823856788c", unpack_exiftool_zip, "win32"),
    Asset("geo", "https://exiftool.org/Geolocation500-20261203.zip",
          "af1ff58947ec6215e6fd57d4df3587679101c747751d8a523d98a587d6fb4abf", unpack_geolocation),
    Asset("fonts", f"{NOTO}/NotoSans/hinted/ttf/NotoSans-Regular.ttf",
          "478c558ea716033cd60c03438f628dfa75694dcf6b5f6d505a2f05fd2b4f3823", copy_as("NotoSans-Regular.ttf")),
    Asset("fonts", f"{NOTO}/NotoSans/hinted/ttf/NotoSans-Bold.ttf",
          "1df075a380fc7cb898acf64c1f7b3b4dd780de3caa860178bf929de35817a913", copy_as("NotoSans-Bold.ttf")),
    Asset("fonts", f"{NOTO}/NotoSansDevanagari/hinted/ttf/NotoSansDevanagari-Regular.ttf",
          "4e3c66638958c3e2ab5d37f47a8deb89fffeb7be9985c665a519bbc7ba762313",
          copy_as("NotoSansDevanagari-Regular.ttf")),
    Asset("fonts", f"{NOTO}/NotoSansDevanagari/hinted/ttf/NotoSansDevanagari-Bold.ttf",
          "6a09c8d797cfc803d32cdc731e809424d74cbaff59f503de34ade421a08e5bc2",
          copy_as("NotoSansDevanagari-Bold.ttf")),
    Asset("fonts", f"{OFL}/latin-greek-cyrillic/ffaec0a756877220dbf718ce08b8479a0be82479/OFL.txt",
          "cee9892f9f0cc8fe882c9e9537ee6a89621d86ee7ceaf70b02e2b2b1c25c061a", copy_as("OFL-NotoSans.txt")),
    Asset("fonts", f"{OFL}/devanagari/7810f785f3e530048852cd14c226e8b3d3b4654f/OFL.txt",
          "a216f6f8d85c7228093e0ee5e258d9d377e6671f68acb4db1930b29583d0f331",
          copy_as("OFL-NotoSansDevanagari.txt")),
    Asset("ffmpeg", f"{FFMPEG}/ffmpeg-n9.1-7-gb19b76de55-win64-gpl-shared-9.1.zip",
          "65b78c3dd8e2885e1ac98f8ff39ae04fde4d88e9373fe30f24b87a4644ff3df4", unpack_ffmpeg_zip, "win32"),
    Asset("ffmpeg", f"{FFMPEG_MAC}/ffmpeg.zip",
          "1f66e9a690a7f1c9e60b012379f8869c11818d1797f45b21dbb2f2564ba61ae1", unpack_mac_tool("ffmpeg"), "darwin"),
    Asset("ffmpeg", f"{FFMPEG_MAC}/ffprobe.zip",
          "6ef2df5f575042923a28537ab37adf936f28bf3e7b85de23a1447ed447ec1dbd", unpack_mac_tool("ffprobe"), "darwin"),
)


TAG_RULES_VERSION = "1"


def write_tag_rules(exiftool_dir: Path) -> None:
    """(group, tag) pairs ExifTool writes back when copying into a JPEG; used by app/core/metadata.py."""
    windows = sys.platform == "win32"
    cmd = [str(exiftool_dir / "exiftool.exe")] if windows else ["/usr/bin/perl", str(exiftool_dir / "exiftool")]

    def copyable(group: str, tables: str) -> list[list[str]]:
        xml = subprocess.run([*cmd, "-f", "-listx", group], capture_output=True, check=True).stdout.decode("utf-8")
        pairs = set()
        for table in re.finditer(r"<table name='([^']+)'[^>]*?\bg1='([^']+)'[^>]*>(.*?)</table>", xml, re.S):
            if not re.fullmatch(tables, table.group(1)):
                continue
            for tag in re.finditer(r"<tag ([^>]*)>", table.group(3)):
                attrs = dict(re.findall(r"(\w+)='([^']*)'", tag.group(1)))
                flags = set(attrs.get("flags", "").split(","))
                if attrs.get("writable") == "true" and not {"Unsafe", "Protected"} & flags:
                    pairs.add((attrs.get("g1", table.group(2)), attrs["name"]))
        return [list(p) for p in sorted(pairs)]

    rules = {"exif": copyable("-EXIF:All", r"(Exif|GPS)::Main"), "maker_notes": copyable("-MakerNotes:All", r".+")}
    (exiftool_dir / "tag_rules.json").write_text(json.dumps(rules, separators=(",", ":")), encoding="utf-8")


def read_url(url: str, tries: int = 4, wait_s: float = 15) -> bytes:
    """The body at `url`. A tag's build can't reuse the branch's downloads, so a host that times out is tried again."""
    request = urllib.request.Request(url, headers={"User-Agent": "ivet-fetch"})
    for attempt in range(1, tries + 1):
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return response.read()
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == tries:
                raise
        except (OSError, http.client.HTTPException):
            if attempt == tries:
                raise
        print(f"retrying {url} ({attempt} of {tries - 1})", flush=True)
        time.sleep(wait_s * attempt)
    raise AssertionError("unreachable")


def download(asset: Asset) -> Path:
    cached = DOWNLOADS / asset.sha256
    if cached.exists() and hashlib.sha256(cached.read_bytes()).hexdigest() == asset.sha256:
        return cached
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    print(f"downloading {asset.url}", flush=True)
    data = read_url(asset.url)
    digest = hashlib.sha256(data).hexdigest()
    if digest != asset.sha256:
        sys.exit(f"{asset.url}: SHA-256 {digest}, expected {asset.sha256}")
    cached.write_bytes(data)
    return cached


def main() -> None:
    wanted = [a for a in ASSETS if a.platform in (None, sys.platform)]
    stamp = hashlib.sha256(("".join(a.sha256 for a in wanted) + TAG_RULES_VERSION).encode()).hexdigest()
    marker = VENDOR / ".stamp"
    if marker.exists() and marker.read_text() == stamp:
        print("app/_vendor is up to date")
        return
    archives = [(a, download(a)) for a in wanted]
    shutil.rmtree(VENDOR, ignore_errors=True)
    for asset, archive in archives:
        dest = VENDOR / asset.folder
        dest.mkdir(parents=True, exist_ok=True)
        asset.unpack(archive, dest)
    write_tag_rules(VENDOR / "exiftool")
    marker.write_text(stamp)
    print(f"unpacked {len(wanted)} assets into app/_vendor")


if __name__ == "__main__":
    main()
