"""The middle of the window: the photos as a grid, a folder tree or a timeline, and the selection bar."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QIcon, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFrame, QHeaderView, QMenu, QPushButton, QStackedWidget, QTreeWidget,
    QTreeWidgetItem, QWidget,
)

from app.core.dates import CaptureDate
from app.core.place_index import PlaceIndex
from app.core.places import PlaceSource, StampField
from app.ui.canvas import PhotoCanvas, Section, State
from app.ui.dialogs import PlaceChoice, SetDateDialog, SetPlaceDialog, Suggest, TextDialog, town_suggester
from app.ui.kit import Segmented, boxed, button, column, label, link, row
from app.ui.places import NO_PLACE, PlacesView
from app.ui.sources import count_text
from app.ui.theme import ACCENT, ACCENT_DARK, MUTED, TEXT, WARN, icon
from app.ui.workers import SessionWorker, ThumbLoader
from app.workspace.groups import FolderRow, PlaceGroup, day_title, devices, places_label, places_used, time_span
from app.workspace.session import PhotoInfo, Scope, Snapshot

GRID, FOLDERS, TIMELINE, PLACES = range(4)
ALL_DEVICES = "All cameras"
# What the selection bar says with nothing selected, so selecting never moves the photos under the pointer.
# The longest that fits is shown.
SELECT_HINTS = {
    GRID: ("Click a photo, then another to take every photo in between.",
           "Click a photo, then another to take all in between."),
    FOLDERS: ("Click a folder to set a place, date or caption for all its photos.",
              "Click a folder to change all its photos."),
    TIMELINE: ("Click a photo, then another to take all in between, or use “Select group”.",
               "Click a photo, then another to take all in between."),
    PLACES: ("Click a photo, then another to take every photo in between.",
             "Click a photo, then another to take all in between."),
}


def badges(photos: Sequence[PhotoInfo], raw_previews: frozenset[Path] = frozenset()) -> dict[Path, tuple[str, ...]]:
    """What each photo lacks or was guessed, and whether its last run used a raw file's small preview."""
    out = {}
    for p in photos:
        marks = ("no place",) if p.place is None else ("borrowed",) if p.place.source is PlaceSource.BORROWED else ()
        if p.date is None:
            marks += ("no date",)
        if p.src in raw_previews:
            marks += ("raw preview",)
        if marks:
            out[p.src] = marks
    return out


def timeline_sections(snap: Snapshot) -> list[Section]:
    """A day title over the first group of each day; each group says its times and the places it gets."""
    by_src = {p.src: p for p in snap.photos}
    sections, last_day = [], None
    for g in snap.timeline:
        members = [by_src[s] for s in g.photos]
        used = places_used(members)
        place = places_label(used, sum(1 for m in members if not m.place)) if used else None
        if g.day is None:
            title, detail = "No date", count_text(len(g.photos))
        else:
            title = day_title(g.day) if g.day != last_day else ""
            detail = f"{time_span(g.start, g.end)}  ·  {count_text(len(g.photos))}"  # type: ignore[arg-type]
        last_day = g.day
        sections.append(Section(title, detail, g.photos, place=place, place_missing=not used, selectable_header=True))
    return sections


class FolderTree(QTreeWidget):
    """Each input folder and the folders inside it that hold photos, with the place their stamps get."""

    folder_chosen = Signal(object)  # Path | None

    def __init__(self) -> None:
        super().__init__()
        self.setColumnCount(5)
        self.setHeaderLabels(["FOLDER", "PHOTOS", "PLACE ON THE STAMP", "SET BY", "DATES"])
        self.setIndentation(22)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setUniformRowHeights(True)
        header = self.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for col, width in ((0, 220), (1, 70), (3, 110), (4, 130)):
            self.setColumnWidth(col, width)
        self.itemSelectionChanged.connect(self._chosen)

    def show_rows(self, rows: Sequence[FolderRow]) -> None:
        collapsed = {it.data(0, Qt.ItemDataRole.UserRole) for it in self._items() if not it.isExpanded()}
        chosen = self.chosen()
        self.blockSignals(True)
        self.clear()
        for r in rows:
            self._add(self.invisibleRootItem(), r)
        for it in self._items():
            path = it.data(0, Qt.ItemDataRole.UserRole)
            it.setExpanded(path not in collapsed)
            if path == chosen:
                it.setSelected(True)
        self.blockSignals(False)
        if self.chosen() != chosen:
            self.folder_chosen.emit(self.chosen())

    def chosen(self) -> Path | None:
        items = self.selectedItems()
        return items[0].data(0, Qt.ItemDataRole.UserRole) if items else None

    def _items(self) -> list[QTreeWidgetItem]:
        out, todo = [], [self.invisibleRootItem()]
        while todo:
            it = todo.pop()
            for i in range(it.childCount()):
                out.append(it.child(i))
                todo.append(it.child(i))
        return out

    def _add(self, parent: QTreeWidgetItem, r: FolderRow) -> None:
        it = QTreeWidgetItem([r.name, f"{r.count:,}", r.place_label, r.set_by, r.dates])
        it.setData(0, Qt.ItemDataRole.UserRole, r.path)
        it.setIcon(0, QIcon(icon("folder", ACCENT)))
        mine = r.set_by in ("This folder", "Folder above", "All photos")
        missing = r.set_by == "Not set"
        it.setIcon(2, QIcon(icon("pin", WARN if missing else ACCENT if mine else MUTED)))
        if missing:
            it.setForeground(2, QColor(WARN))
        it.setForeground(3, QColor(ACCENT_DARK if r.set_by == "This folder" else MUTED))
        lines = [f"{text}: {count_text(n)}" for text, n in r.places]
        if r.without_place:
            lines.append(f"No place: {count_text(r.without_place)}")
        it.setToolTip(2, "\n".join(lines))
        parent.addChild(it)
        for child in r.children:
            self._add(it, child)

    def _chosen(self) -> None:
        self.folder_chosen.emit(self.chosen())


class PhotosPanel(QFrame):
    """Switches between the views and applies the selection bar's changes through the session worker."""

    current_photo = Signal(object)  # Path

    def __init__(self, worker: SessionWorker, thumbs: ThumbLoader, towns: PlaceIndex | None = None) -> None:
        super().__init__()
        self.setObjectName("panel")
        self.worker = worker
        self.towns = towns
        self.snap: Snapshot | None = None
        self.running = False
        self.run_states: dict[Path, State] = {}
        self.raw_previews: frozenset[Path] = frozenset()
        self.only: frozenset[Path] | None = None  # the grid shows just these photos, as the Done summary asked
        self.views = Segmented([("Grid", "grid"), ("Folders", "tree"), ("Timeline", "timeline"), ("Places", "pin")])
        self.device = QComboBox()
        self.device.setMinimumWidth(170)
        self.count_label = label("", "muted")
        self.show_all = link("Show all")
        self.show_all.clicked.connect(lambda: self.show_only(None))
        self.grid, self.timeline = PhotoCanvas(), PhotoCanvas()
        self.tree = FolderTree()
        self.places = PlacesView()
        for canvas in (self.grid, self.timeline, self.places.canvas):
            canvas.thumbs_wanted.connect(thumbs.request)
            thumbs.ready.connect(canvas.set_thumbnail)
            canvas.selection_changed.connect(lambda _: self._show_selection())
            canvas.current_changed.connect(self.current_photo)
        self.tree.folder_chosen.connect(lambda _: self._show_selection())
        folders = QWidget()
        folders.setLayout(column(self.tree, label("A place set on a folder goes on every photo inside it, unless a "
                                                  "folder deeper down or the photo itself has its own.", "small",
                                                  wrap=True), spacing=8))
        self.stack = QStackedWidget()
        for page in (self.grid, folders, self.timeline, self.places):
            self.stack.addWidget(page)
        self.selbar = self._selection_bar()
        lay = column(row(self.views, 12, self.device, None, self.count_label, self.show_all, spacing=8), self.selbar,
                     self.stack, spacing=12, margins=(18, 14, 18, 14))
        lay.setStretch(2, 1)
        self.setLayout(lay)
        self.views.changed.connect(self.show_view)
        self.device.currentTextChanged.connect(lambda _: self._refresh())
        self._connect_places()
        self.show_view(GRID)

    def _connect_places(self) -> None:
        pv = self.places
        pv.list.dropped.connect(lambda photos, text: self.worker.submit(
            lambda s: s.set_value("place", "photos", text, photos=photos)))
        pv.list.add_requested.connect(self.ask_new_place)
        pv.rename_requested.connect(self.ask_rename)
        pv.remove_requested.connect(lambda text: self.worker.submit(lambda s: s.remove_place(text)))
        pv.forget_requested.connect(lambda text: self.worker.submit(lambda s: s.forget_saved_place(text)))
        pv.accept_requested.connect(lambda photos: self.worker.submit(lambda s: s.accept_guesses(photos)))
        pv.ask_place_requested.connect(lambda: self.ask_place())

    # ------------------------------------------------------------------ building
    def _selection_bar(self) -> QStackedWidget:
        self.sel_label = label("", "strong")
        self._sel_text = ""  # the label's words in full; a narrow panel shortens them
        self.set_place = button("Set place…", "pin")
        self.set_date = button("Set date…", "calendar")
        self.caption = button("Caption…", "caption")
        self.more = button("More")
        menu = QMenu(self.more)
        menu.addAction("Set owner…", self.ask_owner)
        menu.addAction("Clear what I set", self.clear_mine)
        self.more.setMenu(menu)
        self.clear_link = link("Clear")
        # Each part's words, the icon it shows without them, and how squeezed the bar must be to drop them.
        self._bar_parts: list[tuple[QPushButton, str, QIcon | None, int]] = [
            (self.set_place, self.set_place.text(), None, 1), (self.set_date, self.set_date.text(), None, 1),
            (self.caption, self.caption.text(), None, 1), (self.more, self.more.text(), QIcon(icon("more", TEXT)), 2),
            (self.clear_link, self.clear_link.text(), QIcon(icon("x", ACCENT)), 2)]
        self.set_place.clicked.connect(lambda: self.ask_place())
        self.set_date.clicked.connect(lambda: self.ask_date())
        self.caption.clicked.connect(self.ask_caption)
        self.clear_link.clicked.connect(self.clear_selection)
        self.actionbar = boxed(row(self.sel_label, 10, self.set_place, self.set_date, self.caption, self.more, None,
                                   self.clear_link, spacing=8, margins=(14, 8, 8, 8)), "selbar")
        self.hint = label("", "muted")
        self.hintbar = boxed(row(self.hint, None, margins=(14, 8, 8, 8)), "selhint")
        bar = QStackedWidget()
        bar.addWidget(self.hintbar)
        bar.addWidget(self.actionbar)
        return bar

    # ------------------------------------------------------------------ state
    def show_snapshot(self, snap: Snapshot | None) -> None:
        self.snap = snap
        names = devices(snap.photos) if snap else []
        current = self.device.currentText()
        self.device.blockSignals(True)
        self.device.clear()
        self.device.addItems([ALL_DEVICES, *names])
        self.device.setCurrentText(current if current in names else ALL_DEVICES)
        self.device.blockSignals(False)
        self._refresh()

    def set_running(self, running: bool) -> None:
        self.running = running
        self._show_selection()

    def show_run(self, states: dict[Path, State], raw_previews: frozenset[Path] = frozenset()) -> None:
        """Marks each photo running, done or failed, and badges those made from a raw file's small preview."""
        self.run_states, self.raw_previews = states, raw_previews
        self._refresh()

    def show_only(self, photos: Sequence[Path] | None) -> None:
        """Shows just these photos in the grid, until Show all; None shows every photo again."""
        self.only = frozenset(photos) if photos is not None else None
        self.show_view(GRID)
        self._refresh()

    def show_view(self, index: int) -> None:
        if self.views.index() != index:
            self.views.set_index(index)
        self.stack.setCurrentIndex(index)
        self._refresh()

    def show_without_place(self) -> None:
        self.show_view(PLACES)
        self.places.choose(NO_PLACE)

    def show_without_date(self) -> None:
        self.show_view(TIMELINE)
        if self.snap and self.snap.timeline and self.snap.timeline[-1].day is None:
            self.timeline.scroll_to_section(len(self.snap.timeline) - 1)

    def _refresh(self) -> None:
        snap, view = self.snap, self.stack.currentIndex()
        photos = snap.photos if snap else ()
        marks = badges(photos, self.raw_previews)
        for canvas in (self.grid, self.timeline, self.places.canvas):
            canvas.set_states(self.run_states)
        self.device.setVisible(view == GRID and self.device.count() > 2)
        self.show_all.setVisible(view == GRID and self.only is not None)
        if view == GRID:
            chosen = self.device.currentText()
            shown = [p.src for p in photos if chosen in (ALL_DEVICES, p.device)
                     and (self.only is None or p.src in self.only)]
            self.grid.set_sections([Section("", "", tuple(shown))])
            self.grid.set_badges(marks)
            self.count_label.setText(count_text(len(shown)) if self.only is None
                                     else f"{len(shown):,} of {count_text(len(photos))}")
        elif view == FOLDERS:
            self.tree.show_rows(snap.folders if snap else ())
            folders = len(snap.sources) if snap else 0
            self.count_label.setText(f"{count_text(folders, 'folder')}, {count_text(len(photos))}")
        elif view == TIMELINE:
            self.timeline.set_sections(timeline_sections(snap) if snap else [])
            self.timeline.set_badges(marks)
            self.count_label.setText(f"{count_text(len(photos))}, oldest first")
        elif view == PLACES and snap is not None:
            self.places.show_groups(snap.places, marks)
            named = {g.text for g in (*snap.places.found, *snap.places.yours) if g.photos}
            self.count_label.setText(f"{count_text(len(photos))} in {count_text(len(named), 'place')}")
        self._show_selection()

    def resizeEvent(self, e: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._fit()

    def _fit(self) -> None:
        """Fits the view switch and the selection bar to the panel: icons alone, named in tooltips, then fewer words."""
        m = self.layout().contentsMargins()
        room = self.width() - m.left() - m.right()
        beside = [w for w in (self.device, self.count_label, self.show_all) if not w.isHidden()]
        self.views.set_compact(self.views.wide_width() + sum(12 + w.sizeHint().width() for w in beside) > room)
        self._fit_hint(room)
        self.sel_label.setText(self._sel_text)
        self.sel_label.setToolTip("")
        for squeeze in range(4):
            self._squeeze_bar(squeeze)
            if self.actionbar.sizeHint().width() <= room:
                return
        over = self.actionbar.sizeHint().width() - room
        fm = self.sel_label.fontMetrics()
        self.sel_label.setText(fm.elidedText(self._sel_text, Qt.TextElideMode.ElideMiddle,
                                             max(fm.averageCharWidth() * 8, self.sel_label.sizeHint().width() - over)))
        self.sel_label.setToolTip(self._sel_text)

    def _fit_hint(self, room: int) -> None:
        m = self.hintbar.layout().contentsMargins()
        room -= m.left() + m.right()
        hints, fm = SELECT_HINTS[self.stack.currentIndex()], self.hint.fontMetrics()
        fits = next((h for h in hints if fm.horizontalAdvance(h) <= room), None)
        self.hint.setText(fits or fm.elidedText(hints[-1], Qt.TextElideMode.ElideRight, room))
        self.hint.setToolTip("" if fits == hints[0] else hints[0])

    def _squeeze_bar(self, squeeze: int) -> None:
        """0 shows every word; 1 drops the actions' words; 2 drops More's and Clear's; 3 leaves Clear to Esc."""
        for b, words, short_icon, drops_at in self._bar_parts:
            short = squeeze >= drops_at
            b.setText("" if short else words)
            b.setToolTip(words if short else "")
            if short_icon is not None:
                b.setIcon(short_icon if short else QIcon())
        self.clear_link.setVisible(squeeze < 3)

    def canvas(self) -> PhotoCanvas | None:
        return {GRID: self.grid, TIMELINE: self.timeline, PLACES: self.places.canvas}.get(self.stack.currentIndex())

    def target(self, only: Sequence[Path] | None = None) -> tuple[Scope, list[Path], Path | None]:
        """What the selection bar acts on: the selected photos, or the folder chosen in the tree.

        `only` names the photos instead, as the preview's Change links do.
        """
        if only is not None:
            return "photos", list(only), None
        if self.stack.currentIndex() == FOLDERS:
            folder = self.tree.chosen()
            inside = [p.src for p in self.snap.photos if folder and p.src.is_relative_to(folder)] if self.snap else []
            return "folder", inside, folder
        canvas = self.canvas()
        return "photos", canvas.selected() if canvas else [], None

    def _show_selection(self) -> None:
        scope, photos, folder = self.target()
        if scope == "folder":
            text = f"Folder “{folder.name}” selected" if folder else ""
        else:
            text = f"{len(photos):,} selected" if photos else ""
        self._sel_text = text
        self.selbar.setCurrentWidget(self.actionbar if text else self.hintbar)
        self.selbar.setVisible(not self.running)
        self._fit()

    def clear_selection(self) -> None:
        if (canvas := self.canvas()) is not None:
            canvas.clear_selection()
        else:
            self.tree.clearSelection()

    # ------------------------------------------------------------------ the selection bar's actions
    def _what(self, only: Sequence[Path] | None = None) -> tuple[str, str]:
        """The dialog title's object and the intro's, for the current target."""
        scope, photos, folder = self.target(only)
        if scope == "folder" and folder is not None:
            return f"folder “{folder.name}”", f"every photo in “{folder.name}”"
        return count_text(len(photos)), ("the selected photo" if len(photos) == 1
                                         else f"the {len(photos):,} selected photos")

    def _infos(self, photos: Sequence[Path]) -> list[PhotoInfo]:
        chosen = set(photos)
        return [p for p in self.snap.photos if p.src in chosen] if self.snap else []

    def _apply(self, name: StampField, value: str | None, only: Sequence[Path] | None = None) -> None:
        scope, photos, folder = self.target(only)
        self.worker.submit(lambda s: s.set_value(name, scope, value, photos=photos, folder=folder))

    def ask_place(self, only: Sequence[Path] | None = None) -> None:
        if self.snap is None:
            return
        scope, photos, folder = self.target(only)
        if scope == "folder":
            row_ = next((r for r in self._rows() if r.path == folder), None)
            can_clear = row_ is not None and row_.set_by == "This folder"
        else:
            can_clear = any(p.place and p.place.source is PlaceSource.PHOTO for p in self._infos(photos))
        what, intro = self._what(only)
        answer = self.place_answer(f"Set place for {what}", f"It goes on the stamp of {intro}.", can_clear)
        if answer is not None:
            action, text = answer
            self._apply("place", text if action == "set" else None, only)

    def place_answer(self, title: str, intro: str, can_clear: bool) -> PlaceChoice | None:
        assert self.snap is not None
        return SetPlaceDialog(self, title, intro, self.snap.places, can_clear,
                              town_suggester(self.towns, self.snap)).choice()

    def ask_date(self, only: Sequence[Path] | None = None) -> None:
        scope, photos, folder = self.target(only)
        infos = self._infos(photos)
        dated = [p.date for p in infos if p.date]
        what, intro = self._what(only)
        answer = self.date_answer(f"Set date for {what}", f"It goes on the stamp of {intro}, and into the "
                                  "saved photos so they sort by it.", dated[0] if len(dated) == 1 else None,
                                  bool(dated))
        if isinstance(answer, timedelta):
            self.worker.submit(lambda s: s.shift_dates(photos, answer))
        elif answer is not None:
            self._apply("date", answer, only)

    def date_answer(self, title: str, intro: str, current: CaptureDate | None,
                    can_shift: bool) -> str | timedelta | None:
        return SetDateDialog(self, title, intro, current, can_shift).choice()

    def ask_caption(self) -> None:
        what, intro = self._what()
        note = "" if self._has_caption_line() else "Your stamp gets a caption line, under the owner."
        answer = self.text_answer(f"Caption for {what}", f"A short line on the stamp of {intro}. Leave it empty "
                                  "to take the caption away.", "", "Set caption", note)
        if answer is not None:
            self._apply("caption", answer or None)

    def ask_owner(self) -> None:
        what, intro = self._what()
        answer = self.text_answer(f"Owner for {what}", f"Replaces the owner on the stamp of {intro}. Leave it "
                                  "empty to use the owner set for all photos.", "", "Set owner")
        if answer is not None:
            self._apply("owner", answer or None)

    def text_answer(self, title: str, intro: str, current: str, ok_text: str, note: str = "",
                    suggest: Suggest | None = None) -> str | None:
        return TextDialog(self, title, intro, current, ok_text, note, suggest).choice()

    def _towns(self) -> Suggest | None:
        return town_suggester(self.towns, self.snap) if self.snap else None

    def ask_new_place(self) -> None:
        text = self.text_answer("Add a place", "Save a place to use later: drag photos onto it, or pick it in "
                                "Set place.", "", "Add place", suggest=self._towns())
        if text:
            self.worker.submit(lambda s: s.add_saved_place(text))
            self.places.choose_later(("yours", text))

    def ask_rename(self, group: PlaceGroup) -> None:
        if group.kind == "found":
            intro = (f"The new name goes on the stamp of its {count_text(len(group.photos))}, and the place moves "
                     "to Added by you.")
        elif group.photos:
            intro = f"The new name goes on every photo and folder you gave “{group.text}”."
        else:
            intro = "The new name is saved for later."
        text = self.text_answer(f"Rename “{group.text}”", intro, group.text, "Rename", suggest=self._towns())
        if text and text != group.text:
            self.worker.submit(lambda s: s.rename_place(group, text))
            self.places.choose_later(("yours", text))

    def clear_mine(self) -> None:
        scope, photos, folder = self.target()
        self.worker.submit(lambda s: s.clear_values(scope, photos=photos, folder=folder))

    def _has_caption_line(self) -> bool:
        template = self.snap.settings.template if self.snap else ()
        return any("{caption}" in line for line in template)

    def _rows(self) -> list[FolderRow]:
        out, todo = [], list(self.snap.folders if self.snap else ())
        while todo:
            r = todo.pop()
            out.append(r)
            todo.extend(r.children)
        return out
