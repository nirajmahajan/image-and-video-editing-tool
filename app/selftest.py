"""Checks the app from the inside, as packaged: `--selftest OUT.json` writes what works and exits 1 when a part fails.

Everything it makes goes in OUT's folder; nothing touches the user's own app data.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from app import __version__

_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def _installed_version(_folder: Path) -> str | None:
    from app.updates import installed_version

    return installed_version()


def _update(_folder: Path) -> str | None:
    from app.updates import download_update

    return download_update()


def _exiftool(_folder: Path) -> str:
    from app.core.exiftool import ExifTool

    with ExifTool() as et:
        return et.run("-ver").strip()


def _places(folder: Path) -> list[str]:
    from app.core.place_index import PlaceIndex

    towns = PlaceIndex(folder / "places.sqlite")
    towns.build()
    return towns.search("Pune", "IN", limit=1)


def _auto(folder: Path) -> dict[str, Any]:
    """One generated photo through the whole batch, Auto search included, in a worker process."""
    from app.cli.main import main as batch

    photos, out = folder / "photos", folder / "photos (processed)"
    photos.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(7)
    ramp = np.linspace(40, 215, 1600, dtype=np.float32)[None, :, None]
    pixels = np.clip(ramp + rng.normal(0, 18, (1200, 1600, 3)), 0, 255).astype(np.uint8)
    source = photos / "generated.jpg"
    exif = Image.Exif()
    exif[0x8769] = {0x9003: "2024:11:01 09:30:00"}  # DateTimeOriginal
    Image.fromarray(pixels).save(source, quality=97, exif=exif)
    code = batch(["process", str(photos), "--out", str(out)])
    made = out / "generated.jpg"
    if code != 0 or not made.is_file():
        raise RuntimeError(f"the batch exited with {code} and made {sorted(p.name for p in out.glob('*'))}")
    return {"bytes_in": source.stat().st_size, "bytes_out": made.stat().st_size}


def _video(folder: Path) -> dict[str, Any]:
    from app.video.ffmpeg import ffmpeg_path
    from app.video.probe import probe

    clip = folder / "clip.mp4"
    sources = ["-f", "lavfi", "-i", "testsrc=duration=1:size=320x240:rate=25", "-f", "lavfi", "-i", "sine=duration=1"]
    subprocess.run([str(ffmpeg_path()), "-v", "error", "-y", *sources, "-c:v", "libx264", "-c:a", "aac", "-shortest",
                    str(clip)], check=True, capture_output=True, creationflags=_NO_WINDOW)
    info = probe(clip)
    return {"size": [info.width, info.height], "seconds": round(info.duration, 2), "audio": info.has_audio}


def _sound(_folder: Path) -> str:
    import sounddevice

    return sounddevice.get_portaudio_version()[1]


def _window(folder: Path) -> str:
    """The main window drawn off screen, to look at: fonts, icons and the style sheet as packaged."""
    from PySide6.QtCore import QCoreApplication

    from app.ui.app import opened_window, start_app

    app = start_app(sys.argv[:1])
    with opened_window(folder / "app") as window:
        window.resize(1280, 800)
        window.show()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            QCoreApplication.processEvents()
            time.sleep(0.02)
        shot = folder / "window.png"
        window.grab().save(str(shot))
        window.close()
        app.processEvents()
    return str(shot)


CHECKS: tuple[tuple[str, Callable[[Path], Any]], ...] = (
    ("installed_version", _installed_version),
    ("exiftool", _exiftool),
    ("places", _places),
    ("auto", _auto),
    ("video", _video),
    ("sound", _sound),
    ("window", _window),
)


def run(out: Path) -> int:
    folder = out.resolve().parent / "selftest"
    folder.mkdir(parents=True, exist_ok=True)
    os.environ["IVET_APP_DIR"] = str(folder / "app")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    checks = list(CHECKS)
    if os.environ.get("IVET_UPDATE_SOURCE"):
        checks.insert(1, ("update", _update))
    report: dict[str, Any] = {"version": __version__, "executable": sys.executable}
    errors: dict[str, str] = {}
    for name, check in checks:
        start = time.monotonic()
        try:
            report[name] = check(folder)
        except Exception:  # every part is checked and reported, whichever fails
            errors[name] = traceback.format_exc(limit=4)
        report.setdefault("seconds", {})[name] = round(time.monotonic() - start, 2)
    report["errors"] = errors
    part = out.with_name(out.name + ".part")
    part.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    part.replace(out)  # whole, for a caller waiting for the file to appear
    return 1 if errors else 0
