"""The Videos workspace: clips and title cards on the left, the clip being edited in the middle, how to save it on
the right, and a bottom bar that starts the run."""

from __future__ import annotations

import dataclasses
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor, QDesktopServices, QIcon, QImage, QMouseEvent, QPainter, QPaintEvent, QPen, QPixmap, QResizeEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QProgressBar, QSizePolicy, QStackedWidget, QToolButton, QWidget,
)

from app.jobs.plan import default_out_root, unwritable
from app.ui.dialogs import Sheet, status_mark
from app.ui.kit import FitScroll, Segmented, boxed, button, column, combo, icon_label, label, row, section
from app.ui.player import FrameGrabber, Playback
from app.ui.sources import duration_text, size_text
from app.ui.theme import ACCENT, ACCENT_SOFT, FAINT, OK, OK_SOFT, PANEL, TEXT, WARN, WARN_SOFT, icon, to_qimage
from app.ui.workers import VideoRun, VideoWorker
from app.video.cards import draw_card
from app.video.graph import kept_seconds
from app.video.model import Clip, Codec, Crop, Item, TitleCard, VideoError, VideoSettings
from app.video.probe import VideoInfo, probe
from app.video.render import HIGH, output_size

LIST_WIDTH, OUTPUT_WIDTH = 320, 300
VIDEO_TYPES = "Videos (*.mp4 *.mov *.m4v *.3gp *.avi *.mkv *.mts *.m2ts *.webm *.wmv *.mpg *.mpeg)"
VIDEO_SUFFIXES = {s.strip("*") for s in VIDEO_TYPES.split("(")[1].rstrip(")").split()}
QUALITIES = (  # the words shown, the CRF for H.264 and for HEVC (None is Auto), and what it means
    ("Auto", None, None, "Tries a few short parts of each video and picks the smallest file that still looks the "
                         "same."),
    ("High", HIGH[Codec.H264], HIGH[Codec.HEVC], "Bigger files that keep the finest detail."),
    ("Balanced", 23, 26, "Smaller files; the finest detail may soften a little."),
    ("Small", 28, 30, "The smallest files; some loss may show in fast movement."),
)
CODECS = (("H.264", Codec.H264, "Plays on every phone, TV and computer."),
          ("HEVC (H.265)", Codec.HEVC, "Often a third smaller, but some older TVs and computers can't play it."))
VIDEOS_FOLDER = "Videos" if sys.platform == "win32" else "Movies"
SHOWN_NOTES = 6  # in the box at the end of a run
SHOWN_SKIPPED = 2  # files that could not be added, named in the bottom bar
MIN_KEPT = 0.2  # seconds a trimmed clip keeps at least
DARK = "#14171B"


def clock(seconds: float) -> str:
    """A time in a clip, to a tenth of a second: "0:07.4", "1:05:03.0"."""
    tenths = round(max(0.0, seconds) * 10)
    m, s = divmod(tenths / 10, 60)
    h, m = divmod(int(m), 60)
    return f"{h}:{m:02d}:{s:04.1f}" if h else f"{m}:{s:04.1f}"


def even(v: float) -> int:
    return max(0, round(v / 2) * 2)


def output_name(first: Path, more: int) -> str:
    return f"{first.stem} and {more} more.mp4" if more else f"{first.stem}.mp4"


def free_path(folder: Path, name: str) -> Path:
    """`name` in `folder`, or "name (2)" and so on when it is taken: earlier outputs are never replaced."""
    path, n = folder / name, 2
    while path.exists():
        path = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"
        n += 1
    return path


class TrimBar(QWidget):
    """The clip's length as a bar: the part kept is blue between two handles, and a line marks where the preview is."""

    trimmed = Signal(float, float)  # start, end, while a handle moves
    seeked = Signal(float)
    HANDLE = 10

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(34)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.duration, self.start, self.end, self.position = 1.0, 0.0, 1.0, 0.0
        self._dragging: str | None = None

    def show_clip(self, duration: float, start: float, end: float, position: float) -> None:
        self.duration, self.start, self.end, self.position = max(duration, 0.01), start, end, position
        self.update()

    def set_position(self, seconds: float) -> None:
        self.position = seconds
        self.update()

    def _track(self) -> QRectF:
        return QRectF(self.HANDLE, 9, self.width() - 2 * self.HANDLE, self.height() - 18)

    def _x(self, seconds: float) -> float:
        t = self._track()
        return t.left() + t.width() * seconds / self.duration

    def _seconds(self, x: float) -> float:
        t = self._track()
        return min(self.duration, max(0.0, (x - t.left()) / t.width() * self.duration))

    def paintEvent(self, e: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self._track()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#E4E8ED"))
        p.drawRoundedRect(t, 5, 5)
        kept_part = QRectF(QPointF(self._x(self.start), t.top()), QPointF(self._x(self.end), t.bottom()))
        p.setBrush(QColor(ACCENT_SOFT))
        p.drawRect(kept_part)
        p.setPen(QPen(QColor(ACCENT), 2))
        p.drawLine(kept_part.topLeft(), kept_part.topRight())
        p.drawLine(kept_part.bottomLeft(), kept_part.bottomRight())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(ACCENT))
        for x in (self._x(self.start), self._x(self.end)):
            p.drawRoundedRect(QRectF(x - 4, 3, 8, self.height() - 6), 3, 3)
            p.setBrush(QColor(PANEL))
            p.drawRoundedRect(QRectF(x - 1, 11, 2, self.height() - 22), 1, 1)
            p.setBrush(QColor(ACCENT))
        x = self._x(self.position)
        p.setBrush(QColor(TEXT))
        p.drawRect(QRectF(x - 1, 1, 2, self.height() - 2))
        p.drawEllipse(QPointF(x, 3), 4, 4)

    def _near(self, x: float) -> str | None:
        ends = {"start": abs(x - self._x(self.start)), "end": abs(x - self._x(self.end))}
        name = min(ends, key=ends.__getitem__)
        return name if ends[name] <= self.HANDLE else None

    def mousePressEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        self._dragging = self._near(e.position().x()) or "position"
        self._drag_to(e.position().x())

    def mouseMoveEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if self._dragging:
            self._drag_to(e.position().x())
        else:
            near = self._near(e.position().x())
            self.setCursor(Qt.CursorShape.SizeHorCursor if near else Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        self._dragging = None

    def _drag_to(self, x: float) -> None:
        seconds = self._seconds(x)
        if self._dragging == "start":
            self.start = min(seconds, self.end - MIN_KEPT)
            self.trimmed.emit(max(0.0, self.start), self.end)
            self.seeked.emit(max(0.0, self.start))
        elif self._dragging == "end":
            self.end = max(seconds, self.start + MIN_KEPT)
            self.trimmed.emit(self.start, min(self.duration, self.end))
            self.seeked.emit(min(self.duration, self.end))
        else:
            self.seeked.emit(seconds)
        self.update()


class FrameView(QWidget):
    """The frame being edited, fitted to the space. With cropping on, a box is drawn, moved or resized on it."""

    cropped = Signal(object)  # Crop | None, when a drag ends
    MIN = 32  # smallest crop side, in video pixels

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(320, 200)
        self.setMouseTracking(True)
        self.image: QImage | None = None
        self.video_size = (16, 9)
        self.crop: Crop | None = None
        self.editing = False
        self._drag: tuple[str, QPointF, Crop | None] | None = None

    def show_frame(self, image: QImage | None, video_size: tuple[int, int] | None = None) -> None:
        self.image = image
        if video_size:
            self.video_size = video_size
        self.update()

    def set_crop(self, crop: Crop | None, editing: bool) -> None:
        self.crop, self.editing = crop, editing
        self.setCursor(Qt.CursorShape.CrossCursor if editing else Qt.CursorShape.ArrowCursor)
        self.update()

    def picture(self) -> QRectF:
        """Where the whole frame is drawn, fitted and centred."""
        w, h = self.video_size
        scale = min(self.width() / w, self.height() / h)
        return QRectF((self.width() - w * scale) / 2, (self.height() - h * scale) / 2, w * scale, h * scale)

    def _to_screen(self, c: Crop) -> QRectF:
        pic, (w, h) = self.picture(), self.video_size
        sx, sy = pic.width() / w, pic.height() / h
        return QRectF(pic.left() + c.x * sx, pic.top() + c.y * sy, c.w * sx, c.h * sy)

    def _to_video(self, pt: QPointF) -> QPointF:
        pic, (w, h) = self.picture(), self.video_size
        return QPointF(min(w, max(0.0, (pt.x() - pic.left()) * w / pic.width())),
                       min(h, max(0.0, (pt.y() - pic.top()) * h / pic.height())))

    def paintEvent(self, e: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(DARK))
        p.drawRoundedRect(QRectF(self.rect()), 8, 8)
        pic = self.picture()
        if self.image is not None:
            p.drawImage(pic, self.image)
        if self.crop is None:
            return
        box = self._to_screen(self.crop)
        shade = QColor(0, 0, 0, 150)
        for part in (QRectF(pic.left(), pic.top(), pic.width(), box.top() - pic.top()),
                     QRectF(pic.left(), box.bottom(), pic.width(), pic.bottom() - box.bottom()),
                     QRectF(pic.left(), box.top(), box.left() - pic.left(), box.height()),
                     QRectF(box.right(), box.top(), pic.right() - box.right(), box.height())):
            p.fillRect(part, shade)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("white"), 2))
        p.drawRect(box)
        if not self.editing:
            return
        p.setPen(QPen(QColor(255, 255, 255, 90), 1))
        for i in (1, 2):
            x, y = box.left() + box.width() * i / 3, box.top() + box.height() * i / 3
            p.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))
            p.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("white"))
        for corner in self._corners(box).values():
            p.drawRect(QRectF(corner.x() - 5, corner.y() - 5, 10, 10))

    @staticmethod
    def _corners(box: QRectF) -> dict[str, QPointF]:
        return {"tl": box.topLeft(), "tr": box.topRight(), "bl": box.bottomLeft(), "br": box.bottomRight()}

    def _grip(self, pos: QPointF) -> str:
        if self.crop is not None:
            box = self._to_screen(self.crop)
            for name, corner in self._corners(box).items():
                if abs(pos.x() - corner.x()) <= 9 and abs(pos.y() - corner.y()) <= 9:
                    return name
            if box.contains(pos):
                return "move"
        return "new"

    def mousePressEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if self.editing and e.button() == Qt.MouseButton.LeftButton:
            self._drag = (self._grip(e.position()), self._to_video(e.position()), self.crop)

    def mouseMoveEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if not self.editing:
            return
        if self._drag is None:
            grip = self._grip(e.position())
            cursors = {"tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
                       "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
                       "move": Qt.CursorShape.SizeAllCursor, "new": Qt.CursorShape.CrossCursor}
            self.setCursor(cursors[grip])
            return
        grip, origin, was = self._drag
        at = self._to_video(e.position())
        if grip == "new" or was is None:
            self.crop = self._box(origin.x(), origin.y(), at.x(), at.y())
        elif grip == "move":
            w, h = self.video_size
            x = min(max(0.0, was.x + at.x() - origin.x()), w - was.w)
            y = min(max(0.0, was.y + at.y() - origin.y()), h - was.h)
            self.crop = Crop(even(x), even(y), was.w, was.h)
        else:
            fixed_x = was.x + was.w if "l" in grip else was.x
            fixed_y = was.y + was.h if "t" in grip else was.y
            self.crop = self._box(fixed_x, fixed_y, at.x(), at.y())
        self.update()

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if self._drag is None:
            return
        self._drag = None
        if self.crop is not None and (self.crop.w < self.MIN or self.crop.h < self.MIN):
            self.crop = None  # a click, not a drag: no box
        self.update()
        self.cropped.emit(self.crop)

    def _box(self, x0: float, y0: float, x1: float, y1: float) -> Crop:
        w, h = self.video_size
        left, top = even(min(x0, x1)), even(min(y0, y1))
        right, bottom = min(even(max(x0, x1)), w - w % 2), min(even(max(y0, y1)), h - h % 2)
        return Crop(left, top, max(0, right - left), max(0, bottom - top))


class ElidedLabel(QLabel):
    """One line that ends in … where it does not fit; the whole text is then its tooltip."""

    def __init__(self, name: str | None = None, mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight) -> None:
        super().__init__()
        if name:
            self.setObjectName(name)
        self.full_text, self._mode = "", mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(20)

    def set_full_text(self, text: str) -> None:
        self.full_text = text
        self._elide()

    def resizeEvent(self, e: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._elide()

    def _elide(self) -> None:
        shown = self.fontMetrics().elidedText(self.full_text, self._mode, self.width())
        self.setText(shown)
        self.setToolTip(self.full_text if shown != self.full_text else "")


def small_button(glyph: str, tip: str) -> QToolButton:
    b = QToolButton()
    b.setObjectName("icon")
    b.setIcon(QIcon(icon(glyph, FAINT, 16)))
    b.setIconSize(QSize(16, 16))
    b.setToolTip(tip)
    return b


class ItemRow(QFrame):
    """One line of the list: a clip's frame, name and what is kept, or a title card's words."""

    moved = Signal(int)  # -1 up, +1 down
    removed = Signal()
    THUMB = QSize(64, 36)

    def __init__(self, card: bool) -> None:
        super().__init__()
        self.setObjectName("source")
        self.thumb = QLabel()
        self.thumb.setFixedSize(self.THUMB)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb.setStyleSheet(f"background: {ACCENT_SOFT if card else DARK}; border-radius: 4px;")
        if card:
            self.thumb.setPixmap(icon("caption", ACCENT, 20))
        self.name = ElidedLabel(None, Qt.TextElideMode.ElideRight if card else Qt.TextElideMode.ElideMiddle)
        self.detail = ElidedLabel("small")
        self.up, self.down = small_button("up", "Move up"), small_button("down", "Move down")
        remove = small_button("x", "Take out of the list")
        self.up.clicked.connect(lambda: self.moved.emit(-1))
        self.down.clicked.connect(lambda: self.moved.emit(1))
        remove.clicked.connect(self.removed)
        text = column(self.name, self.detail, spacing=0)
        lay = row(self.thumb, text, column(self.up, self.down, spacing=0), remove, spacing=8, margins=(8, 6, 4, 6))
        lay.setStretch(1, 1)
        self.setLayout(lay)

    def show_item(self, title: str, detail: str, edits: str, first: bool, last: bool) -> None:
        """`edits` says how a clip is trimmed and cropped, in blue; empty when it is kept whole."""
        self.name.set_full_text(title)
        self.detail.set_full_text(detail)
        self.detail.setObjectName("smalledit" if edits else "small")
        self.detail.style().polish(self.detail)
        self.setToolTip(edits)
        self.up.setEnabled(not first)
        self.down.setEnabled(not last)

    def show_thumb(self, image: QImage) -> None:
        """The frame fills the small box, cut to its shape rather than squeezed."""
        size = self.THUMB * self.devicePixelRatioF()
        scaled = QPixmap.fromImage(image).scaled(size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                                 Qt.TransformationMode.SmoothTransformation)
        x, y = (scaled.width() - size.width()) // 2, (scaled.height() - size.height()) // 2
        pm = scaled.copy(x, y, size.width(), size.height())
        pm.setDevicePixelRatio(self.devicePixelRatioF())
        self.thumb.setPixmap(pm)


class CardEditor(QWidget):
    """The words of a title card and how long it shows."""

    changed = Signal(object)  # TitleCard

    def __init__(self) -> None:
        super().__init__()
        self.title = QLineEdit()
        self.title.setPlaceholderText("Title, for example “Day 2: Mahabaleshwar”")
        self.subtitle = QLineEdit()
        self.subtitle.setPlaceholderText("Second line (optional)")
        self.seconds = QDoubleSpinBox()
        self.seconds.setRange(1.0, 15.0)
        self.seconds.setSingleStep(0.5)
        self.seconds.setDecimals(1)
        self.seconds.setSuffix(" s")
        self.seconds.setFixedWidth(110)
        self.setLayout(column(label("Title", "muted"), self.title, label("Second line", "muted"), self.subtitle,
                              row(label("Shows for", "muted"), self.seconds, None, spacing=10), spacing=6))
        for w in (self.title, self.subtitle):
            w.textChanged.connect(lambda _t: self._emit())
        self.seconds.valueChanged.connect(lambda _v: self._emit())

    def show_card(self, card: TitleCard) -> None:
        for w in (self.title, self.subtitle, self.seconds):
            w.blockSignals(True)
        self.title.setText(card.title)
        self.subtitle.setText(card.subtitle)
        self.seconds.setValue(card.seconds)
        for w in (self.title, self.subtitle, self.seconds):
            w.blockSignals(False)

    def _emit(self) -> None:
        self.changed.emit(TitleCard(self.title.text().strip(), self.subtitle.text().strip(), self.seconds.value()))


def card_image(card: TitleCard, size: tuple[int, int]) -> QImage:
    """The title card as the video shows it, drawn by the same code that saves it."""
    return to_qimage(np.asarray(draw_card(card if card.title else dataclasses.replace(card, title="Title"), *size)))


class VideosWorkspace(QWidget):
    """Everything under the Videos tab."""

    running_changed = Signal(bool)

    def __init__(self, worker: VideoWorker, grabber: FrameGrabber | None = None,
                 thumbs: FrameGrabber | None = None, prober: Callable[[Path], VideoInfo] = probe) -> None:
        super().__init__()
        self.worker = worker
        self.grabber = grabber or FrameGrabber()
        self.thumbs = thumbs or FrameGrabber(max_side=160, newest_only=False)
        self.probe = prober
        self.playback = Playback()
        self.items: list[Item] = []
        self.infos: dict[Path, VideoInfo] = {}
        self.thumb_cache: dict[Path, QImage] = {}
        self.current: int | None = None
        self.position = 0.0
        self.out_root: Path | None = None
        self.last_run: VideoRun | None = None
        self.error: str | None = None
        self.blocked: str | None = None  # why Start waits, while photos are being processed

        self.list = QListWidget()
        self.list.setObjectName("choices")
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.setSpacing(3)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        body = row(self._left(), self._centre(), self._right(), spacing=14, margins=(14, 14, 14, 14))
        body.setStretch(1, 1)
        self.setLayout(column(body, self._bottom_bar(), spacing=0))

        self.list.currentRowChanged.connect(self._select)
        self.list.model().rowsMoved.connect(lambda *_: QTimer.singleShot(0, self._reordered))
        self.grabber.grabbed.connect(self._show_grabbed)
        self.thumbs.grabbed.connect(self._show_thumb)
        self.playback.frame.connect(self._show_played)
        self.playback.ended.connect(self._played_to_end)
        worker.progress.connect(self._show_progress)
        worker.finished.connect(self._show_finished)
        self._refresh()

    # ------------------------------------------------------------------ building
    def _left(self) -> QFrame:
        self.add_videos = button("Add videos…", "video")
        self.add_card = button("Add a title card", "caption")
        self.add_videos.clicked.connect(self._choose_videos)
        self.add_card.clicked.connect(lambda: self.insert_card(TitleCard("")))
        hint = row(icon_label("shield", OK), label("Your original videos are never changed.", wrap=True),
                   spacing=10, margins=(12, 10, 12, 10))
        empty = QWidget()
        empty.setLayout(column(label("Nothing added yet.", "muted"), None))
        self.list_or_empty = QStackedWidget()
        self.list_or_empty.addWidget(empty)
        self.list_or_empty.addWidget(self.list)
        lay = column(section("Videos and title cards"), self.list_or_empty, self.add_videos, self.add_card, 4,
                     boxed(hint, "hint"), spacing=10, margins=(14, 16, 14, 16))
        lay.setStretch(1, 1)
        panel = boxed(lay)
        panel.setFixedWidth(LIST_WIDTH)
        return panel

    def _centre(self) -> QStackedWidget:
        big = QLabel()
        big.setPixmap(icon("drop", ACCENT, 54))
        choose = button("Choose videos…", "video", "primary", "white")
        choose.clicked.connect(self._choose_videos)
        lay = column(None, spacing=14, margins=(40, 40, 40, 40))
        centred = Qt.AlignmentFlag.AlignHCenter
        lay.addWidget(big, 0, centred)
        lay.addWidget(label("Drop videos here", "h1"), 0, centred)
        lay.addWidget(label("Trim, crop and shrink them, or join them into one with title cards between.", "muted"),
                      0, centred)
        lay.addSpacing(6)
        lay.addWidget(choose, 0, centred)
        lay.addStretch(1)
        drop = boxed(lay, "drop")

        self.name = ElidedLabel("h1", Qt.TextElideMode.ElideMiddle)
        self.edits = label("", "edit")
        self.facts = label("", "muted")
        self.view = FrameView()
        self.view.cropped.connect(self._cropped)
        self.play = QToolButton()
        self.play.setObjectName("icon")
        self.play.setIconSize(QSize(22, 22))
        self.play.setToolTip("Play")
        self.play.clicked.connect(self.toggle_play)
        self.time = label("0:00.0", "muted")
        self.time.setMinimumWidth(64)
        self.trim = TrimBar()
        self.trim.trimmed.connect(self._trimmed)
        self.trim.seeked.connect(self.seek)
        self.start_here = button("Start here")
        self.end_here = button("End here")
        self.start_here.setToolTip("The clip starts at the frame shown")
        self.end_here.setToolTip("The clip ends at the frame shown")
        self.start_here.clicked.connect(lambda: self._set_trim(start=self.position))
        self.end_here.clicked.connect(lambda: self._set_trim(end=self.position))
        self.crop_button = button("Crop", "crop")
        self.crop_button.setCheckable(True)
        self.crop_button.setToolTip("Drag a box on the picture to keep only that part")
        self.crop_button.toggled.connect(self._crop_mode)
        self.uncrop = button("No crop")
        self.uncrop.clicked.connect(lambda: self._cropped(None))
        self.trim.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        clip_tools = QWidget()
        clip_tools.setLayout(column(row(self.play, self.time, self.trim, spacing=8),
                                    row(self.start_here, self.end_here, None, self.uncrop, self.crop_button,
                                        spacing=8), spacing=8))
        self.card_editor = CardEditor()
        self.card_editor.changed.connect(self._card_edited)
        self.tools = QStackedWidget()
        self.tools.addWidget(clip_tools)
        self.tools.addWidget(self.card_editor)
        head = row(self.name, 12, self.edits, spacing=0)
        head.setStretch(0, 1)
        editor = boxed(column(column(head, self.facts, spacing=2), self.view, self.tools, spacing=12,
                              margins=(18, 16, 18, 16)))
        editor.layout().setStretch(1, 1)
        self.centre = QStackedWidget()
        self.centre.addWidget(drop)
        self.centre.addWidget(editor)
        return self.centre

    def _right(self) -> QFrame:
        self.save_as = Segmented([("One video", None), ("Separately", None)])
        self.save_as.changed.connect(lambda _i: self._refresh())
        self.save_as_note = label("", "small", wrap=True)
        self.save_as_box = QWidget()
        self.save_as_box.setLayout(column(section("Save as"), self.save_as, self.save_as_note, 8, spacing=8))
        self.result = label("", wrap=True)
        self.quality = combo(*(words for words, *_ in QUALITIES))
        self.quality.currentIndexChanged.connect(lambda _i: self._refresh())
        self.quality_note = label("", "small", wrap=True)
        self.codec = combo(*(words for words, *_ in CODECS))
        self.codec.currentIndexChanged.connect(lambda _i: self._refresh())
        self.codec_note = label("", "small", wrap=True)
        self.same_size = QCheckBox("Make every clip the same size")
        self.same_size.setChecked(True)
        self.same_size.toggled.connect(lambda _on: self._refresh())
        self.same_size_note = label("", "small", wrap=True)
        self.fades = QCheckBox("Fade in and out of title cards")
        self.fades.setChecked(True)
        for box in (self.same_size, self.fades):
            box.setCursor(Qt.CursorShape.PointingHandCursor)
        self.join_settings = QWidget()
        self.join_settings.setLayout(column(section("Joining"), self.same_size, self.same_size_note, 4, self.fades,
                                            8, spacing=8))
        self.out_label = ElidedLabel(None, Qt.TextElideMode.ElideMiddle)
        self.out_parent = ElidedLabel("small", Qt.TextElideMode.ElideMiddle)
        self.change_out = button("Change…")
        self.change_out.clicked.connect(self._choose_out)
        inside = column(self.save_as_box, section("Result"), self.result, 12, section("Quality"), self.quality,
                        self.quality_note, 12, section("Format"), self.codec, self.codec_note, 12, self.join_settings,
                        section("Save to"), column(self.out_label, self.out_parent, spacing=2), None, spacing=8,
                        margins=(16, 16, 16, 16))
        inside.insertWidget(inside.count() - 1, self.change_out, 0, Qt.AlignmentFlag.AlignLeft)
        holder = QWidget()
        holder.setLayout(inside)
        panel = boxed(column(FitScroll(holder)))
        panel.setFixedWidth(OUTPUT_WIDTH)
        return panel

    def _bottom_bar(self) -> QFrame:
        self.status = label("", "muted")
        self.start = button("Start", "play", "primary", "white")
        self.start.clicked.connect(self.start_run)
        idle = QWidget()
        idle.setLayout(row(self.status, None, self.start, spacing=8, margins=(20, 10, 16, 10)))
        self.run_stage = label("")
        self.run_count = label("", "muted")
        self.run_bar = QProgressBar()
        self.run_bar.setTextVisible(False)
        self.run_bar.setFixedHeight(8)
        self.run_bar.setRange(0, 1000)
        self.stop = button("Stop", "stop")
        self.stop.clicked.connect(self.stop_run)
        running = QWidget()
        running.setLayout(row(column(row(self.run_stage, None, self.run_count, spacing=8), self.run_bar, spacing=8),
                              28, self.stop, spacing=0, margins=(20, 10, 16, 10)))
        self.bottom = QStackedWidget()
        self.bottom.addWidget(idle)
        self.bottom.addWidget(running)
        bar = boxed(row(self.bottom), "bottombar")
        bar.setFixedHeight(68)
        return bar

    # ------------------------------------------------------------------ the list
    def clips(self) -> list[Clip]:
        return [i for i in self.items if isinstance(i, Clip)]

    def add_videos_from(self, paths: Sequence[Path]) -> list[str]:
        """Adds the videos among `paths` (folders are looked into) after the selected item; gives what was skipped."""
        files: list[Path] = []
        for p in paths:
            p = Path(p)
            if p.is_dir():
                files += sorted(f for f in p.rglob("[!.]*") if f.suffix.lower() in VIDEO_SUFFIXES and f.is_file())
            elif p.is_file():
                files.append(p)
        skipped: list[str] = []
        at = len(self.items) if self.current is None else self.current + 1
        first_new = at
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for f in files:
                try:
                    info = self.infos.get(f) or self.probe(f)
                except VideoError as e:
                    skipped.append(str(e))
                    continue
                self.infos[f] = info
                self.items.insert(at, Clip(f))
                at += 1
                self.thumbs.request(f, min(1.0, info.duration / 2))
        finally:
            QApplication.restoreOverrideCursor()
        if self.out_root is None and self.clips():
            self.out_root = default_out_root(self.clips()[0].src.parent, VIDEOS_FOLDER, "Videos")
        self._rebuild(first_new if at > first_new else self.current)
        more = f" And {len(skipped) - SHOWN_SKIPPED:,} more like it." if len(skipped) > SHOWN_SKIPPED else ""
        self.error = " ".join(skipped[:SHOWN_SKIPPED]) + more if skipped else None
        self._refresh()
        return skipped

    def insert_card(self, card: TitleCard) -> None:
        at = len(self.items) if self.current is None else self.current + 1
        self.items.insert(at, card)
        self._rebuild(at)
        self.card_editor.title.setFocus()

    def remove(self, index: int) -> None:
        del self.items[index]
        self._rebuild(min(index, len(self.items) - 1) if self.items else None)

    def move(self, index: int, step: int) -> None:
        to = index + step
        if 0 <= index < len(self.items) and 0 <= to < len(self.items):
            self.items[index], self.items[to] = self.items[to], self.items[index]
            self._rebuild(to)

    def _rebuild(self, select: int | None) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for i, item in enumerate(self.items):
            entry = QListWidgetItem()
            entry.setData(Qt.ItemDataRole.UserRole, i)
            widget = self._row(item)
            self.list.addItem(entry)
            self.list.setItemWidget(entry, widget)
            self._fill_row(i)
            entry.setSizeHint(QSize(0, widget.sizeHint().height()))
        self.list.blockSignals(False)
        self.current = None
        if select is not None and 0 <= select < len(self.items):
            self.list.setCurrentRow(select)
        else:
            self._select(-1)
        self._refresh()

    def _row(self, item: Item) -> ItemRow:
        r = ItemRow(isinstance(item, TitleCard))
        r.removed.connect(lambda: self.remove(self._index_of(r)))
        r.moved.connect(lambda step: self.move(self._index_of(r), step))
        return r

    def _fill_row(self, index: int) -> None:
        entry = self.list.item(index)
        r = self.list.itemWidget(entry) if entry is not None else None
        if not isinstance(r, ItemRow):
            return
        item, last = self.items[index], len(self.items) - 1
        if isinstance(item, TitleCard):
            r.show_item(item.title or "Title card", f"Title card · {item.seconds:g} s", "", index == 0,
                        index == last)
        else:
            info = self.infos[item.src]
            r.show_item(item.src.name, self._clip_detail(item, info), self._edits_text(item, info), index == 0,
                        index == last)
            if (image := self.thumb_cache.get(item.src)) is not None:
                r.show_thumb(image)

    def _index_of(self, widget: QWidget) -> int:
        for i in range(self.list.count()):
            if self.list.itemWidget(self.list.item(i)) is widget:
                return i
        return -1

    @staticmethod
    def _clip_detail(clip: Clip, info: VideoInfo) -> str:
        """The length and picture size the clip has in the saved video."""
        w, h = (clip.crop.w, clip.crop.h) if clip.crop else (info.width, info.height)
        return f"{clock(kept_seconds(clip, info)).removesuffix('.0')} · {w}×{h}"

    @staticmethod
    def _edits_text(clip: Clip, info: VideoInfo) -> str:
        parts = []
        if clip.start > 0 or clip.end is not None:
            end = info.duration if clip.end is None else clip.end
            parts.append(f"Keeps {clock(clip.start)} – {clock(end)}")
        if clip.crop:
            parts.append(f"Cropped to {clip.crop.w}×{clip.crop.h}")
        return "  ·  ".join(parts)

    def _reordered(self) -> None:
        order = [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]
        moved_to = self.list.currentRow()
        self.items = [self.items[i] for i in order]
        self._rebuild(moved_to)


    # ------------------------------------------------------------------ the item being edited
    def _select(self, index: int) -> None:
        self.playback.stop()
        self.current = index if 0 <= index < len(self.items) else None
        self.view.set_crop(None, False)
        self.crop_button.blockSignals(True)
        self.crop_button.setChecked(False)
        self.crop_button.blockSignals(False)
        item = self.items[self.current] if self.current is not None else None
        if isinstance(item, Clip):
            info = self.infos[item.src]
            self.tools.setCurrentIndex(0)
            self.name.set_full_text(item.src.name)
            self.facts.setText(f"{clock(info.duration).removesuffix('.0')}  ·  {info.width}×{info.height}  ·  "
                               f"{float(info.fps):.4g} fps  ·  {size_text(info.size_bytes)}"
                               + ("  ·  HDR" if info.hdr else ""))
            self.view.show_frame(None, (info.width, info.height))
            self.view.set_crop(item.crop, False)
            self.seek(item.start)
        elif isinstance(item, TitleCard):
            self.tools.setCurrentIndex(1)
            self.name.set_full_text("Title card")
            self.facts.setText("Shown between clips, with a fade in and out.")
            self.card_editor.show_card(item)
            self._show_card(item)
        self._refresh()

    def _show_card(self, card: TitleCard) -> None:
        size = self._frame_size()
        self.view.show_frame(card_image(card, (size[0] // 2, size[1] // 2)), size)

    def _frame_size(self) -> tuple[int, int]:
        clips = self.clips()
        if not clips:
            return 1920, 1080
        try:
            return output_size(clips, self.settings())
        except VideoError:
            info = self.infos[clips[0].src]
            return info.width, info.height

    def _clip(self) -> tuple[Clip, VideoInfo] | None:
        item = self.items[self.current] if self.current is not None else None
        return (item, self.infos[item.src]) if isinstance(item, Clip) else None

    def seek(self, seconds: float) -> None:
        got = self._clip()
        if got is None:
            return
        clip, info = got
        self.position = min(max(0.0, seconds), info.duration)
        self.time.setText(clock(self.position))
        self.trim.show_clip(info.duration, clip.start, info.duration if clip.end is None else clip.end,
                            self.position)
        if self.playback.playing:
            self._play_from(self.position)
        else:
            self.grabber.request(clip.src, self.position)

    def toggle_play(self) -> None:
        if self.playback.playing:
            self.playback.stop()
        else:
            got = self._clip()
            if got is not None:
                clip, info = got
                end = info.duration if clip.end is None else clip.end
                self._play_from(clip.start if self.position >= end - 0.05 else self.position)
        self._show_play_state()

    def _play_from(self, seconds: float) -> None:
        got = self._clip()
        if got is None:
            return
        clip, info = got
        end = info.duration if clip.end is None else clip.end
        self.playback.play(info, seconds, end)
        self._show_play_state()

    def _show_play_state(self) -> None:
        playing = self.playback.playing
        self.play.setIcon(QIcon(icon("stop" if playing else "play", TEXT, 22)))
        self.play.setToolTip("Pause" if playing else "Play")

    def _show_grabbed(self, path: Path, seconds: float, image: QImage) -> None:
        got = self._clip()
        if got is not None and got[0].src == path and not self.playback.playing:
            self.view.show_frame(image)

    def _show_played(self, image: QImage, seconds: float) -> None:
        self.position = seconds
        self.time.setText(clock(seconds))
        self.trim.set_position(seconds)
        self.view.show_frame(image)

    def _played_to_end(self) -> None:
        self.playback.stop()
        self._show_play_state()

    def _show_thumb(self, path: Path, seconds: float, image: QImage) -> None:
        self.thumb_cache[path] = image
        for i, item in enumerate(self.items):
            if isinstance(item, Clip) and item.src == path:
                self._fill_row(i)

    def _replace(self, new: Item) -> None:
        assert self.current is not None
        self.items[self.current] = new
        self._fill_row(self.current)
        self._refresh()

    def _trimmed(self, start: float, end: float) -> None:
        got = self._clip()
        if got is None:
            return
        clip, info = got
        self._replace(dataclasses.replace(clip, start=round(start, 3),
                                          end=None if end >= info.duration - 0.001 else round(end, 3)))

    def _set_trim(self, start: float | None = None, end: float | None = None) -> None:
        got = self._clip()
        if got is None:
            return
        clip, info = got
        new_start = clip.start if start is None else start
        new_end = (info.duration if clip.end is None else clip.end) if end is None else end
        if new_end - new_start < MIN_KEPT:
            return
        self._trimmed(new_start, new_end)
        self.trim.show_clip(info.duration, new_start, new_end, self.position)

    def _crop_mode(self, on: bool) -> None:
        got = self._clip()
        if got is None:
            return
        clip, info = got
        if on and clip.crop is None:
            self.view.set_crop(Crop(0, 0, info.width - info.width % 2, info.height - info.height % 2), True)
        else:
            self.view.set_crop(clip.crop, on)

    def _cropped(self, crop: Crop | None) -> None:
        got = self._clip()
        if got is None:
            return
        clip, info = got
        whole = crop is not None and crop.w >= info.width - 1 and crop.h >= info.height - 1
        self._replace(dataclasses.replace(clip, crop=None if whole else crop))
        self.view.set_crop(crop, self.crop_button.isChecked())

    def _card_edited(self, card: TitleCard) -> None:
        if self.current is not None and isinstance(self.items[self.current], TitleCard):
            self._replace(card)
            self._show_card(card)

    # ------------------------------------------------------------------ saving
    def joining(self) -> bool:
        """One video from everything in the list; a single clip with title cards is joined to them."""
        clips = len(self.clips())
        if clips > 1:
            return self.save_as.index() == 0
        return clips == 1 and len(self.items) > 1

    def settings(self) -> VideoSettings:
        _words, h264, hevc, _note = QUALITIES[self.quality.currentIndex()]
        codec = CODECS[self.codec.currentIndex()][1]
        return VideoSettings(codec=codec, crf=h264 if codec is Codec.H264 else hevc,
                             same_size=self.same_size.isChecked(), fade=0.5 if self.fades.isChecked() else 0.0)

    def jobs(self) -> list[tuple[list[Item], Path]]:
        """What Start makes: one joined video, or one video per clip; title cards go only into a joined video."""
        clips = self.clips()
        if not clips or self.out_root is None:
            return []
        if self.joining():
            return [(list(self.items), self.out_root / output_name(clips[0].src, len(clips) - 1))]
        return [([c], self.out_root / output_name(c.src, 0)) for c in clips]

    def set_blocked(self, reason: str | None) -> None:
        self.blocked = reason
        self._refresh()

    def start_run(self) -> None:
        jobs = self.jobs()
        if not jobs or self.worker.running or self.blocked:
            return
        assert self.out_root is not None
        if reason := unwritable(self.out_root):
            self.error = reason
            self._refresh()
            return
        self.out_root.mkdir(parents=True, exist_ok=True)
        taken: set[Path] = set()
        placed = []
        for items, dst in jobs:  # two clips with one name get "name (2)"
            path = free_path(dst.parent, dst.name)
            while path in taken:
                path = free_path(dst.parent, f"{path.stem} (2){path.suffix}")
            taken.add(path)
            placed.append((items, path))
        self.playback.stop()
        self.error = None
        self.run_stage.setText("Getting ready…")
        self.run_count.setText("")
        self.run_bar.setValue(0)
        self.worker.start(placed, self.settings(), self.out_root)
        self._refresh()
        self.running_changed.emit(True)

    def stop_run(self) -> None:
        self.worker.stop()
        self.stop.setEnabled(False)
        self.run_stage.setText("Stopping…")

    def _show_progress(self, stage: str, fraction: float, index: int, total: int) -> None:
        self.run_stage.setText(stage + "…")
        self.run_count.setText(f"Video {index + 1} of {total}" if total > 1 else f"{round(fraction * 100)}%")
        self.run_bar.setValue(round(fraction * 1000))

    def _show_finished(self, run: VideoRun) -> None:
        self.last_run = run
        self.stop.setEnabled(True)
        self._refresh()
        self.running_changed.emit(False)
        if self.isVisible():
            VideoDoneDialog(self, run).exec()

    def _choose_videos(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Choose videos", "", VIDEO_TYPES)
        if files:
            self.add_videos_from([Path(f) for f in files])

    def _choose_out(self) -> None:
        if folder := QFileDialog.getExistingDirectory(self, "Choose where to save the videos"):
            self.out_root = Path(folder)
            self._refresh()

    # ------------------------------------------------------------------ showing the state
    def _refresh(self) -> None:
        running = self.worker.running
        clips = self.clips()
        cards = len(self.items) - len(clips)
        self.centre.setCurrentIndex(1 if self.current is not None else 0)
        self.list_or_empty.setCurrentIndex(1 if self.items else 0)
        self.save_as_box.setVisible(len(clips) > 1)
        joining = self.joining()
        self.save_as_note.setText("Title cards go between the clips." if joining else
                                  "Each clip is saved as its own video; title cards are left out.")
        self.join_settings.setVisible(joining)
        self.same_size_note.setText(
            "Clips of another shape get black bars, so the picture never jumps in size." if self.same_size.isChecked()
            else "Each clip keeps its own pixels, centred in a frame big enough for the largest.")
        self.quality_note.setText(QUALITIES[self.quality.currentIndex()][3])
        self.codec_note.setText(CODECS[self.codec.currentIndex()][2])
        self.result.setText(self._result_text())
        self._show_out_root()
        for w in (self.add_videos, self.add_card, self.change_out, self.list, self.tools, self.view, self.save_as,
                  self.quality, self.codec, self.join_settings):
            w.setEnabled(not running)
        got = self._clip()
        self.edits.setText(self._edits_text(*got) if got else "")
        if got is not None:
            self.uncrop.setVisible(got[0].crop is not None)
        self._show_play_state()
        total = sum(kept_seconds(c, self.infos[c.src]) for c in clips) + sum(
            i.seconds for i in self.items if isinstance(i, TitleCard) and joining)
        parts = [f"{len(clips)} video{'s' if len(clips) != 1 else ''}"] if clips else []
        if cards and joining:
            parts.append(f"{cards} title card{'s' if cards != 1 else ''}")
        if clips:
            parts.append(duration_text(total) + " in all")
        self.status.setText(self.error or self.blocked or ("  ·  ".join(parts) if parts else "Add videos to start."))
        self.status.setObjectName("warn" if self.error else "muted")
        self.status.style().polish(self.status)
        self.start.setEnabled(bool(self.jobs()) and not running and not self.blocked)
        self.bottom.setCurrentIndex(1 if running else 0)

    def _show_out_root(self) -> None:
        """The folder's name in full where it fits, and the folder holding it under it, as Photos shows it."""
        if self.out_root is None:
            self.out_label.set_full_text("Chosen after adding videos")
            self.out_label.setObjectName("muted")
            self.out_parent.hide()
        else:
            self.out_label.set_full_text(self.out_root.name or str(self.out_root))
            self.out_label.setObjectName("")
            self.out_parent.set_full_text(f"in {self.out_root.parent}")
            self.out_parent.setVisible(self.out_root.parent != self.out_root)
        self.out_label.style().polish(self.out_label)

    def _result_text(self) -> str:
        clips = self.clips()
        if not clips:
            return "Nothing yet."
        if self.joining():
            w, h = self._frame_size()
            return f"One video, {w}×{h}, from {len(clips)} clip{'s' if len(clips) != 1 else ''}."
        return f"{len(clips)} videos, one per clip." if len(clips) > 1 else "One video."

    def shutdown(self) -> None:
        self.playback.close()
        self.grabber.stop()
        self.thumbs.stop()


class VideoDoneDialog(Sheet):
    """What a video run made, the space it saved, and anything to look at."""

    def __init__(self, parent: QWidget | None, run: VideoRun) -> None:
        ended = run.stopped or bool(run.errors)
        title = ("Stopped" if run.stopped else "All done" if not run.errors
                 else "Some videos couldn't be made" if run.results else "Could not finish")
        mark = status_mark("stop", WARN, WARN_SOFT) if ended else status_mark("check", OK, OK_SOFT)
        super().__init__(parent, title, 500, f"Saved to {run.out_root}", mark)
        before = sum(r.bytes_in for r in run.results)
        after = sum(r.bytes_out for r in run.results)
        facts: list[tuple[str, str]] = [("Made", f"{len(run.results)} video{'s' if len(run.results) != 1 else ''}")]
        if run.results:
            smaller = f", {round(100 * (1 - after / before))}% smaller" if before and after < before else ""
            facts.append(("Space", f"{size_text(before)} → {size_text(after)}{smaller}"))
            facts.append(("Length", duration_text(sum(r.seconds for r in run.results))))
            vmafs = [r.vmaf for r in run.results if r.vmaf is not None]
            if vmafs:
                facts.append(("Quality", f"Looks the same as the originals (scored {min(vmafs):.0f} of 100)"))
        facts.append(("Time", duration_text(run.elapsed)))
        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        for i, (name, value) in enumerate(facts):
            grid.addWidget(label(name, "muted"), i, 0)
            grid.addWidget(label(value), i, 1)
        self.body.addLayout(grid)
        notes = [*run.errors, *(w for r in run.results for w in r.warnings)]
        if notes:
            box = column(spacing=4, margins=(14, 10, 14, 10))
            if len(notes) > SHOWN_NOTES:
                notes[SHOWN_NOTES:] = [f"And {len(notes) - SHOWN_NOTES} more."]
            for text in notes:
                box.addLayout(row(icon_label("alert", WARN, 16), label(text, "small", wrap=True), spacing=8))
            self.body.addSpacing(6)
            self.body.addWidget(boxed(box, "warnbox"))
        if run.results:
            play = button("Play", "play")
            play.clicked.connect(lambda: self._open(run.results[0].dst))
            self.buttons.addWidget(play)
        folder = button("Open folder", "open", "primary", "white")
        folder.clicked.connect(lambda: self._open(run.out_root))
        self.buttons.addWidget(folder)
        close = button("Close")
        close.clicked.connect(self.accept)
        self.buttons.insertWidget(1, close)

    def _open(self, path: Path) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        self.accept()
