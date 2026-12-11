"""Starts the app window."""

from __future__ import annotations

import logging
import multiprocessing
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication

from app.core.exiftool import ExifTool
from app.core.place_index import PlaceIndex
from app.core.thumbs import ThumbCache
from app.single import OpenWindow
from app.tools import app_data_dir
from app.ui.theme import APP_TITLE, QSS, app_icon
from app.ui.window import MainWindow
from app.ui.workers import BatchWorker, PreviewWorker, SessionWorker, ThumbLoader
from app.updates import download_update, packaged
from app.workspace.prefs import load_prefs
from app.workspace.session import Session

START_SIZE = (1440, 900)


class UpdateCheck(QObject):
    """Downloads a newer version in the background; `ready` gives its version once it waits for the next start."""

    ready = Signal(str)

    def start(self) -> None:
        threading.Thread(target=self._run, name="update check", daemon=True).start()

    def _run(self) -> None:
        if version := download_update():
            self.ready.emit(version)


def start_app(argv: list[str]) -> QApplication:
    app = QApplication.instance() or QApplication(argv)
    assert isinstance(app, QApplication)
    app.setApplicationName(APP_TITLE)
    app.setWindowIcon(app_icon())
    app.setStyle("Fusion")
    # The style sheet is light; a dark system setting would otherwise darken what it leaves to the palette.
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    app.setStyleSheet(QSS)
    return app


@contextmanager
def opened_window(app_dir: Path) -> Iterator[MainWindow]:
    """The main window and the workers behind it, which stop once the window is done with."""
    et = ExifTool()
    worker = SessionWorker(lambda: Session(et, app_dir, load_prefs(app_dir)))
    thumbs = ThumbLoader(ThumbCache(app_dir / "thumbs"))
    previews = PreviewWorker()
    towns = PlaceIndex(app_dir / "places.sqlite")
    threading.Thread(target=towns.build, name="place index", daemon=True).start()  # once per database version
    try:
        yield MainWindow(worker, thumbs, previews, BatchWorker(), towns)
    finally:
        thumbs.stop()
        previews.stop()
        et.close()


def _log_to_file(path: Path) -> None:
    """The packaged app has no console, so what it logs goes to a file in its data folder."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    log = logging.getLogger("app")
    sys.excepthook = lambda *error: log.error("Unexpected error", exc_info=error)
    threading.excepthook = lambda e: log.error("Unexpected error in %s", e.thread and e.thread.name, exc_info=(
        e.exc_type, e.exc_value or e.exc_type(), e.exc_traceback))


def main(open_window: OpenWindow | None = None) -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--selftest":
        from app.selftest import run

        return run(Path(sys.argv[2]))
    app_dir = app_data_dir()
    if packaged():
        _log_to_file(app_dir / "app.log")
    app = start_app(sys.argv)
    with opened_window(app_dir) as window:
        room = app.primaryScreen().availableGeometry()
        if room.width() < START_SIZE[0] or room.height() < START_SIZE[1]:
            window.showMaximized()
        else:
            window.resize(*START_SIZE)
            window.show()
        # Folders, photos or videos dropped on the app's icon, or opened with it, arrive as arguments.
        window.open_paths([Path(a) for a in app.arguments()[1:] if Path(a).exists()])
        open_window = open_window or OpenWindow()
        open_window.asked.connect(window.come_forward)
        updates = UpdateCheck()
        updates.ready.connect(window.show_update_ready)
        updates.start()
        return app.exec()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
