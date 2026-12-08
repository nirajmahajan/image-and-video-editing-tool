"""Packaging smoke test: PySide6 window + one Auto encode in a worker process.

  app --heic H --raw R                     show both, run Auto on the raw
  app --heic H --raw R --screenshot P      same, then save the window to P and quit
  app --heic H --raw R --selftest          headless: decode, Auto, ExifTool, offscreen render; exit 0 on success
"""

import argparse
import json
import multiprocessing
import os
import sys
import traceback
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path


def main() -> int:
    multiprocessing.freeze_support()
    ap = argparse.ArgumentParser()
    ap.add_argument("--heic", required=True)
    ap.add_argument("--raw", required=True)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--screenshot")
    a = ap.parse_args()
    if a.selftest:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        if not a.screenshot:
            a.screenshot = str(Path(a.raw).with_name("selftest_window.png"))

    import numpy as np
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QImage, QPixmap
    from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QMainWindow, QVBoxLayout, QWidget

    import engine

    app = QApplication(sys.argv)
    heic_px, heic_how, _ = engine.decode(Path(a.heic))
    raw_px, raw_how, _ = engine.decode(Path(a.raw))

    def pixmap(px: np.ndarray) -> QPixmap:
        px = np.ascontiguousarray(px)
        img = QImage(px.data, px.shape[1], px.shape[0], px.strides[0], QImage.Format.Format_RGB888).copy()
        return QPixmap.fromImage(img).scaled(480, 480, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)

    win = QMainWindow()
    win.setWindowTitle("Phase 0 packaging smoke test")
    root = QWidget(); col = QVBoxLayout(root); row = QHBoxLayout()
    for px, how in ((heic_px, heic_how), (raw_px, raw_how)):
        box = QVBoxLayout(); pic = QLabel(); pic.setPixmap(pixmap(px)); box.addWidget(pic); box.addWidget(QLabel(how)); row.addLayout(box)
    col.addLayout(row)
    status = QLabel("Auto encode running in a worker process…")
    col.addWidget(status)
    win.setCentralWidget(root)
    win.show()

    result: dict = {"exiftool": engine.exiftool_version(), "heic": heic_how, "raw": raw_how}
    pool = ProcessPoolExecutor(max_workers=1)
    fut = pool.submit(engine.auto_encode, str(Path(a.raw).resolve()))
    code = [1]

    def poll() -> None:
        if not fut.done():
            QTimer.singleShot(200, poll)
            return
        try:
            r = fut.result()
            result["auto"] = r
            status.setText(f"Auto done: d={r['distance']}  {r['bytes'] / 1e6:.2f} MB  worst tile {r['worst']}  | ExifTool {result['exiftool']}")
            code[0] = 0
        except Exception:
            result["error"] = traceback.format_exc()
            status.setText("Auto failed")
        if a.screenshot:
            app.processEvents()
            win.grab().save(a.screenshot)
            result["screenshot"] = a.screenshot
        if a.selftest or a.screenshot:
            print(json.dumps(result), flush=True)
            pool.shutdown()
            app.exit(code[0])

    QTimer.singleShot(200, poll)
    rc = app.exec()
    pool.shutdown()
    return rc


if __name__ == "__main__":
    sys.exit(main())
