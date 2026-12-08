"""The main window: top bar, sources on the left, photos in the middle, settings on the right, a bottom bar."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QCloseEvent, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QComboBox, QFrame, QLabel, QProgressBar, QStackedWidget, QToolButton, QWidget

from app.ui.kit import boxed, button, column, combo, label, row
from app.ui.settings_panel import SettingsPanel
from app.ui.sources import SourcesPanel, count_text
from app.ui.theme import ACCENT, APP_TITLE, WARN, icon
from app.ui.views import PhotosPanel
from app.ui.workers import Change, PreviewWorker, SessionWorker, ThumbLoader
from app.workspace.groups import source_groups
from app.workspace.prefs import PRESETS, preset_changed
from app.workspace.session import Snapshot

MIN_SIZE = (1180, 700)


def size_text(n: int) -> str:
    if n >= 1 << 30:
        return f"{n / (1 << 30):.1f} GB"
    return f"{max(1, round(n / (1 << 20)))} MB"


def space_text(needed: int | None, free: int | None) -> tuple[str, bool]:
    """The disk-space line under the photos, and whether it is a warning."""
    if needed is None or free is None:
        return "", False
    if needed > free:
        return f"Not enough space: about {size_text(needed)} needed, {size_text(free)} free", True
    return f"About {size_text(needed)} needed  ·  {size_text(free)} free", False


class MainWindow(QWidget):
    def __init__(self, worker: SessionWorker, thumbs: ThumbLoader, previews: PreviewWorker) -> None:
        super().__init__()
        self.worker, self.thumbs, self.previews = worker, thumbs, previews
        self.snap: Snapshot | None = None
        self.inputs: list[Path] = []
        self.scanning = False
        self.error: str | None = None
        self.setObjectName("root")
        self.setWindowTitle(APP_TITLE)
        self.setMinimumSize(*MIN_SIZE)
        self.setAcceptDrops(True)

        self.sources = SourcesPanel()
        self.centre = QStackedWidget()
        self.centre.addWidget(self._drop_zone())
        self.photos = PhotosPanel(worker, thumbs)
        self.centre.addWidget(self.photos)
        self.settings = SettingsPanel(previews)
        body = row(self.sources, self.centre, self.settings, spacing=14, margins=(14, 14, 14, 14))
        body.setStretch(1, 1)
        self.setLayout(column(self._top_bar(), body, self._bottom_bar(), spacing=0))

        self.sources.add_requested.connect(self.add_inputs)
        self.sources.remove_requested.connect(self.remove_inputs)
        self.sources.out_root_changed.connect(self.set_out_root)
        worker.snapshot.connect(self.show_snapshot)
        worker.scan_progress.connect(self.show_progress)
        worker.failed.connect(self.show_failure)
        self._connect_settings()
        self._refresh()
        worker.submit(lambda s: None)  # the first snapshot carries the remembered settings

    def _connect_settings(self) -> None:
        panel, submit = self.settings, self.worker.submit
        self.photos.current_photo.connect(panel.show_photo)
        panel.settings_changed.connect(lambda changes: submit(lambda s: s.update_settings(**changes)))
        panel.owner_changed.connect(lambda text: submit(lambda s: s.set_value("owner", "session", text or None)))
        panel.session_place_changed.connect(lambda text: submit(lambda s: s.set_value("place", "session", text)))
        panel.place_wanted.connect(lambda path: self.photos.ask_place([path]))
        panel.date_wanted.connect(lambda path: self.photos.ask_date([path]))
        self.preset.activated.connect(lambda i: submit(lambda s: s.apply_preset(list(PRESETS)[i])))

    # ------------------------------------------------------------------ building
    def _top_bar(self) -> QFrame:
        self.photos_tab, self.videos_tab = QToolButton(), QToolButton()
        for tab, text, on in ((self.photos_tab, "Photos", True), (self.videos_tab, "Videos  ·  coming later", False)):
            tab.setObjectName("tab")
            tab.setText(text)
            tab.setCheckable(True)
            tab.setChecked(on)
            tab.setEnabled(on)
        self.preset = combo(*PRESETS)
        self.preset.setMinimumWidth(190)
        self.preset.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        bar = boxed(row(label(APP_TITLE, "app"), 28, self.photos_tab, self.videos_tab, None,
                        label("Preset", "muted"), self.preset, spacing=18, margins=(20, 0, 16, 0)), "topbar")
        bar.setFixedHeight(54)
        return bar

    def _drop_zone(self) -> QFrame:
        big = QLabel()
        big.setPixmap(icon("drop", ACCENT, 54))
        choose_folder = button("Choose folder…", "folder", "primary", "white")
        choose_photos = button("Choose photos…", "photos")
        choose_folder.clicked.connect(self.sources.add_folder.click)
        choose_photos.clicked.connect(self.sources.add_photos.click)
        lay = column(None, spacing=14, margins=(40, 40, 40, 40))
        centred = Qt.AlignmentFlag.AlignHCenter
        lay.addWidget(big, 0, centred)
        lay.addWidget(label("Drop photos or folders here", "h1"), 0, centred)
        lay.addWidget(label("Any photo from any camera or phone: JPEG, HEIC, PNG, raw and more.", "muted"), 0, centred)
        lay.addSpacing(6)
        lay.addLayout(row(None, choose_folder, choose_photos, None, spacing=10))
        lay.addStretch(1)
        return boxed(lay, "drop")

    def _bottom_bar(self) -> QFrame:
        self.status = label("", "muted")
        self.no_place = button("", "pin", "warnlink", WARN)
        self.no_date = button("", "calendar", "warnlink", WARN)
        self.no_place.setIconSize(QSize(16, 16))
        self.no_date.setIconSize(QSize(16, 16))
        self.no_place.clicked.connect(self.photos.show_without_place)
        self.no_date.clicked.connect(self.photos.show_without_date)
        self.space = label("", "muted")
        self.scan_bar = QProgressBar()
        self.scan_bar.setTextVisible(False)
        self.scan_bar.setFixedSize(220, 8)
        self.start = button("Start", "play", "primary", "white")
        bar = boxed(row(self.status, 12, self.scan_bar, 6, self.no_place, 2, self.no_date, None, self.space,
                        16, self.start, spacing=8, margins=(20, 10, 16, 10)), "bottombar")
        bar.setFixedHeight(68)
        return bar

    # ------------------------------------------------------------------ the user's requests
    def add_inputs(self, paths: Sequence[Path]) -> None:
        new = [p for p in dict.fromkeys(Path(p).resolve() for p in paths) if p not in self.inputs]
        if new:
            self.inputs += new
            self._scan()

    def remove_inputs(self, paths: Sequence[Path]) -> None:
        gone = set(paths)
        self.inputs = [p for p in self.inputs if p not in gone]
        self._scan()

    def set_out_root(self, folder: Path) -> None:
        self._submit_scan(lambda s: s.set_out_root(folder, self.worker.progress))

    def _scan(self) -> None:
        inputs = list(self.inputs)
        self._submit_scan(lambda s: s.set_inputs(inputs, self.worker.progress))

    def _submit_scan(self, change: Change) -> None:
        self.error = None
        self.scanning = bool(self.inputs)
        self.worker.submit(change)
        roots = [p if p.is_dir() else p.parent for p in self.inputs]
        self.sources.show_sources(source_groups(self.inputs, roots, ()), self.snap.out_root if self.snap else None,
                                  reading=True)
        self.scan_bar.setRange(0, 0)
        self._refresh()

    def dragEnterEvent(self, e: QDragEnterEvent) -> None:  # noqa: N802
        if any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e: QDropEvent) -> None:  # noqa: N802
        paths = [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            e.acceptProposedAction()
            self.add_inputs(paths)

    def closeEvent(self, e: QCloseEvent) -> None:  # noqa: N802
        self.worker.close()
        e.accept()

    # ------------------------------------------------------------------ showing state
    def show_snapshot(self, snap: Snapshot, changes: int) -> None:
        if changes < self.worker.submitted:
            return
        self.snap = snap
        self.scanning = False
        self.inputs = [p for g in snap.sources for p in g.paths]
        self.sources.show_sources(snap.sources, snap.out_root)
        self.photos.show_snapshot(snap)
        self.settings.show_snapshot(snap)
        self._show_preset(snap)
        self._refresh()

    def _show_preset(self, snap: Snapshot) -> None:
        for i, name in enumerate(PRESETS):
            changed = name == snap.preset and preset_changed(snap.settings, name)
            self.preset.setItemText(i, f"{name} (changed)" if changed else name)
        self.preset.setCurrentIndex(list(PRESETS).index(snap.preset) if snap.preset in PRESETS else 0)

    def show_progress(self, done: int, total: int) -> None:
        self.status.setText(f"Reading {done:,} of {total:,}…")
        self.scan_bar.setRange(0, total)
        self.scan_bar.setValue(done)

    def show_failure(self, message: str) -> None:
        self.error = message
        self._refresh()

    def _refresh(self) -> None:
        snap = self.snap
        photos = len(snap.photos) if snap else 0
        has_inputs = bool(self.inputs)
        self.centre.setCurrentIndex(1 if has_inputs else 0)
        self.scan_bar.setVisible(self.scanning)
        ready = has_inputs and not self.scanning and snap is not None
        if self.error:
            self.status.setText(self.error)
        elif not has_inputs:
            self.status.setText("Add photos to begin.")
        elif self.scanning:
            self.status.setText("Reading the photos…")
        else:
            self.status.setText(count_text(photos))
        self.status.setObjectName("warn" if self.error else "muted" if not ready else "")
        self.status.style().polish(self.status)
        self.no_place.setVisible(ready and bool(snap and snap.without_place))
        self.no_date.setVisible(ready and bool(snap and snap.without_date))
        if snap:
            self.no_place.setText(f"{snap.without_place:,} without place")
            self.no_date.setText(f"{snap.without_date:,} without date")
        text, warn = space_text(snap.bytes_needed, snap.bytes_free) if ready and snap else ("", False)
        self.space.setText(text)
        self.space.setObjectName("warn" if warn else "muted")
        self.space.style().polish(self.space)
        self.start.setEnabled(ready and photos > 0)
