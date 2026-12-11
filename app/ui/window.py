"""The main window: a top bar with the Photos and Videos tabs over the workspace each one shows.

Photos has its sources on the left, photos in the middle, settings on the right and a bottom bar."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QCloseEvent, QDesktopServices, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QComboBox, QFrame, QLabel, QProgressBar, QStackedWidget, QToolButton, QWidget

from app.core.place_index import PlaceIndex
from app.core.settings import Settings
from app.jobs.pipeline import FileResult
from app.jobs.plan import Batch
from app.jobs.scheduler import Progress
from app.ui.canvas import State
from app.ui.dialogs import ConfirmDialog, DoneAction, DoneDialog
from app.ui.kit import boxed, button, column, combo, icon_label, label, remove_button, row
from app.ui.settings_panel import SettingsPanel
from app.ui.sources import SourcesPanel, count_text, duration_text, size_text
from app.ui.theme import ACCENT, APP_TITLE, WARN, icon
from app.ui.views import PhotosPanel
from app.ui.videos import VIDEO_SUFFIXES, VideosWorkspace
from app.ui.workers import BatchWorker, Change, PreviewWorker, SessionWorker, ThumbLoader, VideoWorker
from app.workspace.groups import source_groups
from app.workspace.prefs import PRESETS, preset_changed
from app.workspace.run import RunSummary
from app.workspace.session import Snapshot

MIN_SIZE = (1180, 700)


def space_text(needed: int | None, free: int | None) -> tuple[str, bool]:
    """The disk-space line under the photos, and whether it is a warning."""
    if needed is None or free is None:
        return "", False
    if needed > free:
        return f"Not enough space: about {size_text(needed)} needed, {size_text(free)} free", True
    return f"About {size_text(needed)} needed  ·  {size_text(free)} free", False


def left_text(seconds: float | None) -> str:
    if seconds is None:
        return ""
    return "less than a minute left" if seconds < 60 else f"about {duration_text(seconds)} left"


class MainWindow(QWidget):
    planned = Signal(object, object)  # Batch, Settings: sent from the session thread

    def __init__(self, worker: SessionWorker, thumbs: ThumbLoader, previews: PreviewWorker,
                 batches: BatchWorker, towns: PlaceIndex | None = None) -> None:
        super().__init__()
        self.worker, self.thumbs, self.previews, self.batches = worker, thumbs, previews, batches
        self.snap: Snapshot | None = None
        self.inputs: list[Path] = []
        self.scanning = False
        self.planning = False  # Start was pressed and the batch is being planned
        self.stopping = False
        self.closing = False  # the window waits for the batch to stop, then closes
        self.closed = False
        self.run_states: dict[Path, State] = {}
        self.error: str | None = None
        self.videos: VideosWorkspace | None = None  # made the first time its tab is opened
        self.setObjectName("root")
        self.setWindowTitle(APP_TITLE)
        self.setMinimumSize(*MIN_SIZE)
        self.setAcceptDrops(True)

        self.sources = SourcesPanel()
        self.centre = QStackedWidget()
        self.centre.addWidget(self._drop_zone())
        self.photos = PhotosPanel(worker, thumbs, towns)
        self.centre.addWidget(self.photos)
        self.settings = SettingsPanel(previews, towns)
        body = row(self.sources, self.centre, self.settings, spacing=14, margins=(14, 14, 14, 14))
        body.setStretch(1, 1)
        top = self._top_bar()
        self.update_bar = self._update_bar()
        photos_page = QWidget()
        photos_page.setLayout(column(body, self._bottom_bar(), spacing=0))
        self.workspaces = QStackedWidget()
        self.workspaces.addWidget(photos_page)
        self.setLayout(column(top, self.update_bar, self.workspaces, spacing=0))

        self.sources.add_requested.connect(self.add_inputs)
        self.sources.remove_requested.connect(self.remove_inputs)
        self.sources.out_root_changed.connect(self.set_out_root)
        worker.snapshot.connect(self.show_snapshot)
        worker.scan_progress.connect(self.show_progress)
        worker.failed.connect(self.show_failure)
        self.planned.connect(self._run)
        batches.progress.connect(self.show_run_progress)
        batches.result.connect(self.show_result)
        batches.finished.connect(self.show_finished)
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
        for i, (tab, text) in enumerate(((self.photos_tab, "Photos"), (self.videos_tab, "Videos"))):
            tab.setObjectName("tab")
            tab.setText(text)
            tab.setCheckable(True)
            tab.setChecked(i == 0)
            tab.clicked.connect(lambda _c=False, i=i: self.show_workspace(i))
        self.preset = combo(*PRESETS)
        self.preset.setMinimumWidth(190)
        self.preset.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.preset_label = label("Preset", "muted")
        bar = boxed(row(label(APP_TITLE, "app"), 28, self.photos_tab, self.videos_tab, None,
                        self.preset_label, self.preset, spacing=18, margins=(20, 0, 16, 0)), "topbar")
        bar.setFixedHeight(54)
        return bar

    def _update_bar(self) -> QFrame:
        self.update_text = label("")
        bar = boxed(row(icon_label("check", ACCENT), self.update_text, None, remove_button("Close", lambda: bar.hide()),
                        spacing=10, margins=(20, 6, 16, 6)), "updatebar")
        bar.hide()
        return bar

    def show_update_ready(self, version: str) -> None:
        self.update_text.setText(f"Version {version} is ready. It opens the next time you start the app.")
        self.update_bar.show()

    def open_paths(self, paths: Sequence[Path]) -> None:
        """Video files go to Videos, which is then shown; folders and everything else go to Photos."""
        videos = [p for p in paths if p.is_file() and p.suffix.lower() in VIDEO_SUFFIXES]
        if others := [p for p in paths if p not in videos]:
            self.add_inputs(others)
        if videos:
            self.show_workspace(1)
            assert self.videos is not None
            self.videos.add_videos_from(videos)

    def come_forward(self, paths: Sequence[Path]) -> None:
        """The app was started again while open: this window comes to the front, with what it was started with."""
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()
        busy = self.planning or self.batches.running or (self.videos is not None and self.videos.worker.running)
        if not busy:
            self.open_paths(paths)

    def show_workspace(self, index: int) -> None:
        """0 is Photos, 1 is Videos."""
        if index == 1 and self.videos is None:
            self.videos = VideosWorkspace(VideoWorker())
            self.videos.running_changed.connect(self._videos_running)
            self.workspaces.addWidget(self.videos)
            self._lock_videos()
        self.workspaces.setCurrentIndex(index)
        self.photos_tab.setChecked(index == 0)
        self.videos_tab.setChecked(index == 1)
        for w in (self.preset_label, self.preset):
            w.setVisible(index == 0)

    def _videos_running(self, running: bool) -> None:
        if not running and self.closing:
            self.close()
            return
        self._refresh()

    def _lock_videos(self) -> None:
        if self.videos is not None:
            busy = self.planning or self.batches.running
            self.videos.set_blocked("Videos can be made once the photos are done." if busy else None)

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
        self.start.clicked.connect(self.start_run)
        idle = QWidget()
        idle.setLayout(row(self.status, 12, self.scan_bar, 6, self.no_place, 2, self.no_date, None, self.space,
                           16, self.start, spacing=8, margins=(20, 10, 16, 10)))
        self.run_name = label("")
        self.run_count = label("", "muted")
        self.run_bar = QProgressBar()
        self.run_bar.setTextVisible(False)
        self.run_bar.setFixedHeight(8)
        self.stop = button("Stop", "stop")
        self.stop.clicked.connect(self.stop_run)
        running = QWidget()
        running.setLayout(row(column(row(self.run_name, None, self.run_count, spacing=8), self.run_bar, spacing=8),
                              28, self.stop, spacing=0, margins=(20, 10, 16, 10)))
        self.bottom = QStackedWidget()
        self.bottom.addWidget(idle)
        self.bottom.addWidget(running)
        bar = boxed(row(self.bottom), "bottombar")
        bar.setFixedHeight(68)
        return bar

    # ------------------------------------------------------------------ the user's requests
    def add_inputs(self, paths: Sequence[Path]) -> None:
        have = set(self.inputs)
        new = [p for p in dict.fromkeys(Path(p).resolve() for p in paths) if p not in have]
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
        if not paths:
            return
        e.acceptProposedAction()
        if self.videos is not None and self.workspaces.currentWidget() is self.videos:
            if not self.videos.worker.running:
                self.videos.add_videos_from(paths)
        else:
            self.add_inputs(paths)

    def closeEvent(self, e: QCloseEvent) -> None:  # noqa: N802
        if self.batches.running:
            if self.closing or self.confirm("Stop and quit?", "The photos in progress are finished first. The rest "
                                            "are left: Start skips the photos already done.", "Stop and quit"):
                self.closing = True
                self.stop_run()
            e.ignore()
            return
        if self.videos is not None and self.videos.worker.running:
            if self.closing or self.confirm("Stop and quit?", "The video being made is left unfinished, and nothing "
                                            "half-made is kept.", "Stop and quit"):
                self.closing = True
                self.videos.stop_run()
            e.ignore()
            return
        self.closed = True
        self.worker.close()
        if self.videos is not None:
            self.videos.shutdown()
        e.accept()

    # ------------------------------------------------------------------ running the batch
    def start_run(self) -> None:
        """Plans on the session thread with the settings as they are now; `planned` brings the batch back."""
        if not self.start.isEnabled():
            return
        self.planning, self.error = True, None
        self._lock(True)
        self.worker.submit(lambda s: self.planned.emit(s.plan(), s.settings))

    def _run(self, batch: Batch, settings: Settings) -> None:
        self.planning = False
        if self.closed:
            return
        if batch.short_of_space and not self.confirm(
                "Not enough space?", f"These photos may need up to {size_text(batch.bytes_needed)}, and the drive "
                f"has {size_text(batch.bytes_free)} free. The estimate is generous, so they often fit.",
                "Start anyway"):
            self._lock(False)
            return
        self.stopping = False
        self.run_states = {}
        self.photos.show_run({})
        self.run_name.setText("Starting…")
        total = len(batch.photos) + len(batch.copies)
        self.run_count.setText(f"0 of {total:,}")
        self.run_bar.setRange(0, max(1, total))
        self.run_bar.setValue(0)
        self.stop.setEnabled(True)
        self.bottom.setCurrentIndex(1)
        self.batches.start(batch, settings)

    def stop_run(self) -> None:
        self.stopping = True
        self.batches.stop()
        self.stop.setEnabled(False)
        self.run_name.setText("Stopping after the photos in progress…")

    def show_run_progress(self, p: Progress) -> None:
        for src in p.current:
            self.run_states.setdefault(src, "running")
        if not self.stopping:
            names = [path.name for path in p.current]
            more = f"  and {len(names) - 1} more" if len(names) > 1 else ""
            self.run_name.setText(f"Processing  {names[0]}{more}" if names else "Finishing…")
        self.run_count.setText("  ·  ".join(t for t in (f"{p.done:,} of {p.total:,}", left_text(p.eta_s)) if t))
        self.run_bar.setRange(0, max(1, p.total))
        self.run_bar.setValue(p.done)
        self.photos.show_run(self.run_states)

    def show_result(self, r: FileResult) -> None:
        if r.mode != "copied":
            self.run_states[r.src] = "failed" if r.status == "failed" else "done"

    def show_finished(self, summary: RunSummary) -> None:
        self.run_states = {src: state for src, state in self.run_states.items() if state != "running"}
        self.photos.show_run(self.run_states, summary.raw_previews)
        self.bottom.setCurrentIndex(0)
        self._lock(False)
        if self.closing:
            self.close()
            return
        photos = {p.src for p in self.snap.photos} if self.snap else set()
        look = list(dict.fromkeys(r.src for r in (*summary.failed, *summary.noted) if r.src in photos))
        action = self.done_answer(summary, len(look))
        if action == "report" and summary.report is not None:
            self.open_path(summary.report)
        elif action == "folder":
            self.open_path(summary.out_root)
        elif action == "show":
            self.photos.show_only(look)

    def _lock(self, on: bool) -> None:
        """Nothing that changes the batch can be touched while it is planned or run."""
        self.photos.set_running(on)
        self.settings.set_running(on)
        self.sources.set_running(on)
        self.preset.setEnabled(not on)
        self.setAcceptDrops(not on)
        self._lock_videos()
        self._refresh()

    # ------------------------------------------------------------------ questions, replaced in tests
    def confirm(self, title: str, text: str, ok_text: str) -> bool:
        return ConfirmDialog(self, title, text, ok_text).choice()

    def done_answer(self, summary: RunSummary, look: int) -> DoneAction | None:
        return DoneDialog(self, summary, look).choice()

    def open_path(self, path: Path) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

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
        if self.planning:
            self.planning = False
            self._lock(False)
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
        elif self.planning:
            self.status.setText("Getting ready…")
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
        videos_running = self.videos is not None and self.videos.worker.running
        if videos_running and ready and not self.error:
            self.status.setText(f"{count_text(photos)}  ·  Photos can be processed once the videos are done.")
        self.start.setEnabled(ready and photos > 0 and not self.planning and not self.batches.running
                              and not videos_running)
