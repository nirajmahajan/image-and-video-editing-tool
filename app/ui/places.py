"""The Places view: the places found in the photos, the user's own places, and the photos with none."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Literal

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QLabel, QListWidget, QListWidgetItem, QMenu, QWidget,
)

from app.ui.canvas import MIME, PhotoCanvas, Section, paths_from_mime
from app.ui.kit import boxed, button, column, icon_label, label, link, restyle, row, section
from app.ui.sources import count_text
from app.ui.theme import ACCENT, MUTED, WARN, icon
from app.workspace.groups import PlaceGroup, PlaceGroups

Kind = Literal["found", "yours", "none"]
Key = tuple[Kind, str]
NO_PLACE: Key = ("none", "")
LIST_WIDTH = 250
ROLE = Qt.ItemDataRole.UserRole
TIP = "Tip: you can also drag photos onto a place on the left."
REMOVE_NOTE = "Remove takes it off them, and each goes back to its folder's place, its GPS place, or none."


def describe(group: PlaceGroup | None, without: int) -> str:
    """The sentence under the place's name in the detail pane."""
    if group is None:
        if not without:
            return "Every photo has a place."
        return (f"{'This photo has' if without == 1 else f'These {without:,} photos have'} no GPS, and no place was "
                f"set for {'it' if without == 1 else 'them'}. The stamp has no place line.")
    n = len(group.photos)
    if group.kind == "found":
        if group.guessed and len(group.guessed) < n:
            sure = n - len(group.guessed)
            how = group.note[:1].lower() + group.note[1:]
            return f"{count_text(n)}: {sure:,} {how}, {len(group.guessed):,} guessed."
        return f"{count_text(n)} · {group.note}."
    if not n:
        return "On no photo yet. Drag photos onto it in the list, or pick it in Set place."
    return f"{count_text(n)} · {group.note}. {REMOVE_NOTE}"


class PlaceList(QListWidget):
    """The places down the left, in three sections; photos dropped on a place get it."""

    chosen = Signal(object)  # Key
    dropped = Signal(list, str)  # photos, place
    add_requested = Signal()
    menu_requested = Signal(object, QPoint)  # PlaceGroup, where (global)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("places")
        self.setFixedWidth(LIST_WIDTH)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.viewport().setAcceptDrops(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.currentItemChanged.connect(self._current_changed)
        self._groups: dict[Key, PlaceGroup] = {}
        self._frames: dict[Key, tuple[QFrame, QLabel, str]] = {}
        self._target: QListWidgetItem | None = None
        self._last: Key | None = None

    def show_groups(self, places: PlaceGroups, keep: Key | None) -> None:
        self.blockSignals(True)
        self.clear()
        self._groups, self._frames = {}, {}
        self._target = None
        self._header("Found in the photos", first=True)
        for g in places.found:
            self._place(g)
        self._header("Added by you", add=True)
        for g in places.yours:
            self._place(g)
        if not places.yours:
            hint = QListWidgetItem()
            hint.setFlags(Qt.ItemFlag.NoItemFlags)
            hint.setSizeHint(QSize(0, 40))
            self.addItem(hint)
            self.setItemWidget(hint, _hint("Places you set or add show here."))
        self._header("Not set")
        self._item(NO_PLACE, "No place", "Stamp has no place line", len(places.none), "pin", WARN, "strongwarn")
        self.blockSignals(False)
        keys = self.keys()
        chosen = _match(keep, keys) or next((k for k in keys if self.group(k) and self.group(k).photos), NO_PLACE)
        self.choose(chosen)

    def keys(self) -> list[Key]:
        return [k for i in range(self.count()) if (k := self.item(i).data(ROLE))]

    def group(self, key: Key) -> PlaceGroup | None:
        return self._groups.get(key)

    def current_key(self) -> Key | None:
        item = self.currentItem()
        return item.data(ROLE) if item is not None else None

    def choose(self, key: Key) -> None:
        for i in range(self.count()):
            if self.item(i).data(ROLE) == key:
                self.setCurrentItem(self.item(i))
                return

    # ------------------------------------------------------------------ building
    def _header(self, title: str, first: bool = False, add: bool = False) -> None:
        item = QListWidgetItem()
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setSizeHint(QSize(0, 30 if first else 44))
        self.addItem(item)
        line = row(section(title), None, spacing=6, margins=(0, 0 if first else 14, 6, 2))
        if add:
            plus = link("Add")
            plus.setIcon(icon("plus", ACCENT, 14))
            plus.clicked.connect(self.add_requested)
            line.addWidget(plus)
        holder = QWidget()
        holder.setLayout(line)
        self.setItemWidget(item, holder)

    def _place(self, g: PlaceGroup) -> None:
        note = g.note
        if len(g.guessed) == len(g.photos) > 0:
            note = f'<span style="color:{WARN}">{note}</span>'
        elif g.guessed:
            note += f'  ·  <span style="color:{WARN}">{len(g.guessed):,} guessed</span>'
        used = bool(g.photos)
        self._item((g.kind, g.text), g.text, note, len(g.photos), "pin", ACCENT if used else MUTED, "")
        self._groups[(g.kind, g.text)] = g

    def _item(self, key: Key, name: str, note: str, count: int, glyph: str, colour: str, style: str) -> None:
        item = QListWidgetItem()
        item.setData(ROLE, key)
        item.setSizeHint(QSize(0, 52))
        self.addItem(item)
        title = label(name, style)
        sub = label(note, "small")
        sub.setTextFormat(Qt.TextFormat.RichText if "<span" in note else Qt.TextFormat.PlainText)
        num = label(f"{count:,}" if count else "", "warn" if key == NO_PLACE else "muted")
        frame = QFrame()
        frame.setObjectName("placeitem")
        frame.setLayout(row(icon_label(glyph, colour, 17), 4, column(title, sub, spacing=1), None, num, spacing=8,
                            margins=(10, 6, 12, 6)))
        frame.setToolTip(name)
        self.setItemWidget(item, frame)
        self._frames[key] = (frame, title, style)

    def _show_states(self) -> None:
        current = self.current_key()
        target = self._target.data(ROLE) if self._target is not None else None
        for key, (frame, title, style) in self._frames.items():
            restyle(frame, "placedrop" if key == target else "placeon" if key == current else "placeitem")
            restyle(title, style or ("strong" if key == current else ""))

    def _current_changed(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        self._show_states()
        key = current.data(ROLE) if current is not None else None
        if key and key != self._last:
            self._last = key
            self.chosen.emit(key)

    def _menu(self, pos: QPoint) -> None:
        item = self.itemAt(pos)
        group = self.group(item.data(ROLE)) if item is not None and item.data(ROLE) else None
        if group is not None and group.kind == "yours":
            self.menu_requested.emit(group, self.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------------ dropping photos on a place
    def _drop_target(self, pos: QPoint) -> QListWidgetItem | None:
        item = self.itemAt(pos)
        key = item.data(ROLE) if item is not None else None
        return item if key and key != NO_PLACE else None

    def _set_target(self, item: QListWidgetItem | None) -> None:
        if item is not self._target:
            self._target = item
            self._show_states()

    def dragEnterEvent(self, e: QDragEnterEvent) -> None:  # noqa: N802
        if e.mimeData().hasFormat(MIME):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e: QDragMoveEvent) -> None:  # noqa: N802
        target = self._drop_target(e.position().toPoint()) if e.mimeData().hasFormat(MIME) else None
        self._set_target(target)
        if target is None:
            e.ignore()
        else:
            e.acceptProposedAction()

    def dragLeaveEvent(self, e: QDragLeaveEvent) -> None:  # noqa: N802
        self._set_target(None)
        super().dragLeaveEvent(e)

    def dropEvent(self, e: QDropEvent) -> None:  # noqa: N802
        target = self._drop_target(e.position().toPoint())
        self._set_target(None)
        paths = paths_from_mime(e.mimeData())
        if target is None or not paths:
            e.ignore()
            return
        e.acceptProposedAction()
        self.dropped.emit(paths, self._groups[target.data(ROLE)].text)


class PlacesView(QWidget):
    """The place list beside the chosen place: its name, what to do with it, and its photos."""

    rename_requested = Signal(object)  # PlaceGroup
    remove_requested = Signal(str)
    forget_requested = Signal(str)
    accept_requested = Signal(tuple)  # the guessed photos
    ask_place_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.list = PlaceList()
        self.canvas = PhotoCanvas()
        self.places: PlaceGroups | None = None
        self._want: Key | None = None
        self.pin = icon_label("pin", ACCENT, 20)
        self.title = label("", "h1")
        self.rename = button("Rename…", "edit")
        self.remove = button("Remove", "undo")
        self.forget = button("Forget", "x")
        self.about = label("", "muted", wrap=True)
        self.banner = self._banner()
        self.tip = QWidget()
        self.tip.setLayout(row(icon_label("pin", MUTED, 14), label(TIP, "small", wrap=True), spacing=6))
        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFixedWidth(1)
        detail = column(row(self.pin, self.title, None, self.rename, self.remove, self.forget, spacing=8),
                        self.about, self.banner, self.canvas, self.tip, spacing=10)
        detail.setStretch(3, 1)
        lay = row(self.list, divider, detail, spacing=16)
        lay.setStretch(2, 1)
        self.setLayout(lay)
        self.list.chosen.connect(lambda _key: self._show_detail(fresh=True))
        self.list.menu_requested.connect(self._menu)
        self.rename.clicked.connect(lambda: self._with_group(self.rename_requested.emit))
        self.remove.clicked.connect(lambda: self._with_group(lambda g: self.remove_requested.emit(g.text)))
        self.forget.clicked.connect(lambda: self._with_group(lambda g: self.forget_requested.emit(g.text)))

    def _banner(self) -> QFrame:
        self.banner_text = label("", "muted", wrap=True)
        self.looks_right = button("Looks right", "check")
        self.banner_set = button("Set place…", "pin")
        self.looks_right.clicked.connect(lambda: self._with_group(lambda g: self.accept_requested.emit(g.guessed)))
        self.banner_set.clicked.connect(self._set_guessed)
        return boxed(column(row(icon_label("alert", WARN, 18), label("Please check these", "strongwarn"), None,
                                spacing=8),
                            self.banner_text, row(self.looks_right, self.banner_set, None, spacing=8), spacing=8,
                            margins=(14, 12, 14, 12)), "warnbox")

    def show_groups(self, places: PlaceGroups, badges: dict[Path, tuple[str, ...]]) -> None:
        self.places = places
        self.canvas.set_badges({p: kept for p, marks in badges.items()
                                if (kept := tuple(m for m in marks if m != "no place"))})
        self.list.show_groups(places, self._want or self.list.current_key())
        self._want = None
        self._show_detail(fresh=False)

    def choose(self, key: Key) -> None:
        self.list.choose(key)

    def choose_later(self, key: Key) -> None:
        """Chooses a place the next snapshot brings, such as one just added or renamed."""
        self._want = key

    def group(self) -> PlaceGroup | None:
        key = self.list.current_key()
        return self.list.group(key) if key else None

    def _with_group(self, act: Callable[[PlaceGroup], object]) -> None:
        if (g := self.group()) is not None:
            act(g)

    def _set_guessed(self) -> None:
        if (g := self.group()) is not None:
            self.canvas.select(g.guessed)
            self.ask_place_requested.emit()

    def _menu(self, group: PlaceGroup, where: QPoint) -> None:
        menu = QMenu(self)
        menu.addAction("Rename…", lambda: self.rename_requested.emit(group))
        if group.photos:
            menu.addAction("Remove from its photos", lambda: self.remove_requested.emit(group.text))
        else:
            menu.addAction("Forget this place", lambda: self.forget_requested.emit(group.text))
        menu.popup(where)

    def _show_detail(self, fresh: bool) -> None:
        if fresh:
            self.canvas.clear_selection()
            self.canvas.verticalScrollBar().setValue(0)
        g, places = self.group(), self.places
        missing = places.none if places else ()
        self.pin.setPixmap(icon("pin", WARN if g is None else ACCENT if g.photos else MUTED, 20))
        self.title.setText(g.text if g else "No place")
        restyle(self.title, "h1" if g else "h1warn")
        self.about.setText(describe(g, len(missing)))
        self.rename.setVisible(g is not None)
        self.remove.setVisible(g is not None and g.kind == "yours" and bool(g.photos))
        self.forget.setVisible(g is not None and g.kind == "yours" and not g.photos)
        self.banner.setVisible(g is not None and bool(g.guessed))
        if g is not None and g.guessed:
            n = len(g.guessed)
            self.banner_text.setText(f"{'This photo has' if n == 1 else f'These {n:,} photos have'} no GPS. "
                                     f"{'It was' if n == 1 else 'Each was'} taken within 2 hours of a photo here, "
                                     f"so {'it borrows' if n == 1 else 'they borrow'} this place.")
            sure = tuple(p for p in g.photos if p not in set(g.guessed))
            sections = [Section("", f"Guessed  ·  {count_text(len(g.guessed))}", g.guessed)]
            if sure:
                sections.append(Section("", f"{g.note}  ·  {count_text(len(sure))}", sure))
        else:
            sections = [Section("", "", g.photos if g else tuple(missing))]
        self.canvas.set_sections(sections)
        self.tip.setVisible(any(s.photos for s in sections))


def _hint(text: str) -> QWidget:
    w = QWidget()
    w.setLayout(row(label(text, "small"), None, margins=(10, 0, 6, 0)))
    return w


def _match(key: Key | None, keys: list[Key]) -> Key | None:
    """The same place after a refresh; a renamed place may come back with other capitals or spaces."""
    if key is None:
        return None
    if key in keys:
        return key
    folded = " ".join(key[1].split()).casefold()
    return next((k for k in keys if k[0] == key[0] and " ".join(k[1].split()).casefold() == folded), None)

