"""Starts the Photos workspace window."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from app.core.exiftool import ExifTool
from app.tools import app_data_dir
from app.ui.theme import APP_TITLE, QSS
from app.ui.window import MainWindow
from app.ui.workers import SessionWorker
from app.workspace.prefs import load_prefs
from app.workspace.session import Session

START_SIZE = (1440, 900)


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)
    app_dir = app_data_dir()
    et = ExifTool()
    worker = SessionWorker(lambda: Session(et, app_dir, load_prefs(app_dir)))
    window = MainWindow(worker)
    room = app.primaryScreen().availableGeometry()
    if room.width() < START_SIZE[0] or room.height() < START_SIZE[1]:
        window.showMaximized()
    else:
        window.resize(*START_SIZE)
        window.show()
    try:
        return app.exec()
    finally:
        et.close()


if __name__ == "__main__":
    sys.exit(main())
