"""Small dialogs shown over the window: Set place, Set date, one line of text (caption, owner), the stamp's lines."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Literal

from PySide6.QtCore import QDateTime, QEvent, QObject, QRectF, QSize, QStringListModel, Qt
from PySide6.QtGui import QColor, QIcon, QKeyEvent, QPainter, QPixmap, QTextCharFormat
from PySide6.QtWidgets import (
    QCalendarWidget, QComboBox, QCompleter, QDateTimeEdit, QDialog, QFrame, QGraphicsDropShadowEffect, QGridLayout,
    QLabel, QLayout, QLineEdit, QListWidget, QListWidgetItem, QMenu, QPushButton, QSpinBox, QStackedWidget, QToolButton,
    QVBoxLayout, QWidget,
)

from app.core.dates import MONTHS, CaptureDate
from app.ui.kit import (
    Segmented, boxed, button, clear, column, icon_label, label, link, remove_button, removable_chip, row, section,
)
from app.ui.sources import count_text, duration_text, size_text
from app.ui.theme import ACCENT, MUTED, OK, OK_SOFT, TEXT, WARN, WARN_SOFT, icon
from app.workspace.groups import PlaceGroup, PlaceGroups, home_country
from app.workspace.lines import FIELD_NAMES, SEPARATORS, Line, Part, template_lines, template_of
from app.workspace.prefs import same_place
from app.workspace.run import RunSummary

if TYPE_CHECKING:
    from app.core.place_index import PlaceIndex
    from app.workspace.session import Snapshot

PlaceChoice = tuple[Literal["set", "clear"], str]
Suggest = Callable[[str], list[str]]  # towns whose names start with the text typed so far


def town_suggester(towns: PlaceIndex | None, snap: Snapshot) -> Suggest | None:
    """Towns from the place database, the photos' home country first; None while there is no database."""
    if towns is None:
        return None
    home = home_country(snap.photos, snap.settings.home_country)
    return lambda text: towns.search(text, home)
DATE_SHOWN = "d MMM yyyy, H:mm"


def _plain_calendar(cal: QCalendarWidget) -> None:
    cal.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
    plain = QTextCharFormat()
    plain.setForeground(QColor(TEXT))
    for day in (Qt.DayOfWeek.Saturday, Qt.DayOfWeek.Sunday):
        cal.setWeekdayTextFormat(day, plain)
    for name, glyph in (("qt_calendar_prevmonth", "chev-left"), ("qt_calendar_nextmonth", "chev")):
        if (arrow := cal.findChild(QToolButton, name)) is not None:
            arrow.setIcon(QIcon(icon(glyph, TEXT)))


class Sheet(QDialog):
    """A dialog drawn as a panel over the dimmed window, with its title inside and buttons at the bottom right."""

    def __init__(self, parent: QWidget | None, title: str, width: int, note: str = "",
                 mark: QWidget | None = None) -> None:
        """`note` goes under the title, `mark` to its left."""
        super().__init__(parent)
        self.setModal(True)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.panel = QFrame()
        self.panel.setObjectName("panel")
        self.panel.setFixedWidth(width)
        shadow = QGraphicsDropShadowEffect(self.panel)
        shadow.setBlurRadius(36)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 70))
        self.panel.setGraphicsEffect(shadow)
        self.body = QVBoxLayout()
        self.body.setSpacing(6)
        self.buttons = row(None, spacing=10)
        heading = column(label(title, "h1"), *([label(note, "muted", wrap=True)] if note else []), spacing=4)
        head = row(*([mark] if mark else []), heading, spacing=16)
        self.panel.setLayout(column(head, self.body, 10, self.buttons, spacing=14, margins=(24, 22, 24, 20)))
        outer = QVBoxLayout()
        outer.setContentsMargins(28, 20, 28, 36)
        outer.addWidget(self.panel)
        self.setLayout(outer)
        self._dim: QWidget | None = None

    def add_buttons(self, ok_text: str) -> QPushButton:
        cancel = button("Cancel")
        ok = button(ok_text, None, "primary")
        ok.setDefault(True)
        cancel.clicked.connect(self.reject)
        ok.clicked.connect(self.accept)
        self.buttons.addWidget(cancel)
        self.buttons.addWidget(ok)
        return ok

    def showEvent(self, e: QEvent) -> None:  # noqa: N802
        m = self.panel.layout().contentsMargins()
        if (needed := self.buttons.sizeHint().width() + m.left() + m.right()) > self.panel.minimumWidth():
            self.panel.setFixedWidth(needed)  # wider rather than cutting a button's text
        window = self.parentWidget().window() if self.parentWidget() else None
        if window is not None:
            self._dim = QWidget(window)
            self._dim.setStyleSheet("background: rgba(20, 24, 30, 110);")
            self._dim.setGeometry(window.rect())
            self._dim.show()
            self.adjustSize()
            centre = window.mapToGlobal(window.rect().center())
            self.move(centre.x() - self.width() // 2, centre.y() - self.height() // 2 - 30)
        super().showEvent(e)

    def exec(self) -> int:
        result = super().exec()
        self.deleteLater()  # once its caller has read the answer; its parent would keep it until the app quits
        return result

    def done(self, result: int) -> None:
        if self._dim is not None:
            self._dim.deleteLater()
            self._dim = None
        super().done(result)


class SetPlaceDialog(Sheet):
    """Type a new place or pick one: the user's own places, the ones found in the photos, then towns named so.

    A picked place goes into the box, to be set as it is or edited first."""

    def __init__(self, parent: QWidget | None, title: str, intro: str, groups: PlaceGroups, can_clear: bool,
                 suggest: Suggest | None = None) -> None:
        super().__init__(parent, title, 460)
        self.entry = QLineEdit()
        self.entry.setPlaceholderText("Type a new place, or pick one below")
        self.entry.installEventFilter(self)
        self.choices = QListWidget()
        self.choices.setObjectName("choices")
        self.choices.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._sections: list[tuple[QListWidgetItem, list[QListWidgetItem]]] = []
        for title_text, places in (("Added by you", groups.yours), ("Found in the photos", groups.found)):
            if places:
                self._add_section(title_text, places)
        self._suggest = suggest
        self._towns_head = self._head("Towns and cities") if suggest else None
        self._towns: list[QListWidgetItem] = []
        self.clear_link = link("Use the place from GPS instead")
        self.clear_link.setVisible(can_clear)
        self.clear_link.clicked.connect(self._clear)
        self.body.addWidget(label(intro, "muted", wrap=True))
        self.body.addWidget(self.entry)
        self.body.addSpacing(4)
        self.body.addWidget(self.choices)
        self.body.addWidget(self.clear_link, 0, Qt.AlignmentFlag.AlignLeft)
        self.ok = self.add_buttons("Set place")
        self.layout().setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)  # follows the list; the top stays put
        self._cleared = False
        self._typed = ""
        self.entry.textEdited.connect(self._filter)
        self.entry.textChanged.connect(lambda _text: self._update())
        self.choices.itemClicked.connect(self._pick)
        self.choices.itemDoubleClicked.connect(lambda _item: self.accept())
        self._filter("")
        self._update()

    def _head(self, title: str) -> QListWidgetItem:
        head = QListWidgetItem()
        head.setFlags(Qt.ItemFlag.NoItemFlags)
        head.setSizeHint(QSize(0, 30))
        self.choices.addItem(head)
        self.choices.setItemWidget(head, section(title))
        return head

    def _item(self, text: str, note: str, used: bool) -> QListWidgetItem:
        item = QListWidgetItem()
        item.setSizeHint(QSize(0, 35))
        item.setData(Qt.ItemDataRole.UserRole, text)
        self.choices.addItem(item)
        line = QWidget()
        line.setLayout(row(icon_label("pin", ACCENT if used else MUTED, 16), QLabel(text), None, label(note, "small"),
                           spacing=8, margins=(10, 0, 10, 0)))
        self.choices.setItemWidget(item, line)
        return item

    def _add_section(self, title: str, places: tuple[PlaceGroup, ...]) -> None:
        head = self._head(title)
        items = [self._item(g.text, count_text(len(g.photos)) if g.photos else g.note, bool(g.photos)) for g in places]
        self._sections.append((head, items))

    def _show_towns(self, text: str) -> list[int]:
        """Lists the towns named like `text` that the lists above lack; gives the heights of the rows shown."""
        if self._suggest is None or self._towns_head is None:
            return []
        for item in self._towns:
            self.choices.takeItem(self.choices.row(item))
        known = [item.data(Qt.ItemDataRole.UserRole) for _, items in self._sections for item in items]
        self._towns = [self._item(town, "", False) for town in self._suggest(text)
                       if not any(same_place(town, k) for k in known)]
        self._towns_head.setHidden(not self._towns)
        return [self._towns_head.sizeHint().height(), *(t.sizeHint().height() for t in self._towns)] \
            if self._towns else []

    def _filter(self, text: str) -> None:
        self._typed = text
        needle = " ".join(text.split()).casefold()
        heights = []
        for head, items in self._sections:
            shown = []
            for item in items:
                hidden = bool(needle) and needle not in item.data(Qt.ItemDataRole.UserRole).casefold()
                item.setHidden(hidden)
                if not hidden:
                    shown.append(item.sizeHint().height())
            head.setHidden(not shown)
            heights += [head.sizeHint().height(), *shown] if shown else []
        heights += self._show_towns(text)
        self.choices.setCurrentRow(-1)
        self.choices.setVisible(bool(heights))
        self.choices.setFixedHeight(sum(heights[:10]) + 4)

    def _visible_places(self) -> list[QListWidgetItem]:
        return [item for _, items in self._sections for item in items if not item.isHidden()] + self._towns

    def _pick(self, item: QListWidgetItem) -> None:
        self.entry.setText(item.data(Qt.ItemDataRole.UserRole))  # not an edit, so the list stays as it is
        self.entry.setFocus()

    def eventFilter(self, obj: QObject, e: QEvent) -> bool:  # noqa: N802
        """Up and Down in the box move the highlight through the list, showing the place it is on in the box."""
        if obj is self.entry and isinstance(e, QKeyEvent) and e.type() == QEvent.Type.KeyPress:
            key = e.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                shown = self._visible_places()
                if shown:
                    at = shown.index(self.choices.currentItem()) if self.choices.currentItem() in shown else -1
                    at = min(at + 1, len(shown) - 1) if key == Qt.Key.Key_Down else at - 1
                    self.choices.setCurrentItem(shown[at] if at >= 0 else None)
                    if at < 0:
                        self.choices.setCurrentRow(-1)
                    self.entry.setText(shown[at].data(Qt.ItemDataRole.UserRole) if at >= 0 else self._typed)
                return True
        return super().eventFilter(obj, e)

    def _update(self) -> None:
        self.ok.setEnabled(bool(self.entry.text().strip()))

    def _clear(self) -> None:
        self._cleared = True
        self.accept()

    def value(self) -> PlaceChoice | None:
        if self._cleared:
            return "clear", ""
        text = " ".join(self.entry.text().split())
        return ("set", text) if text else None

    def choice(self) -> PlaceChoice | None:
        return self.value() if self.exec() == QDialog.DialogCode.Accepted else None


class SetDateDialog(Sheet):
    """Give the photos one date and time, or move their times earlier or later."""

    def __init__(self, parent: QWidget | None, title: str, intro: str, current: CaptureDate | None,
                 can_shift: bool) -> None:
        super().__init__(parent, title, 440)
        self.current = current
        self.mode = Segmented([("Set the date", None), ("Move the time", None)])
        self.mode.setEnabled(can_shift)
        self.when = QDateTimeEdit()
        self.when.setDisplayFormat(DATE_SHOWN)
        self.when.setCalendarPopup(True)
        _plain_calendar(self.when.calendarWidget())
        start = current.value.replace(tzinfo=None) if current else datetime.now().replace(second=0, microsecond=0)
        self.when.setDateTime(QDateTime(start))
        self.direction = QComboBox()
        self.direction.addItems(["Later", "Earlier"])
        self.days, self.hours, self.minutes = QSpinBox(), QSpinBox(), QSpinBox()
        for box, top, suffix in ((self.days, 3650, " days"), (self.hours, 23, " h"), (self.minutes, 59, " min")):
            box.setRange(0, top)
            box.setSuffix(suffix)
        self.example = label("", "small", wrap=True)
        set_page = QWidget()
        set_page.setLayout(column(self.when, label("The same date goes on every photo.", "small"), spacing=6))
        move_page = QWidget()
        move_page.setLayout(column(row(self.direction, self.days, self.hours, self.minutes, spacing=6),
                                   self.example, spacing=6))
        self.pages = QStackedWidget()
        self.pages.addWidget(set_page)
        self.pages.addWidget(move_page)
        self.mode.changed.connect(self.pages.setCurrentIndex)
        for box in (self.days, self.hours, self.minutes):
            box.valueChanged.connect(self._show_example)
        self.direction.currentIndexChanged.connect(self._show_example)
        self.body.addWidget(label(intro, "muted", wrap=True))
        self.body.addWidget(self.mode)
        self.body.addSpacing(4)
        self.body.addWidget(self.pages)
        self.add_buttons("Set date")
        self._show_example()

    def shift(self) -> timedelta:
        delta = timedelta(days=self.days.value(), hours=self.hours.value(), minutes=self.minutes.value())
        return -delta if self.direction.currentText() == "Earlier" else delta

    def _show_example(self) -> None:
        if self.current is None:
            self.example.setText("Every photo's time moves by the same amount.")
            return
        before = self.current.value.replace(tzinfo=None)
        after = before + self.shift()

        def fmt(d: datetime) -> str:
            return f"{d.day} {MONTHS[d.month - 1][:3]} {d.year}, {d.hour}:{d.minute:02}"

        self.example.setText(f"Every photo's time moves by the same amount: {fmt(before)} becomes {fmt(after)}.")

    def value(self) -> str | timedelta:
        """Typed text the session reads back (offset of the current date kept), or a shift."""
        if self.mode.index() == 1:
            return self.shift()
        chosen = self.when.dateTime().toPython()
        offset = self.current.value.utcoffset() if self.current else None
        text = chosen.strftime("%Y-%m-%d %H:%M:%S")
        if offset is not None:
            minutes = int(offset.total_seconds() // 60)
            text += f"{'-' if minutes < 0 else '+'}{abs(minutes) // 60:02}:{abs(minutes) % 60:02}"
        return text

    def choice(self) -> str | timedelta | None:
        return self.value() if self.exec() == QDialog.DialogCode.Accepted else None


class TextDialog(Sheet):
    """One line of text, such as a caption or the owner; empty means "take it away"."""

    def __init__(self, parent: QWidget | None, title: str, intro: str, current: str, ok_text: str,
                 note: str = "", suggest: Suggest | None = None) -> None:
        super().__init__(parent, title, 440)
        self.entry = QLineEdit(current)
        self.entry.selectAll()
        if suggest is not None:
            self._offer(suggest)
        self.body.addWidget(label(intro, "muted", wrap=True))
        self.body.addWidget(self.entry)
        self.note = label(note, "small", wrap=True)
        self.note.setVisible(bool(note))
        self.body.addWidget(self.note)
        self.add_buttons(ok_text)

    def _offer(self, suggest: Suggest) -> None:
        """A list under the box of towns named like what is typed; a town found by another of its names shows too."""
        towns = QStringListModel(self)
        completer = QCompleter(towns, self)
        completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self.entry.setCompleter(completer)
        self.entry.textEdited.connect(lambda text: (towns.setStringList(suggest(text)), completer.complete()))

    def value(self) -> str:
        return " ".join(self.entry.text().split())

    def choice(self) -> str | None:
        return self.value() if self.exec() == QDialog.DialogCode.Accepted else None


class EditLinesDialog(Sheet):
    """The stamp's lines, each built from parts: fields picked from a menu, or the person's own text."""

    def __init__(self, parent: QWidget | None, template: tuple[str, ...]) -> None:
        super().__init__(parent, "Lines on the stamp", 560)
        self.lines: list[Line] = template_lines(template)
        self.body.addWidget(label("Each line shows the parts a photo has. A part it lacks is left out, together "
                                  "with its separator.", "muted", wrap=True))
        self.rows = QVBoxLayout()
        self.rows.setContentsMargins(0, 6, 0, 0)
        self.rows.setSpacing(8)
        self.body.addLayout(self.rows)
        self.add_line_link = link("Add a line")
        self.add_line_link.setIcon(icon("plus", ACCENT, 14))
        self.add_line_link.clicked.connect(self.add_line)
        self.body.addWidget(self.add_line_link, 0, Qt.AlignmentFlag.AlignLeft)
        self.add_buttons("Save lines")
        self._focus: tuple[int, int] | None = None
        self._rebuild()

    # ------------------------------------------------------------------ changes, also used by the tests
    def add_line(self) -> None:
        self.lines.append(Line())
        self._rebuild()

    def remove_line(self, i: int) -> None:
        del self.lines[i]
        self._rebuild()

    def move_line(self, i: int, delta: int) -> None:
        j = i + delta
        if 0 <= j < len(self.lines):
            self.lines[i], self.lines[j] = self.lines[j], self.lines[i]
            self._rebuild()

    def add_part(self, i: int, part: Part) -> None:
        self.lines[i].parts.append(part)
        self._focus = (i, len(self.lines[i].parts) - 1) if part.kind == "text" else None
        self._rebuild()

    def remove_part(self, i: int, j: int) -> None:
        del self.lines[i].parts[j]
        self._rebuild()

    def set_text(self, i: int, j: int, text: str) -> None:
        self.lines[i].parts[j] = Part("text", text)

    def set_separator(self, i: int, separator: str) -> None:
        self.lines[i].separator = separator
        self._rebuild()

    def value(self) -> tuple[str, ...]:
        return template_of(self.lines)

    def choice(self) -> tuple[str, ...] | None:
        return self.value() if self.exec() == QDialog.DialogCode.Accepted else None

    # ------------------------------------------------------------------ drawing
    def _rebuild(self) -> None:
        clear(self.rows)
        new_text: list[QLineEdit] = []
        for i, line in enumerate(self.lines):
            self.rows.addWidget(self._line_row(i, line, new_text))
        if not self.lines:
            self.rows.addWidget(label("No lines: the photos get no stamp text.", "small"))
        for edit in new_text:  # focused once it is inside the dialog, not while it is a window of its own
            edit.setFocus()
        self._focus = None
        self.adjustSize()

    def _line_row(self, i: int, line: Line, new_text: list[QLineEdit]) -> QFrame:
        items: list[QWidget | int | None] = []
        for j, part in enumerate(line.parts):
            items.append(self._chip(i, j, part, new_text))
        items.append(self._add_menu(i, line))
        items.append(None)
        if len(line.parts) > 1:
            sep = QComboBox()
            for value, name in SEPARATORS:
                sep.addItem(f"{value.strip()}   {name}" if value.strip() else name, value)
            if sep.findData(line.separator) < 0:
                sep.addItem(f"“{line.separator.strip()}”", line.separator)
            sep.setCurrentIndex(sep.findData(line.separator))
            sep.setToolTip("Between the parts")
            sep.activated.connect(lambda _k, box=sep: self.set_separator(i, box.currentData()))
            items.append(sep)
        for glyph, tip, act, enabled in (("up", "Move up", lambda: self.move_line(i, -1), i > 0),
                                         ("down", "Move down", lambda: self.move_line(i, 1), i < len(self.lines) - 1),
                                         ("trash", "Remove this line", lambda: self.remove_line(i), True)):
            b = QToolButton()
            b.setObjectName("icon")
            b.setIcon(QIcon(icon(glyph, MUTED, 16)))
            b.setToolTip(tip)
            b.setEnabled(enabled)
            b.clicked.connect(act)
            items.append(b)
        return boxed(row(*items, spacing=6, margins=(10, 8, 8, 8)), "lineitem")

    def _chip(self, i: int, j: int, part: Part, new_text: list[QLineEdit]) -> QWidget:
        tip, remove = "Take this part out", lambda: self.remove_part(i, j)
        if part.kind == "field":
            return removable_chip(part.label, tip, remove)
        edit = QLineEdit(part.value)
        edit.setObjectName("chipedit")
        edit.setPlaceholderText("Your text")
        edit.setFixedWidth(130)
        edit.textEdited.connect(lambda text: self.set_text(i, j, text))
        if self._focus == (i, j):
            new_text.append(edit)
        return boxed(row(edit, remove_button(tip, remove), spacing=2), "plain")

    def _add_menu(self, i: int, line: Line) -> QToolButton:
        add = QToolButton()
        add.setObjectName("addpart")
        add.setText("Add")
        add.setIcon(QIcon(icon("plus", ACCENT, 14)))
        add.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        add.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(add)
        used = {p.value for p in line.parts if p.kind == "field"}
        for name, shown in FIELD_NAMES.items():
            if name not in used:
                menu.addAction(shown, lambda n=name: self.add_part(i, Part("field", n)))
        menu.addSeparator()
        menu.addAction("Your own text", lambda: self.add_part(i, Part("text", "")))
        add.setMenu(menu)
        return add


def status_mark(glyph: str, fg: str, bg: str) -> QLabel:
    """A soft disc with an icon on it, beside a dialog's title."""
    side, ratio = 48, 2
    pm = QPixmap(side * ratio, side * ratio)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(bg))
    p.drawEllipse(QRectF(0, 0, side * ratio, side * ratio))
    p.drawPixmap(12 * ratio, 12 * ratio, icon(glyph, fg, 24 * ratio))
    p.end()
    pm.setDevicePixelRatio(ratio)
    mark = QLabel()
    mark.setPixmap(pm)
    mark.setFixedSize(side, side)
    return mark


class ConfirmDialog(Sheet):
    """A question with Cancel and one action."""

    def __init__(self, parent: QWidget | None, title: str, text: str, ok_text: str) -> None:
        super().__init__(parent, title, 440)
        self.body.addWidget(label(text, "", wrap=True))
        self.add_buttons(ok_text)

    def choice(self) -> bool:
        return self.exec() == QDialog.DialogCode.Accepted


DoneAction = Literal["report", "show", "folder"]
SHOWN_PROBLEMS = 3  # files named in the summary; the report lists them all


class DoneDialog(Sheet):
    """What a batch made, the space it took, and the photos that need a look."""

    def __init__(self, parent: QWidget | None, summary: RunSummary, look: int) -> None:
        """`look` counts the photos the "Show the N photos" button shows."""
        ended = summary.stopped or summary.error is not None
        mark = status_mark("stop", WARN, WARN_SOFT) if ended else status_mark("check", OK, OK_SOFT)
        super().__init__(parent, "Stopped" if ended else "All done", 500, f"Saved to {summary.out_root}", mark)
        self.action: DoneAction | None = None
        self.buttons_by_action: dict[DoneAction, QPushButton] = {}
        facts = QGridLayout()
        facts.setHorizontalSpacing(24)
        facts.setVerticalSpacing(8)
        facts.setColumnStretch(1, 1)
        for i, (name, value) in enumerate(self._facts(summary)):
            facts.addWidget(label(name, "muted"), i, 0)
            facts.addWidget(label(value), i, 1)
        self.body.addLayout(facts)
        if summary.stopped and summary.error is None:
            done = len(summary.results)
            self.body.addWidget(label(f"Stopped after {done:,} of {count_text(summary.total, 'file')}. Start again "
                                      "to do the rest: the ones already done are skipped.", "small", wrap=True))
        self.problems = self._problems(summary)
        if self.problems:
            box = column(spacing=4, margins=(14, 10, 14, 10))
            for i, text in enumerate(self.problems):
                line = label(text, "warn" if i == 0 else "small", wrap=True)
                box.addLayout(row(icon_label("alert", WARN, 16), line, spacing=8) if i == 0 else row(24, line))
            self.body.addSpacing(6)
            self.body.addWidget(boxed(box, "warnbox"))
        for action, text, glyph, kind, shown in (
                ("report", "Open report", "report", None, summary.report is not None),
                ("show", f"Show the {count_text(look)}", None, None, look > 0),
                ("folder", "Open folder", "open", "primary", True)):
            if shown:
                b = button(text, glyph, kind, "white" if kind else TEXT)
                b.clicked.connect(lambda _c=False, a=action: self._chose(a))
                self.buttons.addWidget(b)
                self.buttons_by_action[action] = b

    def _facts(self, summary: RunSummary) -> list[tuple[str, str]]:
        facts = [("Processed", count_text(len(summary.processed)))]
        if unchanged := summary.unchanged:
            facts.append(("Copied unchanged", count_text(len(unchanged), "file")))
        before, after = summary.space
        if before:
            change = round((1 - after / before) * 100)
            how = f"{change}% smaller" if change > 0 else f"{-change}% larger" if change < 0 else "the same"
            facts.append(("Space", f"{size_text(before)}  →  {size_text(after)}, {how}"))
        facts.append(("Time", duration_text(summary.seconds)))
        return facts

    @staticmethod
    def _problems(summary: RunSummary) -> list[str]:
        """The warning box's lines: a headline, then a few of the files it is about."""
        if summary.error:
            return [summary.error]
        failed, noted = summary.failed, summary.noted
        if not failed and not noted and summary.report is not None:
            return []
        heads = [] if summary.report is not None else ["The report could not be saved"]
        if failed:
            heads.append(f"{count_text(len(failed), 'file')} could not be processed")
        if noted:
            heads.append(f"{count_text(len(noted))} {'has' if len(noted) == 1 else 'have'} notes in the report")
        lines = ["; ".join(heads) + "."]
        for r in (*failed, *noted)[:SHOWN_PROBLEMS]:
            lines.append(f"{r.src.name}: {r.warnings[0] if r.warnings else 'failed'}")
        if (more := len(failed) + len(noted) - SHOWN_PROBLEMS) > 0:
            lines.append(f"…and {more:,} more in the report.")
        return lines

    def _chose(self, action: DoneAction) -> None:
        self.action = action
        self.accept()

    def choice(self) -> DoneAction | None:
        self.exec()
        return self.action
