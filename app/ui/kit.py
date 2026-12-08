"""Small builders for the widgets and layouts every panel uses."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QFrame, QHBoxLayout, QLabel, QLayout, QLayoutItem, QPushButton, QScrollArea, QSizePolicy,
    QToolButton, QVBoxLayout, QWidget,
)

from app.ui.theme import ACCENT, MUTED, TEXT, icon

Item = QWidget | QLayout | int | None


def label(text: str, name: str | None = None, wrap: bool = False) -> QLabel:
    lab = QLabel(text)
    if name:
        lab.setObjectName(name)
    lab.setWordWrap(wrap)
    return lab


def icon_label(name: str, colour: str = MUTED, size: int = 18) -> QLabel:
    lab = QLabel()
    lab.setPixmap(icon(name, colour, size))
    lab.setFixedSize(size, size)
    return lab


def button(text: str, icon_name: str | None = None, name: str | None = None, colour: str = TEXT) -> QPushButton:
    b = QPushButton(text)
    if name:
        b.setObjectName(name)
    if icon_name:
        b.setIcon(QIcon(icon(icon_name, colour)))
        b.setIconSize(QSize(18, 18))
    return b


def link(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("flat")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def _fill(lay: QHBoxLayout | QVBoxLayout, items: tuple[Item, ...]) -> None:
    for it in items:
        if it is None:
            lay.addStretch(1)
        elif isinstance(it, int):
            lay.addSpacing(it)
        elif isinstance(it, QWidget):
            lay.addWidget(it)
        else:
            lay.addLayout(it)


def row(*items: Item, spacing: int = 8, margins: tuple[int, int, int, int] = (0, 0, 0, 0)) -> QHBoxLayout:
    """None stretches, an int is a fixed gap."""
    lay = QHBoxLayout()
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    _fill(lay, items)
    return lay


def column(*items: Item, spacing: int = 8, margins: tuple[int, int, int, int] = (0, 0, 0, 0)) -> QVBoxLayout:
    """None stretches, an int is a fixed gap."""
    lay = QVBoxLayout()
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    _fill(lay, items)
    return lay


def clear(lay: QLayout) -> None:
    """Empties the layout. Each widget leaves its parent before its deferred delete, so the parent may go first."""
    while (item := lay.takeAt(0)) is not None:
        if (w := item.widget()) is not None:
            w.setParent(None)
            w.deleteLater()


class FlowLayout(QLayout):
    """Lays its widgets left to right and starts a new row when the width runs out."""

    def __init__(self, spacing: int = 6) -> None:
        super().__init__()
        self._items: list[QLayoutItem] = []
        self._gap = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item: QLayoutItem) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, i: int) -> QLayoutItem | None:  # noqa: N802
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i: int) -> QLayoutItem | None:  # noqa: N802
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._place(QRect(0, 0, width, 0), move=False)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._place(rect, move=True)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size

    def _place(self, rect: QRect, move: bool) -> int:
        """Puts the items in rows within `rect`, each centred in its row's height; the height they take."""
        rows: list[list[tuple[QLayoutItem, QSize]]] = [[]]
        x = rect.x()
        for item in self._items:
            hint = item.sizeHint()
            if rows[-1] and x + hint.width() > rect.right() + 1:
                rows.append([])
                x = rect.x()
            rows[-1].append((item, hint))
            x += hint.width() + self._gap
        y = rect.y()
        for line in rows:
            tallest = max((hint.height() for _, hint in line), default=0)
            x = rect.x()
            for item, hint in line:
                if move:
                    item.setGeometry(QRect(QPoint(x, y + (tallest - hint.height()) // 2), hint))
                x += hint.width() + self._gap
            y += tallest + self._gap
        return max(0, y - self._gap - rect.y())


def boxed(layout: QLayout, name: str = "panel") -> QFrame:
    f = QFrame()
    f.setObjectName(name)
    f.setLayout(layout)
    return f


def remove_button(tip: str, on_remove: Callable[[], None]) -> QToolButton:
    remove = QToolButton()
    remove.setObjectName("icon")
    remove.setIcon(QIcon(icon("x", ACCENT, 12)))
    remove.setToolTip(tip)
    remove.clicked.connect(lambda _checked=False: on_remove())
    return remove


def removable_chip(text: str, tip: str, on_remove: Callable[[], None]) -> QFrame:
    return boxed(row(label(text, "chiptext"), remove_button(tip, on_remove), spacing=2, margins=(8, 1, 2, 1)),
                 "chipbox")


def combo(*items: str) -> QComboBox:
    c = QComboBox()
    c.addItems(items)
    return c


def restyle(w: QWidget, name: str) -> None:
    """Gives the widget another style-sheet name and repaints it with that style."""
    if w.objectName() != name:
        w.setObjectName(name)
        w.style().unpolish(w)
        w.style().polish(w)


def section(title: str) -> QLabel:
    return label(title.upper(), "section")


def scroll(w: QWidget, area: QScrollArea | None = None) -> QScrollArea:
    area = area or QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(w)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
    return area


class FitScroll(QScrollArea):
    """As tall as its contents until the room runs out, then it scrolls.

    QScrollArea keeps the first size its contents asked for, so a list that grows would scroll inside its old height.
    """

    SMALLEST = 60

    def __init__(self, w: QWidget) -> None:
        super().__init__()
        scroll(w, self)

    def sizeHint(self) -> QSize:  # noqa: N802
        frame = 2 * self.frameWidth()
        return self.widget().sizeHint() + QSize(frame, frame)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(super().minimumSizeHint().width(), min(self.sizeHint().height(), self.SMALLEST))

    def eventFilter(self, obj: QObject, e: QEvent) -> bool:  # noqa: N802
        if obj is self.widget() and e.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()
        return super().eventFilter(obj, e)


class Segmented(QFrame):
    """A row of exclusive choices; `changed` gives the index picked."""

    changed = Signal(int)

    def __init__(self, options: list[tuple[str, str | None]], checked: int = 0) -> None:
        super().__init__()
        self.setObjectName("segbox")
        self._icons = [icon_name for _, icon_name in options]
        self.group = QButtonGroup(self)
        lay = row(spacing=2, margins=(3, 3, 3, 3))
        for i, (text, icon_name) in enumerate(options):
            b = QToolButton()
            b.setObjectName("seg")
            b.setText(text)
            b.setCheckable(True)
            if icon_name:
                b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            self.group.addButton(b, i)
            lay.addWidget(b)
        self.setLayout(lay)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._compact = False
        self._wide = 0  # the width with words, measured while they show
        self._setting = False
        self.set_index(checked)
        # Toggled, not clicked: a screen reader's press checks the button without a click.
        self.group.idToggled.connect(lambda i, on: on and not self._setting and self._picked(i))

    def wide_width(self) -> int:
        """The width with every option's words showing."""
        return self._wide if self._compact else self.sizeHint().width()

    def set_compact(self, on: bool) -> None:
        """Shows the icons alone, each option named in its tooltip, where the words do not fit."""
        if on == self._compact:
            return
        if on:
            self._wide = self.sizeHint().width()
        self._compact = on
        style = Qt.ToolButtonStyle.ToolButtonIconOnly if on else Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        for b in self.group.buttons():
            if self._icons[self.group.id(b)]:
                b.setToolButtonStyle(style)
                b.setToolTip(b.text() if on else "")

    def index(self) -> int:
        return self.group.checkedId()

    def set_index(self, i: int) -> None:
        self._setting = True
        self.group.button(i).setChecked(True)
        self._setting = False
        self._recolour()

    def _picked(self, i: int) -> None:
        self._recolour()
        self.changed.emit(i)

    def _recolour(self) -> None:
        for i, name in enumerate(self._icons):
            if name:
                b = self.group.button(i)
                b.setIcon(QIcon(icon(name, TEXT if b.isChecked() else MUTED)))
