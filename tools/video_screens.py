"""Renders the real Videos workspace in its main states, for review.

Saves build/screens/videos-<state>.png at 1440×900 and the editing state again at the 1180×700 minimum.
Takes a folder of videos; the first three are used.
    .venv/bin/python tools/video_screens.py <folder of videos> [--scale 2]
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "screens"
SIZES = {"": (1440, 900), "-1180x700": (1180, 700)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--scale", type=float, default=1.0)
    args = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["QT_SCALE_FACTOR"] = str(args.scale)
    sys.path.insert(0, str(ROOT))

    from PySide6.QtCore import QEvent, QPoint
    from PySide6.QtGui import QPainter
    from PySide6.QtWidgets import QApplication

    from app.core.exiftool import ExifTool
    from app.core.thumbs import ThumbCache
    from app.ui.theme import QSS
    from app.ui.videos import VideoDoneDialog
    from app.ui.window import MainWindow
    from app.ui.workers import BatchWorker, PreviewWorker, SessionWorker, ThumbLoader, VideoRun
    from app.video.model import Crop, RenderResult, TitleCard
    from app.workspace.prefs import Prefs
    from app.workspace.session import Session

    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)
    OUT.mkdir(parents=True, exist_ok=True)
    suffix = "" if args.scale == 1 else f"@{args.scale:g}x"
    videos_in = sorted(p for p in args.folder.iterdir() if p.suffix.lower() in {".mp4", ".mov"})[:3]

    def pump() -> None:
        """Handles events, then sleeps so the worker threads get Python's lock."""
        app.processEvents()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        time.sleep(0.01)

    def wait(condition: Callable[[], object], timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > deadline:
                raise SystemExit("timed out")
            pump()

    def settle(seconds: float = 0.5) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            pump()

    def save(w, name: str) -> None:
        settle()
        w.grab().save(str(OUT / f"videos-{name}{suffix}.png"))
        print("saved", name)

    with tempfile.TemporaryDirectory() as tmp, ExifTool() as et:
        worker = SessionWorker(lambda: Session(et, Path(tmp), Prefs()))
        thumbs, previews = ThumbLoader(ThumbCache(Path(tmp) / "thumbs")), PreviewWorker()
        window = MainWindow(worker, thumbs, previews, BatchWorker())
        window.resize(*SIZES[""])
        window.show()
        window.show_workspace(1)
        ws = window.videos
        save(window, "empty")

        ws.add_videos_from(videos_in)
        ws.list.setCurrentRow(0)
        ws.insert_card(TitleCard("Goa, December 2024", "Day 1 at the beach"))
        ws.list.setCurrentRow(0)
        wait(lambda: ws.view.image is not None and all(c.src in ws.thumb_cache for c in ws.clips()))
        ws.seek(2.0)
        ws.start_here.click()
        ws.seek(6.5)
        ws.end_here.click()
        ws.seek(3.2)
        ws.crop_button.setChecked(True)
        info = ws.infos[ws.clips()[0].src]
        w, h = info.width, info.height
        ws._cropped(Crop(w // 16 * 2, h // 20 * 2, w * 3 // 8 * 2, h * 2 // 5 * 2))
        settle(1.0)
        for size_name, size in SIZES.items():
            window.resize(*size)
            save(window, f"editing{size_name}")
        window.resize(*SIZES[""])

        ws.list.setCurrentRow(1)
        save(window, "card")

        ws.list.setCurrentRow(2)
        wait(lambda: ws.view.image is not None)
        ws.bottom.setCurrentIndex(1)
        ws._show_progress("Finding the best quality", 0.34, 0, 1)
        save(window, "running")
        ws.bottom.setCurrentIndex(0)

        dst = Path(tmp) / "out" / "Beach walk and 2 more.mp4"
        run = VideoRun((RenderResult(dst, 23, 95.6, 152_000_000, 31_400_000, 21.5, ()),), dst.parent, 96.0, False,
                       None)
        dialog = VideoDoneDialog(window, run)
        dialog.show()
        settle()
        picture = window.grab()
        painter = QPainter(picture)
        painter.drawPixmap(dialog.pos() - window.mapToGlobal(QPoint(0, 0)), dialog.grab())
        painter.end()
        picture.save(str(OUT / f"videos-done{suffix}.png"))
        print("saved done")
        dialog.close()
        window.close()
        worker.close()
        thumbs.stop()
        previews.stop()


if __name__ == "__main__":
    main()
