"""A painted, virtualised grid of photo thumbnails in titled sections, with selection and dragging."""

from __future__ import annotations

import bisect
from collections import OrderedDict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from PySide6.QtCore import QEvent, QMimeData, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor, QCursor, QDrag, QFont, QHideEvent, QImage, QKeyEvent, QKeySequence, QMouseEvent, QPainter, QPainterPath,
    QPaintEvent, QPen, QPixmap, QResizeEvent, QShowEvent,
)
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QFrame, QRubberBand

from app.ui.theme import (
    ACCENT, ACCENT_DARK, ACCENT_SOFT, FAIL, MUTED, OK, PANEL, TEXT, WARN, WARN_SOFT, icon,
)

MIME = "application/x-ivet-photos"
State = Literal["running", "done", "failed"]
BADGES = {
    "no place": ("No place", "pin", WARN, WARN_SOFT),
    "no date": ("No date", "calendar", WARN, WARN_SOFT),
    "borrowed": ("Place borrowed", "pin", ACCENT_DARK, ACCENT_SOFT),
    "raw preview": ("Raw preview", "alert", WARN, WARN_SOFT),
}
PLACEHOLDER = "#E6E9ED"


def photos_mime(paths: Sequence[Path]) -> QMimeData:
    mime = QMimeData()
    mime.setData(MIME, "\n".join(str(p) for p in paths).encode("utf-8"))
    return mime


def paths_from_mime(mime: QMimeData) -> list[Path]:
    if not mime.hasFormat(MIME):
        return []
    return [Path(line) for line in bytes(mime.data(MIME).data()).decode("utf-8").splitlines() if line]


@dataclass(frozen=True)
class Section:
    """`place` is shown with a pin under the title; `place_missing` shows "No place" there instead."""

    title: str
    detail: str
    photos: tuple[Path, ...]
    place: str | None = None
    place_missing: bool = False
    selectable_header: bool = False

    @property
    def has_header(self) -> bool:
        return bool(self.detail or self.place or self.place_missing or self.selectable_header)


@dataclass(frozen=True)
class _Placed:
    """Where one section sits, in content coordinates."""

    top: int
    title_y: int | None
    header_y: int | None
    grid_y: int
    rows: int
    bottom: int


@dataclass
class _Press:
    at: QPoint  # content coordinates
    photo: Path | None
    deferred: bool = False  # a press on a selected photo selects it alone on release, unless it drags
    base: set[Path] = field(default_factory=set)  # kept while a rubber band or a circle drag goes on
    mark: bool | None = None  # a press on a photo's circle: the run it drags over is selected (True) or let go
    end: Path | None = None  # the last photo a circle drag reached
    view: QPoint | None = None  # the pointer, in viewport coordinates, for scrolling at the edges


class PhotoCanvas(QAbstractScrollArea):
    """A click on a photo starts a run: pointing at another photo shows the run between them, a click takes it."""

    selection_changed = Signal(list)  # list[Path], in display order
    current_changed = Signal(object)  # Path
    thumbs_wanted = Signal(list)  # list[Path], nearest first

    NAME_H, GAP = 26, 12
    CIRCLE = 38  # the corner of a photo whose press selects it without letting the others go
    EDGE, SCROLL_MAX = 28, 40  # a drag this close to the top or bottom scrolls, at most this far per tick
    TITLE_H, HEADER_H, HEADER_GAP, SECTION_GAP = 34, 28, 8, 18
    CACHED = 400

    def __init__(self) -> None:
        super().__init__()
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.viewport().setAutoFillBackground(False)
        self.verticalScrollBar().valueChanged.connect(self._scrolled)
        self._sections: list[Section] = []
        self._placed: list[_Placed] = []
        self._bottoms: list[int] = []
        self._order: list[Path] = []
        self._index: dict[Path, int] = {}  # photo -> place in display order
        self._where: dict[Path, tuple[int, int]] = {}  # photo -> (section, index in it)
        self._min_cell = 144
        self._columns, self._cell = 1, 144
        self._height = 0
        self._selected: set[Path] = set()
        self._anchor: Path | None = None
        self._run_open = False  # the anchor was clicked: pointing at another photo shows the run to it
        self._run: tuple[int, int] | None = None  # the run shown, as first and last place in display order
        self._run_end: Path | None = None  # the photo the run was pointed at, which shows its count
        self._pointer: QPoint | None = None  # in viewport coordinates, while over the photos
        self._current: Path | None = None
        self._badges: dict[Path, tuple[str, ...]] = {}
        self._states: dict[Path, State] = {}
        self._thumbs: OrderedDict[Path, QImage] = OrderedDict()
        self._scaled: dict[Path, QPixmap] = {}
        self._asked: set[Path] = set()
        self._press: _Press | None = None
        self._hover: Path | None = None
        self._band = QRubberBand(QRubberBand.Shape.Rectangle, self.viewport())
        self.viewport().setMouseTracking(True)
        self._scroller = QTimer(self)
        self._scroller.setInterval(30)
        self._scroller.timeout.connect(self._autoscroll)

    # ------------------------------------------------------------------ content
    def set_sections(self, sections: Sequence[Section]) -> None:
        self._sections = list(sections)
        self._order = [p for s in self._sections for p in s.photos]
        self._index = {p: i for i, p in enumerate(self._order)}
        self._where = {p: (si, i) for si, s in enumerate(self._sections) for i, p in enumerate(s.photos)}
        self._selected &= self._where.keys()
        if self._anchor not in self._where:
            self._anchor = None
            self._close_run()
        if self._current not in self._where:
            self._current = None
        if self._hover not in self._where:
            self._hover = None
        self._relayout()
        self._request_near()
        self._follow_pointer()
        self.viewport().update()

    def set_badges(self, badges: dict[Path, tuple[str, ...]]) -> None:
        self._badges = badges
        self.viewport().update()

    def set_states(self, states: dict[Path, State]) -> None:
        self._states = states
        self.viewport().update()

    def set_cell(self, min_px: int) -> None:
        self._min_cell = min_px
        self._relayout()
        self.viewport().update()

    def set_thumbnail(self, path: Path, image: QImage) -> None:
        """A thumbnail this canvas asked for; a null image marks a file that cannot be shown."""
        if path not in self._asked:
            return
        self._asked.discard(path)
        self._thumbs[path] = image
        self._thumbs.move_to_end(path)
        self._scaled.pop(path, None)
        while len(self._thumbs) > self.CACHED:
            old, _ = self._thumbs.popitem(last=False)
            self._scaled.pop(old, None)
        if path in self._where:
            self.viewport().update(self.cell_rect(path).translated(0, -self._top()))

    # ------------------------------------------------------------------ selection
    def selected(self) -> list[Path]:
        return [p for p in self._order if p in self._selected]

    def select(self, paths: Iterable[Path]) -> None:
        self._close_run()
        self._set_selection({p for p in paths if p in self._where})

    def clear_selection(self) -> None:
        self._close_run()
        self._set_selection(set())

    def current(self) -> Path | None:
        return self._current

    def run_size(self) -> int:
        """How many photos a click would take, while a run is shown."""
        return self._run[1] - self._run[0] + 1 if self._run else 0

    def _open_run(self, photo: Path) -> None:
        self._anchor, self._run_open = photo, True
        self._show_run(None)

    def _close_run(self) -> None:
        self._run_open = False
        self._show_run(None)

    def _show_run(self, end: Path | None) -> None:
        """Shows the run from the anchor to `end`; None hides it."""
        run = None
        if self._run_open and end is not None and self._anchor is not None and end != self._anchor:
            first, last = sorted((self._index[self._anchor], self._index[end]))
            run = first, last
        if run != self._run:
            self._run, self._run_end = run, end if run else None
            self.viewport().update()

    def _follow_pointer(self) -> None:
        """Points the run at the photo under the pointer; between photos it keeps the run it had."""
        if self._run_open and self._pointer is not None:
            photo = self._photo_at(self._pointer + QPoint(0, self._top()))
            if photo is not None:
                self._show_run(photo)

    def _set_selection(self, chosen: set[Path]) -> None:
        if chosen != self._selected:
            self._selected = chosen
            self.selection_changed.emit(self.selected())
            self.viewport().update()

    def _set_current(self, photo: Path) -> None:
        if photo != self._current:
            self._current = photo
            self.current_changed.emit(photo)

    def _range(self, a: Path, b: Path) -> set[Path]:
        i, j = sorted((self._index[a], self._index[b]))
        return set(self._order[i : j + 1])

    # ------------------------------------------------------------------ layout
    def _top(self) -> int:
        return self.verticalScrollBar().value()

    def _row_h(self) -> int:
        return self._cell + self.NAME_H + self.GAP

    def _relayout(self) -> None:
        width = max(1, self.viewport().width())
        self._columns = max(1, (width + self.GAP) // (self._min_cell + self.GAP))
        cell = (width - (self._columns - 1) * self.GAP) // self._columns
        if cell != self._cell:
            self._cell = cell
            self._scaled.clear()
        placed, y = [], 0
        for i, s in enumerate(self._sections):
            if i:
                y += self.SECTION_GAP
            top = y
            title_y = header_y = None
            if s.title:
                title_y, y = y, y + self.TITLE_H
            if s.has_header:
                header_y, y = y, y + self.HEADER_H
            if title_y is not None or header_y is not None:
                y += self.HEADER_GAP
            rows = -(-len(s.photos) // self._columns)
            grid_y = y
            y += max(0, rows * self._row_h() - self.GAP)
            placed.append(_Placed(top, title_y, header_y, grid_y, rows, y))
        self._placed, self._height = placed, y
        self._bottoms = [p.bottom for p in placed]
        bar = self.verticalScrollBar()
        bar.setRange(0, max(0, self._height - self.viewport().height()))
        bar.setPageStep(self.viewport().height())
        bar.setSingleStep(max(1, self._row_h() // 3))

    def cell_rect(self, photo: Path) -> QRect:
        """The photo's cell, name included, in content coordinates."""
        si, i = self._where[photo]
        placed = self._placed[si]
        row, col = divmod(i, self._columns)
        return QRect(col * (self._cell + self.GAP), placed.grid_y + row * self._row_h(), self._cell,
                     self._cell + self.NAME_H)

    def _sections_in(self, y0: int, y1: int) -> Iterator[int]:
        for si in range(bisect.bisect_left(self._bottoms, y0), len(self._placed)):
            if self._placed[si].top > y1:
                return
            yield si

    def _photos_in(self, y0: int, y1: int) -> Iterator[Path]:
        """Photos whose cell overlaps content rows y0..y1, in display order."""
        for si in self._sections_in(y0, y1):
            placed, photos = self._placed[si], self._sections[si].photos
            if not placed.rows:
                continue
            first = max(0, (y0 - placed.grid_y) // self._row_h())
            last = min(placed.rows - 1, (y1 - placed.grid_y) // self._row_h())
            yield from photos[first * self._columns : (last + 1) * self._columns]

    def _photo_at(self, pos: QPoint) -> Path | None:
        for si in self._sections_in(pos.y(), pos.y()):
            placed, photos = self._placed[si], self._sections[si].photos
            dy = pos.y() - placed.grid_y
            if dy < 0 or dy % self._row_h() >= self._cell + self.NAME_H:
                continue
            col, dx = divmod(pos.x(), self._cell + self.GAP)
            i = dy // self._row_h() * self._columns + col
            if dx < self._cell and col < self._columns and i < len(photos):
                return photos[i]
        return None

    def circle_rect(self, photo: Path) -> QRect:
        """The corner of the photo that holds its selection circle, in content coordinates."""
        cell = self.cell_rect(photo)
        return QRect(cell.x(), cell.y(), self.CIRCLE, self.CIRCLE)

    def section_link_rect(self, si: int) -> QRect | None:
        """The "Select group" link of section `si`, in content coordinates."""
        placed = self._placed[si]
        if not self._sections[si].selectable_header or placed.header_y is None:
            return None
        width = self.fontMetrics().horizontalAdvance("Select group") + 12
        return QRect(self.viewport().width() - width, placed.header_y, width, self.HEADER_H)

    def _link_at(self, pos: QPoint) -> int | None:
        for si in self._sections_in(pos.y(), pos.y()):
            rect = self.section_link_rect(si)
            if rect is not None and rect.contains(pos):
                return si
        return None

    def scroll_to_section(self, si: int) -> None:
        self.verticalScrollBar().setValue(self._placed[si].top)

    def first_visible(self) -> Path | None:
        top = self._top()
        visible = self._photos_in(top, top + self.viewport().height())
        return next((p for p in visible if self.cell_rect(p).bottom() >= top), None)

    # ------------------------------------------------------------------ thumbnails
    def _request_near(self) -> None:
        top, h = self._top(), self.viewport().height()
        order = [*self._photos_in(top, top + h), *self._photos_in(top + h, top + 2 * h),
                 *reversed(list(self._photos_in(max(0, top - h), top)))]
        wanted = [p for p in dict.fromkeys(order) if p not in self._thumbs and p not in self._asked]
        if wanted:
            self._asked.update(wanted)
            self.thumbs_wanted.emit(wanted)

    def _scrolled(self, _value: int) -> None:
        self._request_near()
        self._follow_pointer()
        self.viewport().update()

    # ------------------------------------------------------------------ events
    def hideEvent(self, e: QHideEvent) -> None:  # noqa: N802
        """A hidden view lets its thumbnails go; the disk cache gives them back quickly when it shows again."""
        self._thumbs.clear()
        self._scaled.clear()
        self._asked.clear()
        super().hideEvent(e)

    def showEvent(self, e: QShowEvent) -> None:  # noqa: N802
        super().showEvent(e)
        self._request_near()

    def resizeEvent(self, e: QResizeEvent) -> None:  # noqa: N802
        anchor = self.first_visible()
        offset = self._top() - self.cell_rect(anchor).y() if anchor else 0
        super().resizeEvent(e)
        self._relayout()
        if anchor:
            self.verticalScrollBar().setValue(self.cell_rect(anchor).y() + offset)
        self._request_near()

    def _content(self, e: QMouseEvent) -> QPoint:
        p = e.position().toPoint()
        return QPoint(p.x(), p.y() + self._top())

    def mousePressEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if e.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(e)
        self.setFocus()
        pos = self._content(e)
        ctrl = bool(e.modifiers() & Qt.KeyboardModifier.ControlModifier)
        shift = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        photo = self._photo_at(pos)
        on_circle = photo is not None and self.circle_rect(photo).contains(pos)
        if self._run_open and self._anchor is not None and photo is not None and not (ctrl or shift or on_circle):
            self._close_run()  # the click that ends a run takes it; a drag from here carries the run
            self._set_selection(self._range(self._anchor, photo))
            self._set_current(photo)
            self._press = _Press(pos, photo)
            return None
        self._close_run()
        if (si := self._link_at(pos)) is not None:
            group = set(self._sections[si].photos)
            self._set_selection(self._selected | group if ctrl else group)
            return None
        if photo is None:
            self._press = _Press(pos, None, base=set(self._selected) if ctrl else set())
            if not ctrl:
                self.clear_selection()
            return None
        if on_circle:
            if shift and self._anchor is not None:
                self._set_selection(self._selected | self._range(self._anchor, photo))
            else:
                self._press = _Press(pos, photo, base=set(self._selected), mark=photo not in self._selected,
                                     end=photo)
                self._drag_to(e.position().toPoint())
                self._anchor = photo
            self._set_current(photo)
            return None
        deferred = False
        if shift and self._anchor is not None:
            span = self._range(self._anchor, photo)
            self._set_selection(self._selected | span if ctrl else span)
        elif ctrl:
            self._set_selection(self._selected ^ {photo})
            self._anchor = photo
        elif photo in self._selected:
            deferred = True
        else:
            self._set_selection({photo})
            self._open_run(photo)
        self._set_current(photo)
        self._press = _Press(pos, photo, deferred)
        return None

    def mouseMoveEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        press, view = self._press, e.position().toPoint()
        if press is None:
            self._hover_at(view)
            return
        if press.photo is not None and press.mark is None:
            if (self._content(e) - press.at).manhattanLength() >= QApplication.startDragDistance():
                self._press = None
                if press.photo in self._selected:
                    self._close_run()
                    self.start_drag(self.selected())
            return
        self._drag_to(view)
        if not self._scroller.isActive():
            self._scroller.start()

    def _drag_to(self, view: QPoint) -> None:
        """Follows a rubber band or a circle drag to the pointer."""
        press = self._press
        assert press is not None
        press.view = view
        top = self._top()
        if press.mark is None:
            band = QRect(press.at, view + QPoint(0, top)).normalized()
            self._band.setGeometry(band.translated(0, -top).intersected(self.viewport().rect()))
            self._band.show()
            crossed = {p for p in self._photos_in(band.top(), band.bottom()) if self.cell_rect(p).intersects(band)}
            self._set_selection(press.base | crossed)
            return
        inside = QPoint(min(max(view.x(), 0), self.viewport().width() - 1),
                        min(max(view.y(), 0), self.viewport().height() - 1) + top)
        press.end = self._photo_at(inside) or press.end
        assert press.photo is not None and press.end is not None
        run = self._range(press.photo, press.end)
        self._set_selection(press.base | run if press.mark else press.base - run)

    def _autoscroll(self) -> None:
        """Scrolls while a drag is held near the top or bottom edge, so a long run can be reached."""
        press = self._press
        if press is None or press.view is None:
            self._scroller.stop()
            return
        y, h = press.view.y(), self.viewport().height()
        step = int((min(y - self.EDGE, 0) or max(y - (h - self.EDGE), 0)) / 2)
        bar = self.verticalScrollBar()
        before = bar.value()
        bar.setValue(before + max(-self.SCROLL_MAX, min(self.SCROLL_MAX, step)))
        if bar.value() != before:
            self._drag_to(press.view)

    def _hover_at(self, view: QPoint) -> None:
        self._pointer = view
        self._follow_pointer()
        pos = view + QPoint(0, self._top())
        photo = self._photo_at(pos)
        if photo != self._hover:
            for p in (self._hover, photo):
                if p is not None:
                    self.viewport().update(self.cell_rect(p).translated(0, -self._top()))
            self._hover = photo
        if photo is not None and self.circle_rect(photo).contains(pos):
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.viewport().unsetCursor()

    def viewportEvent(self, e: QEvent) -> bool:  # noqa: N802
        if e.type() == QEvent.Type.Leave:
            self._pointer = None
            if not self.rect().contains(self.mapFromGlobal(QCursor.pos())):  # the scroll bar keeps the run
                self._close_run()
            if self._hover is not None:
                old, self._hover = self._hover, None
                self.viewport().update(self.cell_rect(old).translated(0, -self._top()))
        return super().viewportEvent(e)

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        press, self._press = self._press, None
        self._scroller.stop()
        self._band.hide()
        if press is not None and press.deferred and press.photo is not None:
            self._set_selection({press.photo})
            self._open_run(press.photo)

    def keyPressEvent(self, e: QKeyEvent) -> None:  # noqa: N802
        if e.matches(QKeySequence.StandardKey.SelectAll):
            self._set_selection(set(self._order))
        elif e.key() == Qt.Key.Key_Escape:
            self.clear_selection()
        else:
            super().keyPressEvent(e)

    def start_drag(self, paths: list[Path]) -> None:
        drag = QDrag(self)
        drag.setMimeData(photos_mime(paths))
        if (pm := self._scaled.get(paths[0])) is not None:
            drag.setPixmap(pm.scaled(QSize(64, 64) * pm.devicePixelRatio(), Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation))
        drag.exec(Qt.DropAction.CopyAction)

    # ------------------------------------------------------------------ painting
    def paintEvent(self, e: QPaintEvent) -> None:  # noqa: N802
        top, h = self._top(), self.viewport().height()
        p = QPainter(self.viewport())
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        p.translate(0, -top)
        for si in self._sections_in(top, top + h):
            self._paint_header(p, si)
        for photo in self._photos_in(top, top + h):
            if photo in self._thumbs:
                self._thumbs.move_to_end(photo)
            self._paint_cell(p, photo, self.cell_rect(photo))
        p.end()

    def _font(self, px: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
        f = QFont(self.font())
        f.setPixelSize(px)
        f.setWeight(weight)
        return f

    def _paint_header(self, p: QPainter, si: int) -> None:
        s, placed, width = self._sections[si], self._placed[si], self.viewport().width()
        if placed.title_y is not None:
            p.setFont(self._font(17, QFont.Weight.DemiBold))
            p.setPen(QColor(TEXT))
            p.drawText(QRect(0, placed.title_y, width, self.TITLE_H),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, s.title)
        if placed.header_y is None:
            return
        y, x = placed.header_y, 0
        line = QRect(0, y, width, self.HEADER_H)
        middle = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        p.setFont(self._font(14))
        if s.detail:
            p.setPen(QColor(MUTED))
            p.drawText(line, middle, s.detail)
            x = p.fontMetrics().horizontalAdvance(s.detail) + 16
        if s.place or s.place_missing:
            colour = ACCENT if s.place else WARN
            p.drawPixmap(x, y + (self.HEADER_H - 16) // 2, icon("pin", colour, 16))
            p.setPen(QColor(TEXT if s.place else WARN))
            p.drawText(line.adjusted(x + 20, 0, 0, 0), middle, s.place or "No place")
        if (link := self.section_link_rect(si)) is not None:
            p.setPen(QColor(ACCENT))
            p.drawText(link, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "Select group")

    def _picture(self, photo: Path, size: int) -> QPixmap | None:
        if (pm := self._scaled.get(photo)) is not None:
            return pm
        image = self._thumbs.get(photo)
        if image is None or image.isNull():
            return None
        ratio = self.devicePixelRatioF()
        side = round(size * ratio)
        scaled = image.scaled(QSize(side, side), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                              Qt.TransformationMode.SmoothTransformation)
        pm = QPixmap.fromImage(scaled.copy((scaled.width() - side) // 2, (scaled.height() - side) // 2, side, side))
        pm.setDevicePixelRatio(ratio)
        self._scaled[photo] = pm
        return pm

    def _paint_cell(self, p: QPainter, photo: Path, cell: QRect) -> None:
        img = QRect(cell.x(), cell.y(), cell.width(), cell.width())
        path = QPainterPath()
        path.addRoundedRect(QRectF(img), 8, 8)
        p.fillPath(path, QColor(PLACEHOLDER))
        pm = self._picture(photo, img.width())
        if pm is not None:
            p.save()
            p.setClipPath(path)
            p.drawPixmap(img.topLeft(), pm)
            p.restore()
        elif photo in self._thumbs:  # unreadable
            p.drawPixmap(img.center() - QPoint(12, 12), icon("alert", MUTED, 24))
        state = self._states.get(photo)
        if state == "done":
            p.fillPath(path, QColor(255, 255, 255, 90))
        self._paint_badges(p, self._badges.get(photo, ()), img)
        if photo in self._selected:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(ACCENT), 3))
            p.drawRoundedRect(QRectF(img).adjusted(1.5, 1.5, -1.5, -1.5), 8, 8)
            _mark(p, QPoint(img.x() + 8, img.y() + 8), ACCENT, "check")
        elif self._run is not None and self._run[0] <= self._index[photo] <= self._run[1]:
            wash = QColor(ACCENT)
            wash.setAlpha(70)
            p.fillPath(path, wash)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(ACCENT), 2))
            p.drawRoundedRect(QRectF(img).adjusted(1, 1, -1, -1), 8, 8)
            p.setBrush(QColor(PANEL))  # a hollow mark: taken only by the next click
            p.drawEllipse(QRect(img.x() + 8, img.y() + 8, 22, 22))
            p.drawPixmap(img.x() + 11, img.y() + 11, icon("check", ACCENT, 16))
        elif photo == self._hover:
            p.setPen(QPen(QColor(PANEL), 2))
            p.setBrush(QColor(0, 0, 0, 70))
            p.drawEllipse(QRect(img.x() + 8, img.y() + 8, 22, 22))
        if photo == self._run_end:
            self._paint_count(p, img)
        if state == "done":
            _mark(p, QPoint(img.right() - 30, img.y() + 8), OK, "check")
        elif state == "failed":
            _mark(p, QPoint(img.right() - 30, img.y() + 8), FAIL, "x")
        elif state == "running":
            ring = QRect(img.right() - 30, img.y() + 8, 22, 22)
            p.setPen(QPen(QColor(PANEL), 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(ring)
            pen = QPen(QColor(ACCENT), 3)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawArc(ring, 90 * 16, -250 * 16)
        p.setFont(self._font(12))
        p.setPen(QColor(MUTED))
        name = p.fontMetrics().elidedText(photo.name, Qt.TextElideMode.ElideMiddle, cell.width() - 2)
        p.drawText(QRect(cell.x() + 2, img.bottom() + 5, cell.width() - 2, 18), Qt.AlignmentFlag.AlignLeft, name)

    def _paint_count(self, p: QPainter, img: QRect) -> None:
        """How many photos the run takes, on the photo the pointer is on."""
        p.setFont(self._font(12, QFont.Weight.DemiBold))
        text = f"{self.run_size():,} photos"
        width = p.fontMetrics().horizontalAdvance(text) + 18
        r = QRect(img.right() - 7 - width, img.y() + 8, width, 22)
        pill = QPainterPath()
        pill.addRoundedRect(QRectF(r), 11, 11)
        p.fillPath(pill, QColor(ACCENT))
        p.setPen(QColor(PANEL))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_badges(self, p: QPainter, badges: tuple[str, ...], img: QRect) -> None:
        """Pills along the bottom; a pill that does not fit shows its icon alone."""
        p.setFont(self._font(11, QFont.Weight.DemiBold))
        x = img.x() + 7
        for b in badges:
            text, icon_name, fg, bg = BADGES[b]
            full = p.fontMetrics().horizontalAdvance(text) + 30
            width = full if x + full <= img.right() - 6 else 21
            r = QRect(x, img.bottom() - 27, width, 21)
            pill = QPainterPath()
            pill.addRoundedRect(QRectF(r), 10.5, 10.5)
            p.fillPath(pill, QColor(bg))
            p.drawPixmap(r.x() + (6 if width == full else 3), r.y() + 3, icon(icon_name, fg, 15))
            if width == full:
                p.setPen(QColor(fg))
                p.drawText(r.adjusted(24, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, text)
            x = r.right() + 5


def _mark(p: QPainter, at: QPoint, colour: str, icon_name: str) -> None:
    p.setPen(QPen(QColor(PANEL), 2))
    p.setBrush(QColor(colour))
    p.drawEllipse(QRect(at.x(), at.y(), 22, 22))
    p.drawPixmap(at.x() + 3, at.y() + 3, icon(icon_name, PANEL, 16))
