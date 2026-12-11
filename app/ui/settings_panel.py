"""The right-hand panel: a preview of the chosen photo, and the settings every photo gets."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtCore import QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor, QFont, QIcon, QImage, QMouseEvent, QPainter, QPainterPath, QPaintEvent, QPen, QPixmap,
)
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QFrame, QLabel, QLineEdit, QMenu, QPushButton, QSizePolicy, QSlider,
    QSpinBox, QToolButton, QWidget,
)

from app.core.dates import MONTHS, CaptureDate
from app.core.encode import GRID, ONE
from app.core.places import PlaceSource
from app.core.layout import DEFAULT_THICKNESS_PCT
from app.core.place_index import PlaceIndex
from app.core.settings import DATE_FORMATS, RGB, Corner, FrameStyle, Mode, Resize, Settings
from app.ui.dialogs import EditLinesDialog, PlaceChoice, SetPlaceDialog, town_suggester
from app.ui.kit import (
    FlowLayout, Segmented, clear, column, combo, icon_label, label, link, removable_chip, row, scroll, section,
)
from app.ui.sources import count_text
from app.ui.theme import ACCENT, ACCENT_SOFT, BORDER, LINE, MUTED, PANEL, TEXT, WARN, icon
from app.ui.workers import PreviewWorker
from app.workspace.groups import FOUND, places_used
from app.workspace.lines import missing_default_lines, parse_line, with_default_line
from app.workspace.session import PhotoInfo, Snapshot

PANEL_WIDTH = 330
PREVIEW_HEIGHT = 200
PLACE_FROM = {
    PlaceSource.PHOTO: "You set it", PlaceSource.FOLDER: "You set it on its folder",
    PlaceSource.SESSION: "You set it for all photos", PlaceSource.FILE: "Saved in the photo",
    PlaceSource.AUTO: "From GPS", PlaceSource.ONLINE: "From GPS (online map)",
    PlaceSource.BORROWED: "Guessed from a nearby photo",
}
DATE_FROM = {
    "EXIF DateTimeOriginal": "From the camera", "XMP exif:DateTimeOriginal": "Saved in the photo",
    "XMP photoshop:DateCreated": "Saved in the photo", "IPTC DateCreated": "Saved in the photo",
    "EXIF CreateDate": "From the camera's save time", "typed": "You set it",
}
SIZES: tuple[tuple[str, Resize | str], ...] = (
    ("Original size", "none"), ("Long side 4096 px", ("long", 4096)), ("Long side 3072 px", ("long", 3072)),
    ("Long side 2048 px", ("long", 2048)), ("Long side…", "long"), ("Percent of the original…", "pct"))
QUALITIES = (("Auto", Mode.AUTO), ("Unchanged", Mode.UNCHANGED), ("Manual", Mode.MANUAL), ("Target size", Mode.TARGET))
QUALITY_NOTES = {
    Mode.AUTO: "Auto picks the smallest file that looks the same as the original.",
    Mode.UNCHANGED: "Photos with nothing to draw are copied as they are; the rest are saved at the highest quality.",
    Mode.MANUAL: "Every photo is saved at the quality you pick.",
    Mode.TARGET: "Each photo gets the best quality that fits under the size you pick.",
}
COLOURS: tuple[tuple[str, RGB], ...] = (("White", (255, 255, 255)), ("Black", (0, 0, 0)),
                                        ("Light grey", (232, 232, 232)), ("Cream", (246, 240, 225)))
FRAMES = (("none", "None"), ("classic", "Classic"), ("mat", "Mat"), ("band", "Band"))
AUTO_SHOWN = 4  # places listed under "Auto (from GPS)"; the rest go in its tooltip
AUTO, TYPE, OTHER = "auto", "type", "other"  # combo entries that are not a value


def when_text(d: CaptureDate) -> str:
    v = d.value
    return f"{v.day} {MONTHS[v.month - 1][:3]} {v.year}, {v.hour}:{v.minute:02}"


def auto_places(photos: Sequence[PhotoInfo]) -> tuple[list[tuple[str, int]], int]:
    """The places Auto gives (most used first, with photo counts) and how many photos get none."""
    found = [p for p in photos if p.place is not None and p.place.source in FOUND]
    return places_used(found), sum(1 for p in photos if p.place is None)


class FrameTile(QFrame):
    """A small picture of a frame style, so the choice is seen rather than read."""

    clicked = Signal(str)

    def __init__(self, kind: str, title: str) -> None:
        super().__init__()
        self.kind, self.title, self.checked = kind, title, False
        self.setMinimumWidth(56)
        self.setFixedHeight(78)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"{title} frame")

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(70, 78)

    def set_checked(self, on: bool) -> None:
        self.checked = on
        self.update()

    def mousePressEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if self.isEnabled() and e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.kind)

    def paintEvent(self, _e: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(1.0 if self.isEnabled() else 0.5)
        scale = min(1.0, self.width() / 70)
        p.translate((self.width() - 70 * scale) / 2, 0)
        p.scale(scale, scale)
        box = QRectF(3, 3, 64, 50)
        p.setPen(QPen(QColor(ACCENT if self.checked else BORDER), 2 if self.checked else 1))
        p.setBrush(QColor(ACCENT_SOFT if self.checked else PANEL))
        p.drawRoundedRect(box, 8, 8)
        photo = QRectF(15, 12, 40, 30)
        p.setPen(Qt.PenStyle.NoPen)
        if self.kind == "classic":
            p.setBrush(QColor("#30343A"))
            p.drawRect(photo.adjusted(-4, -4, 4, 4))
            p.setBrush(QColor("white"))
            p.drawRect(photo.adjusted(-2, -2, 2, 2))
        elif self.kind in ("mat", "band"):
            p.setBrush(QColor("white"))
            p.setPen(QPen(QColor(LINE), 1))
            p.drawRect(photo.adjusted(-6, -6, 6, 6) if self.kind == "mat" else photo.adjusted(-3, -3, 3, 8))
            p.setPen(Qt.PenStyle.NoPen)
            if self.kind == "band":
                photo = photo.adjusted(0, 0, 0, -5)
        p.setBrush(QColor("#7FA7D9"))
        p.drawRect(photo)
        p.setBrush(QColor("#4E7D4A"))
        hill = QPainterPath()
        hill.moveTo(photo.bottomLeft())
        hill.lineTo(photo.left() + 14, photo.top() + photo.height() * 0.45)
        hill.lineTo(photo.left() + 26, photo.top() + photo.height() * 0.7)
        hill.lineTo(photo.right(), photo.top() + photo.height() * 0.35)
        hill.lineTo(photo.bottomRight())
        p.drawPath(hill)
        f = QFont(self.font())
        f.setPixelSize(12)
        f.setWeight(QFont.Weight.DemiBold if self.checked else QFont.Weight.Normal)
        p.setFont(f)
        p.setPen(QColor(TEXT if self.checked else MUTED))
        p.drawText(QRect(0, 58, 70, 18), Qt.AlignmentFlag.AlignCenter, self.title)
        p.end()


class CornerPicker(QFrame):
    """Four corners of a small photo; the lit one is where the stamp goes."""

    chosen = Signal(str)
    SPOTS: dict[Corner, tuple[int, int]] = {"tl": (6, 5), "tr": (40, 5), "bl": (6, 21), "br": (40, 21)}
    NAMES = {"tl": "Top left", "tr": "Top right", "bl": "Bottom left", "br": "Bottom right"}

    def __init__(self) -> None:
        super().__init__()
        self.corner: Corner = "br"
        self.setFixedSize(58, 36)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_corner(self, corner: Corner) -> None:
        self.corner = corner
        self.setToolTip(f"Stamp corner: {self.NAMES[corner].lower()}")
        self.update()

    def mousePressEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if not self.isEnabled():
            return
        pos = e.position()
        corner = ("t" if pos.y() < self.height() / 2 else "b") + ("l" if pos.x() < self.width() / 2 else "r")
        self.chosen.emit(corner)

    def paintEvent(self, _e: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(1.0 if self.isEnabled() else 0.5)
        p.setPen(QPen(QColor(LINE), 1))
        p.setBrush(QColor(PANEL))
        p.drawRoundedRect(QRectF(0.5, 0.5, 57, 35), 7, 7)
        p.setPen(Qt.PenStyle.NoPen)
        for c, (x, y) in self.SPOTS.items():
            p.setBrush(QColor(ACCENT if c == self.corner else "#D5DAE0"))
            p.drawRoundedRect(QRectF(x, y, 12, 10), 2.5, 2.5)
        p.end()


def _field(title: str, widget: QWidget | Any, note: str = "") -> QWidget:
    w = QWidget()
    w.setLayout(column(label(title, "muted"), widget, *([label(note, "small", wrap=True)] if note else []),
                       spacing=5))
    return w


def _check(text: str, tip: str = "") -> QCheckBox:
    box = QCheckBox(text)
    box.setCursor(Qt.CursorShape.PointingHandCursor)
    box.setToolTip(tip)
    return box


def _narrow(box: QComboBox) -> QComboBox:
    """Lets the box be narrower than its longest entry; the open list still shows every entry whole."""
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(6)
    return box


class SettingsPanel(QFrame):
    """Shows one photo as it will come out, and edits the settings every photo gets.

    Changes go out as signals; the panel shows what the next snapshot says, so it never drifts from the session.
    """

    settings_changed = Signal(object)  # {Settings field: new value}; Qt would turn a dict's enums into text
    owner_changed = Signal(str)
    session_place_changed = Signal(object)  # str, or None for Auto
    place_wanted = Signal(object)  # Path of the previewed photo
    date_wanted = Signal(object)

    def __init__(self, previews: PreviewWorker, towns: PlaceIndex | None = None) -> None:
        super().__init__()
        self.setObjectName("panel")
        self.setFixedWidth(PANEL_WIDTH)
        self.previews = previews
        self.towns = towns
        self.snap: Snapshot | None = None
        self.info: PhotoInfo | None = None
        self._chosen: Path | None = None
        self._loading = False
        self._asked = 0
        self._drawn: tuple[Any, ...] | None = None
        previews.ready.connect(self._preview_ready)
        previews.failed.connect(self._preview_failed)
        self.top = self._preview_part()
        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFixedHeight(1)
        self.divider = divider
        self.lock = QWidget()
        self.lock.setLayout(row(icon_label("alert", MUTED, 16),
                                label("Settings are locked until the photos are done.", "small", wrap=True),
                                spacing=8, margins=(16, 10, 16, 0)))
        self.lock.setVisible(False)
        self.body = QWidget()
        self.body.setLayout(self._settings_part())
        self.setLayout(column(self.top, divider, self.lock, scroll(self.body), spacing=0))
        self._show_photo_rows()

    # ------------------------------------------------------------------ building
    def _preview_part(self) -> QWidget:
        self.mode = Segmented([("Whole photo", None), ("Close-up", None)])
        self.mode.changed.connect(lambda _i: self._ask_preview())
        self.picture = QLabel()
        self.picture.setObjectName("preview")
        self.picture.setFixedHeight(PREVIEW_HEIGHT)
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.picture.setWordWrap(True)
        self.place_icon, self.place_value, self.place_from = icon_label("pin", ACCENT, 18), label(""), label(
            "", "small")
        self.date_icon, self.date_value, self.date_from = icon_label("calendar", ACCENT, 18), label(""), label(
            "", "small")
        self.place_link, self.date_link = link("Change"), link("Change")
        self.place_link.clicked.connect(lambda: self.info and self.place_wanted.emit(self.info.src))
        self.date_link.clicked.connect(lambda: self.info and self.date_wanted.emit(self.info.src))
        for value in (self.place_value, self.date_value):
            value.setMinimumWidth(1)
        top = QWidget()
        top.setLayout(column(
            row(section("Preview"), None, self.mode, spacing=8), self.picture,
            row(self.place_icon, column(self.place_value, self.place_from, spacing=0), None, self.place_link,
                spacing=10),
            row(self.date_icon, column(self.date_value, self.date_from, spacing=0), None, self.date_link, spacing=10),
            spacing=10, margins=(16, 16, 16, 12)))
        return top

    def _settings_part(self) -> Any:
        self.owner = QLineEdit()
        self.owner.setPlaceholderText("No owner line")
        self.owner.editingFinished.connect(self._owner_done)
        self.place = _narrow(QComboBox())
        self.place.activated.connect(self._place_chosen)
        self.auto_note = label("", "small", wrap=True)
        self.auto_note.setTextFormat(Qt.TextFormat.RichText)
        self.chips = FlowLayout(spacing=6)
        chips = QWidget()
        chips.setLayout(self.chips)
        self.edit_lines = link("Edit lines")
        self.edit_lines.clicked.connect(self._edit_lines)
        self.corner = CornerPicker()
        self.corner.chosen.connect(lambda c: self._stamp(corner=c))
        self.text_colour = _narrow(QComboBox())
        self.text_colour.activated.connect(self._text_colour_chosen)
        self.tiles = {kind: FrameTile(kind, title) for kind, title in FRAMES}
        for tile in self.tiles.values():
            tile.clicked.connect(lambda kind: self._frame(kind=kind))
        self.size = _narrow(combo(*(text for text, _ in SIZES)))
        self.size.activated.connect(self._size_chosen)
        self.size_number = QSpinBox()
        self.size_number.setKeyboardTracking(False)
        self.size_number.valueChanged.connect(self._size_number_changed)
        self.quality = _narrow(combo(*(text for text, _ in QUALITIES)))
        self.quality.activated.connect(lambda i: self._change(mode=QUALITIES[i][1], **self._mode_defaults(i)))
        self.quality_note = label("", "small", wrap=True)
        self.manual = QSlider(Qt.Orientation.Horizontal)
        self.manual.setRange(0, len(GRID) - 1)
        _on_settle(self.manual, lambda v: self._change(manual_step=len(GRID) - 1 - v))
        self.manual_row = QWidget()
        self.manual_row.setLayout(column(self.manual, row(label("Smaller files", "small"), None,
                                                          label("Better quality", "small")), spacing=2))
        self.target = QSpinBox()
        self.target.setRange(1, 100)
        self.target.setSuffix(" MB or less")
        self.target.setKeyboardTracking(False)
        self.target.valueChanged.connect(lambda v: self._change(target_mb=float(v)))
        self.more_button = QPushButton("More settings")
        self.more_button.setObjectName("more")
        self.more_button.setCheckable(True)
        self.more_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more_chevron = icon_label("chev", MUTED, 16)
        self.more_chevron.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.more_button.setLayout(row(None, self.more_chevron))
        self.more_button.toggled.connect(self._show_more)
        self.more = self._more_part()
        self.more.setVisible(False)
        self._show_more(False)
        lay = column(
            section("Stamp"), _field("Owner", self.owner),
            _field("Place for all photos", column(self.place, self.auto_note, spacing=6)),
            column(row(label("Lines", "muted"), None, self.edit_lines), chips, spacing=5),
            row(_field("Corner", self.corner), 14, _field("Text colour", self.text_colour), spacing=0), 6,
            section("Frame"), row(*self.tiles.values(), spacing=4), 6,
            section("Size and quality"),
            row(_field("Size", self.size), _field("Quality", self.quality), spacing=10),
            self.size_number, self.manual_row, self.target, self.quality_note, 4, self.more_button,
            self.more, None,
            spacing=10, margins=(16, 12, 20, 16))
        return lay

    def _more_part(self) -> QWidget:
        self.date_format = _narrow(combo(*DATE_FORMATS))
        self.date_format.activated.connect(lambda i: self._change(date_format=DATE_FORMATS[i]))
        self.text_size = QSlider(Qt.Orientation.Horizontal)
        self.text_size.setRange(10, 60)
        self.text_size_value = label("", "small")
        self.text_size.valueChanged.connect(lambda v: self.text_size_value.setText(f"{v / 10:.1f}%"))
        _on_settle(self.text_size, lambda v: self._stamp(size_pct=v / 10))
        self.backing = _check("Soft box behind the text")
        self.backing.toggled.connect(lambda on: self._stamp(backing=on))
        self.frame_colour = _narrow(QComboBox())
        self.frame_colour.activated.connect(self._frame_colour_chosen)
        self.thickness = QSlider(Qt.Orientation.Horizontal)
        self.thickness.setRange(1, 80)
        self.thickness_value = label("", "small")
        self.thickness.valueChanged.connect(lambda v: self.thickness_value.setText(f"{v / 10:.1f}%"))
        _on_settle(self.thickness, lambda v: self._frame(thickness_pct=v / 10))
        self.thickness_reset = link("Default")
        self.thickness_reset.clicked.connect(lambda: self._frame(thickness_pct=None))
        self.pass_mark = QSpinBox()
        self.pass_mark.setRange(70, 99)
        self.pass_mark.setKeyboardTracking(False)
        self.pass_mark.valueChanged.connect(lambda v: self._change(pass_mark=float(v)))
        self.lossless = _check("Save changed photos as PNG", "PNG keeps every pixel exactly; files are much larger.")
        self.lossless.toggled.connect(lambda on: self._change(lossless_png=on))
        self.flags: dict[str, QCheckBox] = {}
        for name, text, tip in (
                ("use_raw", "Use the raw file of a raw + JPEG pair",
                 "When a shot was saved as both raw and JPEG, the raw one is used."),
                ("always_develop", "Always develop raw files fully",
                 "Slower, but never uses the small picture the camera keeps inside a raw file."),
                ("write_back_place", "Save the place in the photos",
                 "The place name is written into the saved photos, so other apps show it."),
                ("remove_gps", "Remove GPS from the saved photos", "Saved photos keep no GPS position."),
                ("skip_already_stamped", "Skip photos stamped before", "Photos this tool stamped before are left out."),
                ("online_places", "Look up place names online",
                 "Names places more exactly than the built-in list."),
                ("copy_other_files", "Copy videos too",
                 "Videos and animated images in the folders are copied as they are. Documents are left out.")):
            box = _check(text, tip)
            box.toggled.connect(lambda on, n=name: self._change(**{n: on}))
            self.flags[name] = box
        self.home = _narrow(QComboBox())
        self.home.activated.connect(lambda _i: self._change(home_country=self.home.currentData() or None))
        self.pass_mark_row = _field("Pass mark for Auto", self.pass_mark, "80 looks the same as the original at full "
                                    "size. Higher keeps more fine grain and makes larger files.")
        more = QWidget()
        more.setLayout(column(
            _field("Date format", self.date_format),
            _field("Text size", row(self.text_size, self.text_size_value, spacing=8)), self.backing,
            _field("Frame colour", self.frame_colour),
            _field("Frame thickness", row(self.thickness, self.thickness_value, self.thickness_reset, spacing=8)),
            self.pass_mark_row, self.lossless,
            *[self.flags[n] for n in ("use_raw", "always_develop", "write_back_place", "remove_gps",
                                      "skip_already_stamped", "online_places")],
            label("Sends GPS positions to OpenStreetMap.", "small"),
            _field("Home country", self.home, "Places in this country leave out the country name."),
            self.flags["copy_other_files"], spacing=10))
        return more

    # ------------------------------------------------------------------ showing the session
    def show_snapshot(self, snap: Snapshot) -> None:
        self.snap = snap
        s = snap.settings
        self._loading = True
        try:
            if not self.owner.hasFocus():
                self.owner.setText(snap.owner)
            self._show_place(snap)
            self._show_lines(s.template)
            self.corner.set_corner(s.stamp.corner)
            self._show_colours(self.text_colour, s.stamp.colour, auto=True)
            for kind, tile in self.tiles.items():
                tile.set_checked(kind == s.frame.kind)
            self._show_size(s.resize)
            self._show_quality(s)
            self.date_format.setCurrentIndex(max(0, DATE_FORMATS.index(s.date_format)
                                                 if s.date_format in DATE_FORMATS else 0))
            self.text_size.setValue(round(s.stamp.size_pct * 10))
            self.text_size_value.setText(f"{s.stamp.size_pct:.1f}%")
            self.backing.setChecked(s.stamp.backing)
            self._show_colours(self.frame_colour, s.frame.colour, auto=False)
            self._show_thickness(s.frame)
            self.pass_mark.setValue(round(s.pass_mark))
            self.lossless.setChecked(s.lossless_png)
            for name, box in self.flags.items():
                box.setChecked(bool(getattr(s, name)))
            self._show_home(snap)
        finally:
            self._loading = False
        self.show_photo(self._chosen)

    def show_photo(self, path: Path | None) -> None:
        """Previews this photo; with none chosen (or gone), the first one."""
        self._chosen = path
        photos = self.snap.photos if self.snap else ()
        self.info = next((p for p in photos if p.src == path), photos[0] if photos else None)
        self._show_photo_rows()
        self._ask_preview()

    def set_running(self, running: bool) -> None:
        self.lock.setVisible(running)
        self.body.setEnabled(not running)
        self.place_link.setEnabled(not running)
        self.date_link.setEnabled(not running)

    def _show_photo_rows(self) -> None:
        info = self.info
        self.top.setVisible(info is not None)
        self.divider.setVisible(info is not None)
        if info is None:
            return
        place = info.place
        self.place_icon.setPixmap(icon("pin", ACCENT if place else WARN, 18))
        self.place_value.setText(place.text if place else "No place")
        self.place_value.setObjectName("" if place else "warn")
        self.place_value.style().polish(self.place_value)
        self.place_from.setText(PLACE_FROM[place.source] if place else "No GPS in this photo")
        self.place_link.setText("Change" if place else "Set")
        date = info.date
        self.date_icon.setPixmap(icon("calendar", ACCENT if date else WARN, 18))
        self.date_value.setText(when_text(date) if date else "No date")
        self.date_value.setObjectName("" if date else "warn")
        self.date_value.style().polish(self.date_value)
        self.date_from.setText(DATE_FROM.get(date.source, "Saved in the photo") if date else "No date in this photo")
        self.date_link.setText("Change" if date else "Set")

    def _show_place(self, snap: Snapshot) -> None:
        self.place.clear()
        self.place.addItem("Auto (from GPS)", AUTO)
        if snap.session_place:
            self.place.addItem(snap.session_place, snap.session_place)
        self.place.addItem("Type one place…", TYPE)
        self.place.setCurrentIndex(1 if snap.session_place else 0)
        if snap.session_place:
            self.auto_note.setText(f"Every photo gets “{snap.session_place}”, except photos and folders you "
                                   "gave their own place.")
            return
        used, none = auto_places(snap.photos)
        if not snap.photos:
            self.auto_note.setText("Each photo gets the place its GPS position names.")
            return
        rows = [f"<tr><td>{_html(text)}</td><td align='right'>&nbsp;&nbsp;{count_text(n)}</td></tr>"
                for text, n in used[:AUTO_SHOWN]]
        if len(used) > AUTO_SHOWN:
            rest = sum(n for _, n in used[AUTO_SHOWN:])
            rows.append(f"<tr><td>{count_text(len(used) - AUTO_SHOWN, 'more place')}</td><td align='right'>"
                        f"{count_text(rest)}</td></tr>")
        if none:
            rows.append(f"<tr><td style='color:{WARN}'>No place</td><td align='right' style='color:{WARN}'>"
                        f"{count_text(none)}</td></tr>")
        head = "Auto gives these places:" if used else "No photo has a GPS place."
        self.auto_note.setText(f"{head}<table width='100%' cellspacing='0' cellpadding='1'>{''.join(rows)}</table>")
        self.auto_note.setToolTip("\n".join(f"{text}: {count_text(n)}" for text, n in used))

    def _show_lines(self, template: tuple[str, ...]) -> None:
        """A chip per line, each with a cross to leave it off; Add puts back owner, place or date."""
        clear(self.chips)
        shown = 0
        for i, text in enumerate(template):
            if (line := parse_line(text)).parts:
                rest = (*template[:i], *template[i + 1:])
                self.chips.addWidget(removable_chip(line.label, "Leave this off the stamp",
                                                   lambda r=rest: self._change(template=r)))
                shown += 1
        if not shown:
            self.chips.addWidget(label("No stamp text", "chipmuted"))
        if missing := missing_default_lines(template):
            add = QToolButton()
            add.setObjectName("addpart")
            add.setText("Add")
            add.setIcon(QIcon(icon("plus", ACCENT, 14)))
            add.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            add.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            menu = QMenu(add)
            for line in missing:
                menu.addAction(parse_line(line).label,
                               lambda _checked=False, ln=line: self._change(template=with_default_line(template, ln)))
            add.setMenu(menu)
            self.chips.addWidget(add)

    def _show_colours(self, box: QComboBox, colour: str | RGB, auto: bool) -> None:
        box.clear()
        if auto:
            box.addItem("Auto", AUTO)
        for name, rgb in COLOURS:
            box.addItem(_swatch(rgb), name, _colour_key(rgb))
        if colour != "auto" and box.findData(_colour_key(colour)) < 0:
            box.addItem(_swatch(colour), "Your colour", _colour_key(colour))  # type: ignore[arg-type]
        box.addItem("Other…", OTHER)
        box.setCurrentIndex(box.findData(_colour_key(colour)))

    def _show_size(self, resize: Resize) -> None:
        at = next((i for i, (_, v) in enumerate(SIZES) if v == resize), None)
        if at is None:
            at = 4 if resize[0] == "long" else 5  # type: ignore[index]
        self.size.setCurrentIndex(at)
        custom = SIZES[at][1] in ("long", "pct")
        self.size_number.setVisible(custom)
        if custom:
            kind = SIZES[at][1]
            self.size_number.setRange(*((256, 30000) if kind == "long" else (5, 99)))
            self.size_number.setSuffix(" px on the long side" if kind == "long" else "% of the original")
            start = resize[1] if resize != "none" else (2048 if kind == "long" else 50)  # type: ignore[index]
            self.size_number.setValue(start)

    def _show_quality(self, s: Settings) -> None:
        self.quality.setCurrentIndex(next(i for i, (_, m) in enumerate(QUALITIES) if m is s.mode))
        self.quality_note.setText(QUALITY_NOTES[s.mode])
        self.manual_row.setVisible(s.mode is Mode.MANUAL)
        self.manual.setValue(len(GRID) - 1 - (s.manual_step if s.manual_step is not None else ONE))
        self.target.setVisible(s.mode is Mode.TARGET)
        self.target.setValue(round(s.target_mb or 5))
        self.pass_mark_row.setVisible(s.mode is Mode.AUTO)
        self.lossless.setVisible(s.mode is Mode.UNCHANGED)

    def _show_thickness(self, frame: FrameStyle) -> None:
        pct = frame.thickness_pct if frame.thickness_pct is not None else DEFAULT_THICKNESS_PCT.get(frame.kind, 0.4)
        self.thickness.setValue(round(pct * 10))
        self.thickness_value.setText(f"{pct:.1f}%" + ("" if frame.thickness_pct is not None else " (default)"))
        self.thickness_reset.setVisible(frame.thickness_pct is not None)
        self.thickness.setEnabled(frame.kind != "none")

    def _show_home(self, snap: Snapshot) -> None:
        countries = sorted({(p.place.country, p.place.country_code) for p in snap.photos
                            if p.place and p.place.country and p.place.country_code})
        self.home.clear()
        self.home.addItem("Automatic: where most photos are", "")
        for name, code in countries:
            self.home.addItem(name, code)
        code = snap.settings.home_country or ""
        if code and self.home.findData(code) < 0:
            self.home.addItem(code, code)
        self.home.setCurrentIndex(max(0, self.home.findData(code)))

    def _show_more(self, on: bool) -> None:
        self.more.setVisible(on)
        self.more_chevron.setPixmap(icon("down" if on else "chev", MUTED, 16))

    # ------------------------------------------------------------------ the user's changes
    def _change(self, **changes: Any) -> None:
        if not self._loading and self.snap is not None:
            self.settings_changed.emit(changes)

    def _stamp(self, **changes: Any) -> None:
        if self.snap is not None:
            self._change(stamp=dataclasses.replace(self.snap.settings.stamp, **changes))

    def _frame(self, **changes: Any) -> None:
        if self.snap is not None:
            self._change(frame=dataclasses.replace(self.snap.settings.frame, **changes))

    def _mode_defaults(self, index: int) -> dict[str, Any]:
        mode, s = QUALITIES[index][1], self.snap.settings if self.snap else Settings()
        if mode is Mode.MANUAL and s.manual_step is None:
            return {"manual_step": ONE}
        if mode is Mode.TARGET and s.target_mb is None:
            return {"target_mb": 5.0}
        return {}

    def _owner_done(self) -> None:
        if self.snap is not None and " ".join(self.owner.text().split()) != self.snap.owner:
            self.owner_changed.emit(" ".join(self.owner.text().split()))

    def _place_chosen(self, index: int) -> None:
        value = self.place.itemData(index)
        if value == AUTO:
            value = None
        elif value == TYPE:
            answer = self.place_answer()
            if answer is None or not answer[1]:
                self._loading = True
                self._show_place(self.snap)  # type: ignore[arg-type]
                self._loading = False
                return
            value = answer[1]
        if self.snap is not None and value != self.snap.session_place:
            self.session_place_changed.emit(value)

    def place_answer(self) -> PlaceChoice | None:
        assert self.snap is not None
        return SetPlaceDialog(self, "Place for all photos", "Every photo gets this place, unless you gave its "
                              "folder or the photo its own.", self.snap.places, False,
                              town_suggester(self.towns, self.snap)).choice()

    def _edit_lines(self) -> None:
        if self.snap is None:
            return
        template = self.lines_answer(self.snap.settings.template)
        if template is not None and template != self.snap.settings.template:
            self._change(template=template)

    def lines_answer(self, template: tuple[str, ...]) -> tuple[str, ...] | None:
        return EditLinesDialog(self, template).choice()

    def colour_answer(self, current: RGB | None) -> RGB | None:
        start = QColor(*current) if current else QColor("white")
        chosen = QColorDialog.getColor(start, self, "Pick a colour")
        return (chosen.red(), chosen.green(), chosen.blue()) if chosen.isValid() else None

    def _picked_colour(self, box: QComboBox, index: int, current: str | RGB) -> str | RGB | None:
        key = box.itemData(index)
        value: str | RGB | None
        if key == OTHER:
            value = self.colour_answer(current if current != "auto" else None)  # type: ignore[arg-type]
        else:
            value = "auto" if key == AUTO else tuple(int(c) for c in key.split(","))  # type: ignore[assignment]
        if value is None or value == current:
            box.setCurrentIndex(box.findData(_colour_key(current)))
            return None
        return value

    def _text_colour_chosen(self, index: int) -> None:
        if self.snap is not None and (c := self._picked_colour(self.text_colour, index,
                                                                self.snap.settings.stamp.colour)) is not None:
            self._stamp(colour=c)

    def _frame_colour_chosen(self, index: int) -> None:
        if self.snap is not None and (c := self._picked_colour(self.frame_colour, index,
                                                                self.snap.settings.frame.colour)) is not None:
            self._frame(colour=c)

    def _size_chosen(self, index: int) -> None:
        value = SIZES[index][1]
        if value == "long":
            value = ("long", 2048)
        elif value == "pct":
            value = ("pct", 50)
        self._change(resize=value)

    def _size_number_changed(self, number: int) -> None:
        if self.snap is not None and self.snap.settings.resize != "none":
            self._change(resize=(self.snap.settings.resize[0], number))

    # ------------------------------------------------------------------ the preview
    def _ask_preview(self) -> None:
        info, snap = self.info, self.snap
        if info is None or snap is None:
            return
        ratio = self.devicePixelRatioF()
        width, height = round((PANEL_WIDTH - 32) * ratio), round(PREVIEW_HEIGHT * ratio)
        close_up = self.mode.index() == 1
        key = (info.src, info.stamp_lines, snap.settings, close_up, width, height)
        if key == self._drawn:
            return
        self._drawn = key
        settings = snap.settings
        if close_up:
            self._asked = self.previews.request(lambda p: p.close_up(info, settings, width, height))
        else:
            self._asked = self.previews.request(lambda p: p.whole(info, settings, max(width, height)))

    def _preview_ready(self, number: int, image: QImage) -> None:
        if number != self._asked:
            return
        ratio = self.devicePixelRatioF()
        pm = QPixmap.fromImage(image)
        box = QSize(round(self.picture.width() * ratio), round(PREVIEW_HEIGHT * ratio))
        if pm.width() > box.width() or pm.height() > box.height():
            pm = pm.scaled(box, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        pm.setDevicePixelRatio(ratio)
        self.picture.setPixmap(pm)

    def _preview_failed(self, number: int, message: str) -> None:
        if number == self._asked:
            self.picture.setPixmap(QPixmap())
            self.picture.setText(message)


def _on_settle(slider: QSlider, act: Callable[[int], object]) -> None:
    """Acts once a drag ends, or at once for keys and clicks, so a drag does not redo the batch at every step."""
    slider.valueChanged.connect(lambda v: None if slider.isSliderDown() else act(v))
    slider.sliderReleased.connect(lambda: act(slider.value()))


def _colour_key(colour: str | Sequence[int]) -> str:
    return colour if isinstance(colour, str) else ",".join(str(c) for c in colour)


def _swatch(rgb: Sequence[int]) -> QIcon:
    pm = QPixmap(28, 28)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(LINE), 2))
    p.setBrush(QColor(*rgb))
    p.drawRoundedRect(QRectF(3, 3, 22, 22), 6, 6)
    p.end()
    pm.setDevicePixelRatio(2)
    return QIcon(pm)


def _html(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

