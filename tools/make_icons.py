"""Writes the app icon, drawn from app/ui/assets/app-icon.svg, as app.ico (Windows) and app.icns (macOS)."""

from __future__ import annotations

import io
import os
import sys
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QGuiApplication, QImage

from app.ui.theme import APP_ICON_SIZES, app_icon_image

ICNS_SIZES = (16, 32, 64, 128, 256, 512, 1024)


def _pil(img: QImage) -> Image.Image:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buffer, "PNG")
    return Image.open(io.BytesIO(buffer.data().data())).convert("RGBA")


def write_icons(out: Path) -> tuple[Path, Path]:
    out.mkdir(parents=True, exist_ok=True)
    ico, icns = out / "app.ico", out / "app.icns"
    windows = [_pil(app_icon_image(s)) for s in APP_ICON_SIZES]
    windows[-1].save(ico, sizes=[(s, s) for s in APP_ICON_SIZES], append_images=windows[:-1])
    mac = [_pil(app_icon_image(s)) for s in ICNS_SIZES]
    mac[-1].save(icns, append_images=mac[:-1])
    return ico, icns


if __name__ == "__main__":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QGuiApplication(sys.argv[:1])
    for path in write_icons(Path(sys.argv[1])):
        print(path)
