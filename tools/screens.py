"""Renders the real Photos workspace in the states of the Phase 2 mockups, for review beside them.

Each state is saved as build/screens/<mockup name>.png at 1440×900, and the layout states again at 1366×768 and at
the 1180×700 minimum. `--scale 2` renders at a device pixel ratio of 2, as on a Windows laptop set to 200%.
Dialogs are reached through the window's own actions and drawn over the dimmed window, as a person sees them.

Run from the repository root after the tests have built their fixtures and mockups.py its photos:
    .venv/bin/python tools/screens.py [--scale 2]
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PHOTOS = ROOT / "build" / "mockup-photos"
GENERATED = ROOT / "tests" / ".cache" / "generated"
SIZES = {"": (1440, 900), "-1366x768": (1366, 768), "-1180x700": (1180, 700)}
# (folder, capture time with a minute slot, photos, GPS fixture); a None time leaves the photos undated.
BATCH = [
    ("Diwali 2024/Day 1", "2024:11:02 09:%02d:00", 6, "metadata/gps_city.jpg"),
    ("Diwali 2024/Day 1", "2024:11:02 18:%02d:00", 5, "metadata/gps_city.jpg"),
    ("Diwali 2024/Day 1", "2024:11:02 10:%02d:00", 2, None),
    ("Diwali 2024/Day 2", "2024:11:03 07:%02d:00", 7, None),
    ("Goa trip/Beach", "2024:12:18 10:%02d:00", 6, "metadata/gps_ocean.jpg"),
    ("Goa trip/Old Goa churches", None, 3, None),
]


def make_batch(et, folder: Path, fixtures: Path) -> None:
    from PIL import Image

    pictures = sorted(PHOTOS.glob("*.png"))
    if not pictures:
        sys.exit(f"No photos in {PHOTOS}: run docs/superpowers/mockups/phase2/mockups.py first.")
    n = 0
    for sub, when, count, gps in BATCH:
        (folder / sub).mkdir(parents=True, exist_ok=True)
        for i in range(count):
            path = folder / sub / f"IMG_{2100 + n}.JPG"
            with Image.open(pictures[n % len(pictures)]) as im:
                im.convert("RGB").save(path, quality=85)
            args = ["-overwrite_original", "-IFD0:Make=Apple", f"-IFD0:Model=iPhone {15 if n % 3 else 12}"]
            if when:
                args += [f"-ExifIFD:DateTimeOriginal={when % (14 + i * 6)}", "-ExifIFD:OffsetTimeOriginal=+05:30"]
            if gps:
                args += ["-TagsFromFile", str(fixtures / gps), "-GPS:all"]
            et.run(*args, str(path))
            n += 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument("--out", type=Path, default=ROOT / "build" / "screens")
    args = parser.parse_args()
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["QT_SCALE_FACTOR"] = f"{args.scale:g}"
    sys.path.insert(0, str(ROOT))

    from PySide6.QtCore import QEvent, QPoint, Qt
    from PySide6.QtGui import QPainter
    from PySide6.QtWidgets import QApplication, QDialog

    from app.core.exiftool import ExifTool
    from app.core.thumbs import ThumbCache
    from app.ui.dialogs import Sheet
    from app.ui.theme import QSS
    from app.ui.window import MainWindow
    from app.ui.workers import BatchWorker, PreviewWorker, SessionWorker, ThumbLoader
    from app.workspace.prefs import Prefs
    from app.workspace.session import Session

    fixtures = max((d for d in GENERATED.glob("*") if (d / "MANIFEST.json").exists()),
                   key=lambda d: d.stat().st_mtime, default=None)
    if fixtures is None:
        sys.exit(f"No fixtures in {GENERATED}: run the tests once first.")
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    suffix = "" if args.scale == 1 else f"@{args.scale:g}x"
    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)
    tmp = Path(tempfile.mkdtemp(prefix="screens-"))

    def pump() -> None:
        """Handles events, then sleeps so the worker threads get Python's lock (QTest.qWait keeps it)."""
        app.processEvents()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        time.sleep(0.01)

    def wait(condition: Callable[[], object], timeout: float = 60) -> None:
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > deadline:
                raise TimeoutError("the window did not get there")
            pump()

    def settle(seconds: float = 1.2) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            pump()

    with ExifTool() as et:
        make_batch(et, tmp, fixtures)
        thumbs, previews = ThumbLoader(ThumbCache(tmp / "thumbs")), PreviewWorker()
        # One core, as on an old PC, so the run lasts while every size of the running screen is saved.
        w = MainWindow(SessionWorker(lambda: Session(et, tmp / "app", Prefs())), thumbs, previews,
                       BatchWorker(cores=1))
        w.show()

        def drawn() -> bool:
            """The shown photos have their thumbnails, and the preview shows a photo once one is chosen."""
            canvas = w.photos.canvas()
            if canvas is not None and canvas.isVisible():
                top = canvas.verticalScrollBar().value()
                if any(p not in canvas._thumbs for p in canvas._photos_in(top, top + canvas.viewport().height())):
                    return False
            picture = w.settings.picture.pixmap()
            return w.snap is None or not w.snap.photos or (picture is not None and not picture.isNull())

        def save(name: str, sizes: tuple[str, ...] = ("",)) -> None:
            for size in sizes:
                w.resize(*SIZES[size])
                settle(0.6)
                wait(drawn, 120)
                settle(0.4)
                w.grab().save(str(out / f"{name}{size}{suffix}.png"))
            w.resize(*SIZES[""])
            settle(0.3)

        shown: list[str] = []

        def draw_sheet(sheet: QDialog) -> int:
            """Stands in for `Sheet.exec`: draws the sheet over the dimmed window, then dismisses it."""
            name = shown.pop(0)
            sheet.show()
            settle(0.4)
            picture = w.grab()
            painter = QPainter(picture)
            painter.drawPixmap(sheet.pos() - w.mapToGlobal(QPoint(0, 0)), sheet.grab())
            painter.end()
            picture.save(str(out / f"{name}{suffix}.png"))
            sheet.done(QDialog.DialogCode.Rejected)
            return QDialog.DialogCode.Rejected

        Sheet.exec = draw_sheet  # type: ignore[method-assign]

        def change(action: Callable[[], object]) -> None:
            version = w.snap.version
            action()
            wait(lambda: w.snap.version > version and w.worker._ran == w.worker.submitted)
            settle()

        def click(canvas, photos) -> None:
            """Selects the photos and shows the first in the preview, as clicking them does."""
            canvas.select(photos)
            canvas._set_current(photos[0])
            settle(0.5)

        def choose_folder(folder: Path) -> None:
            tree = w.photos.tree
            items, todo = [], [tree.invisibleRootItem()]
            while todo:
                it = todo.pop()
                todo += [it.child(i) for i in range(it.childCount())]
                items += [it.child(i) for i in range(it.childCount())]
            tree.setCurrentItem(next(it for it in items if it.data(0, Qt.ItemDataRole.UserRole) == folder))
            settle(0.5)

        w.resize(*SIZES[""])
        save("1-start", ("", "-1180x700"))
        w.add_inputs([tmp / "Diwali 2024", tmp / "Goa trip"])
        wait(lambda: w.snap is not None and not w.scanning)
        settle(2.5)
        goa = (tmp / "Goa trip").resolve()
        day2 = sorted(p.src for p in w.snap.photos if p.src.parent.name == "Day 2")
        change(lambda: w.worker.submit(lambda s: s.set_value("place", "folder", "Goa", folder=goa)))
        change(lambda: w.worker.submit(lambda s: s.set_value("place", "folder", "Old Goa, Goa",
                                                             folder=goa / "Old Goa churches")))
        change(lambda: w.worker.submit(lambda s: s.set_value("place", "photos", "Aaji's house, Pune",
                                                             photos=day2[:3])))
        photos = [p.src for p in w.snap.photos]
        click(w.photos.grid, photos[1:3])
        save("2-grid", tuple(SIZES))
        shown.append("5-set-place")
        w.photos.ask_place()
        w.photos.show_view(1)
        choose_folder(goa / "Beach")
        save("3-folders")
        w.photos.show_view(2)
        click(w.photos.timeline, photos[:2])
        save("4-timeline", tuple(SIZES))

        places = w.photos.places
        w.photos.show_view(3)
        w.photos.show_without_place()
        settle()
        click(places.canvas, places.canvas._order[:2])
        save("8-places-no-place", tuple(SIZES))
        places.choose(("found", "Pune, Maharashtra"))
        settle(0.5)
        click(places.canvas, places.group().guessed[:1])
        save("9-places-guessed")
        places.choose(("yours", "Goa"))
        settle(0.5)
        click(places.canvas, places.canvas._order[:1])
        save("10-places-yours")

        w.photos.show_view(0)
        w.photos.grid.select([])
        settle()
        caught: list[bool] = []

        def on_progress(p) -> None:
            if p.done >= 3 and not caught:
                caught.append(True)
                save("6-running", tuple(SIZES))

        w.batches.progress.connect(on_progress)
        w.confirm = lambda *_a: True  # type: ignore[method-assign]
        shown.append("7-done")
        w.start.click()
        wait(lambda: not shown and not w.batches.running, 600)
        w.batches.wait()
        w.close()
        thumbs.stop()
        previews.stop()
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"Saved to {out}")


if __name__ == "__main__":
    main()
