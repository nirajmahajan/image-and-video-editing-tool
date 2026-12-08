"""Small builders for the widgets and layouts every panel uses."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QFrame, QHBoxLayout, QLabel, QLayout, QPushButton, QScrollArea, QSizePolicy,
    QToolButton, QVBoxLayout, QWidget,
)

from app.ui.theme import MUTED, TEXT, icon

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


def boxed(layout: QLayout, name: str = "panel") -> QFrame:
    f = QFrame()
    f.setObjectName(name)
    f.setLayout(layout)
    return f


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


def scroll(w: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(w)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
    return area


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
        self.set_index(checked)
        self.group.idClicked.connect(self._picked)

    def index(self) -> int:
        return self.group.checkedId()

    def set_index(self, i: int) -> None:
        self.group.button(i).setChecked(True)
        self._recolour()

    def _picked(self, i: int) -> None:
        self._recolour()
        self.changed.emit(i)

    def _recolour(self) -> None:
        for i, name in enumerate(self._icons):
            if name:
                b = self.group.button(i)
                b.setIcon(QIcon(icon(name, TEXT if b.isChecked() else MUTED)))
