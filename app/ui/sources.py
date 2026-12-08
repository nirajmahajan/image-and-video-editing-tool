"""The left panel: what will be processed and where it is saved."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QAbstractScrollArea, QFileDialog, QFrame, QLabel, QToolButton, QVBoxLayout, QWidget

from app.ui.kit import boxed, button, clear, column, icon_label, label, row, scroll, section
from app.ui.theme import ACCENT, FAINT, OK, icon
from app.workspace.groups import SourceGroup

PANEL_WIDTH = 246


def count_text(n: int, what: str = "photo") -> str:
    return f"{n:,} {what}" if n == 1 else f"{n:,} {what}s"


NBSP = "\u00a0"  # keeps a number and its unit on one line when a label wraps


def size_text(n: int) -> str:
    if n >= 1 << 30:
        return f"{n / (1 << 30):.1f}{NBSP}GB"
    return f"{max(1, round(n / (1 << 20)))}{NBSP}MB"


def duration_text(seconds: float) -> str:
    """Rounded the way a person says it: "45 s", "11 min", "1 h 5 min"."""
    if seconds < 60:
        return f"{max(1, round(seconds))}{NBSP}s"
    minutes = round(seconds / 60)
    return f"{minutes}{NBSP}min" if minutes < 60 else f"{minutes // 60}{NBSP}h {minutes % 60}{NBSP}min"


class SourcesPanel(QFrame):
    add_requested = Signal(list)  # list[Path]
    remove_requested = Signal(list)  # list[Path]
    out_root_changed = Signal(object)  # Path

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("panel")
        self.setFixedWidth(PANEL_WIDTH)
        self._items = QVBoxLayout()
        self._items.setContentsMargins(0, 0, 0, 0)
        self._items.setSpacing(8)
        holder = QWidget()
        holder.setLayout(self._items)
        self._list = scroll(holder)
        self._list.setSizeAdjustPolicy(QAbstractScrollArea.SizeAdjustPolicy.AdjustToContents)
        self.empty = label("Nothing added yet.", "muted")
        self.add_folder = button("Add a folder…", "plus")
        self.add_photos = button("Add photos…", "plus")
        self.out_label = label("Chosen after adding photos", "muted", wrap=True)
        self.out_parent = label("", "small")
        self.change_out = button("Change…")
        hint = row(icon_label("shield", OK), label("Your original photos are never changed.", wrap=True),
                   spacing=10, margins=(12, 10, 12, 10))
        lay = column(section("Photos to process"), self.empty, self._list, self.add_folder, self.add_photos, 14,
                     section("Save to"), column(self.out_label, self.out_parent, spacing=2), spacing=10,
                     margins=(16, 16, 16, 16))
        lay.addWidget(self.change_out, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addStretch(1)
        lay.addWidget(boxed(hint, "hint"))
        self.setLayout(lay)
        self.add_folder.clicked.connect(self._choose_folder)
        self.add_photos.clicked.connect(self._choose_photos)
        self.change_out.clicked.connect(self._choose_out)
        self.show_sources((), None)

    def set_running(self, running: bool) -> None:
        """The list stays readable; adding, removing and choosing where to save wait until the photos are done."""
        for b in (self.add_folder, self.add_photos, self.change_out, *self.findChildren(QToolButton)):
            b.setEnabled(not running)

    def show_sources(self, sources: Sequence[SourceGroup], out_root: Path | None, reading: bool = False) -> None:
        """While `reading`, the photo counts are not known yet."""
        clear(self._items)
        for g in sources:
            count = "Reading…" if reading else count_text(g.photos) + (" picked" if g.picked else "")
            self._items.addWidget(self._item(g.folder.name or str(g.folder), count, g))
        self.empty.setVisible(not sources)
        self._list.setVisible(bool(sources))
        self.show_out_root(out_root)

    def show_out_root(self, out_root: Path | None) -> None:
        """The folder's name in full, the folder holding it shortened in the middle to fit."""
        if out_root is None:
            self.out_label.setText("Chosen after adding photos")
            self.out_label.setObjectName("muted")
            self.out_parent.hide()
        else:
            self.out_label.setText(out_root.name or str(out_root))
            self.out_label.setObjectName("")
            where = f"in {out_root.parent}"
            width = PANEL_WIDTH - 32
            self.out_parent.setText(self.out_parent.fontMetrics().elidedText(where, Qt.TextElideMode.ElideMiddle,
                                                                             width))
            self.out_parent.setToolTip(str(out_root))
            self.out_label.setToolTip(str(out_root))
            self.out_parent.setVisible(out_root.parent != out_root)
        self.out_label.style().polish(self.out_label)

    def _item(self, name: str, count: str, group: SourceGroup) -> QFrame:
        remove = QToolButton()
        remove.setObjectName("icon")
        remove.setIcon(QIcon(icon("x", FAINT, 16)))
        remove.setIconSize(QSize(16, 16))
        remove.setToolTip("Remove from the list")
        remove.clicked.connect(lambda: self.remove_requested.emit(list(group.paths)))
        title = QLabel(name)
        title.setToolTip(str(group.folder))
        return boxed(row(icon_label("folder", ACCENT), column(title, label(count, "small"), spacing=0), None, remove,
                         spacing=10, margins=(10, 8, 6, 8)), "source")

    def _choose_folder(self) -> None:
        if folder := QFileDialog.getExistingDirectory(self, "Choose a folder of photos"):
            self.add_requested.emit([Path(folder)])

    def _choose_photos(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Choose photos")
        if files:
            self.add_requested.emit([Path(f) for f in files])

    def _choose_out(self) -> None:
        if folder := QFileDialog.getExistingDirectory(self, "Choose where to save the processed photos"):
            self.out_root_changed.emit(Path(folder))
