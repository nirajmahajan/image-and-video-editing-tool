"""Phase 2 mockups of the Photos workspace: real Qt widgets filled with sample data, rendered offscreen to PNG.

Rendered at 1440×900, and the two densest screens again at 1366×768, a common size for an older Windows laptop.

Run from the repository root after the tests have downloaded the samples:
    .venv/bin/python docs/superpowers/mockups/phase2/mockups.py
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
from PySide6.QtCore import QByteArray, QPoint, QRect, QRectF, QSize, Qt  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QColor, QFont, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap,
)
from PySide6.QtSvg import QSvgRenderer  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton,
    QScrollArea, QSizePolicy, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from app.core.layout import compose  # noqa: E402
from app.core.settings import FrameStyle, StampStyle  # noqa: E402

OUT = Path(__file__).resolve().parent
PHOTOS = ROOT / "build" / "mockup-photos"
ARROW = ROOT / "build" / "mockup-icons" / "chevron-down.svg"

BG, PANEL, BORDER, LINE = "#F2F3F5", "#FFFFFF", "#DFE3E8", "#C9CFD6"
TEXT, MUTED, FAINT = "#1A1D21", "#5B6470", "#8A929C"
ACCENT, ACCENT_DARK, ACCENT_SOFT = "#1F5FD6", "#1A50B5", "#E7EEFC"
WARN, WARN_SOFT, OK, OK_SOFT = "#8A5300", "#FFF1D1", "#17783F", "#DDF3E5"

QSS = f"""
* {{ font-size: 14px; color: {TEXT}; }}
#root {{ background: {BG}; }}
#topbar {{ background: {PANEL}; border-bottom: 1px solid {BORDER}; }}
#bottombar {{ background: {PANEL}; border-top: 1px solid {BORDER}; }}
#panel {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 10px; }}
#app {{ font-size: 15px; font-weight: 600; }}
#h1 {{ font-size: 17px; font-weight: 600; }}
#section {{ font-size: 12px; font-weight: 600; color: {MUTED}; }}
#muted {{ color: {MUTED}; }}
#small {{ color: {MUTED}; font-size: 12px; }}
#warn {{ color: {WARN}; }}
#link {{ color: {ACCENT}; }}
#chip {{ background: {ACCENT_SOFT}; color: {ACCENT_DARK}; border-radius: 6px; padding: 2px 8px; font-size: 12px; }}
#chipmuted {{ background: #EEF0F3; color: {MUTED}; border-radius: 6px; padding: 2px 8px; font-size: 12px; }}
#source {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; }}
#drop {{ background: {PANEL}; border: 2px dashed {LINE}; border-radius: 14px; }}
#hint {{ background: #EEF3EE; border-radius: 8px; }}
#selbar {{ background: {ACCENT_SOFT}; border-radius: 10px; }}
#strong {{ font-weight: 600; }}
#strongwarn {{ font-weight: 600; color: {WARN}; }}
#smallwarn {{ color: {WARN}; font-size: 12px; }}
#placeitem {{ background: transparent; border-radius: 8px; }}
#placeon {{ background: {ACCENT_SOFT}; border-radius: 8px; }}
#warnbox {{ background: {WARN_SOFT}; border-radius: 10px; }}
#divider {{ background: {BORDER}; }}
*:disabled {{ color: {FAINT}; }}
QLineEdit:disabled, QComboBox:disabled {{ background: #F6F7F9; border-color: {BORDER}; }}
QPushButton {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 8px; padding: 7px 14px; }}
QPushButton:disabled {{ color: {FAINT}; border-color: {BORDER}; }}
QPushButton#primary {{ background: {ACCENT}; color: white; border: none; font-size: 15px; font-weight: 600;
    padding: 10px 30px; }}
QPushButton#primary:disabled {{ background: #A9BEE9; color: white; }}
QPushButton#flat {{ border: none; background: transparent; color: {ACCENT}; padding: 4px 6px; }}
QPushButton#flat:disabled {{ color: {FAINT}; }}
QToolButton#seg {{ border: none; border-radius: 6px; padding: 6px 14px; background: transparent; color: {MUTED}; }}
QToolButton#seg:checked {{ background: {PANEL}; color: {TEXT}; border: 1px solid {BORDER}; }}
QToolButton#tab {{ border: none; border-bottom: 2px solid transparent; padding: 14px 6px 12px 6px;
    font-size: 15px; color: {MUTED}; background: transparent; }}
QToolButton#tab:checked {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; font-weight: 600; }}
QToolButton#tab:disabled {{ color: {FAINT}; }}
#segbox {{ background: #E8EBEF; border-radius: 8px; }}
QComboBox, QLineEdit {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 8px; padding: 6px 10px;
    min-height: 22px; }}
QComboBox::drop-down {{ border: none; width: 28px; }}
QComboBox::down-arrow {{ image: url("{ARROW.as_posix()}"); width: 14px; height: 14px; }}
QProgressBar {{ background: #E4E8ED; border: none; border-radius: 5px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}
QTreeWidget {{ border: none; background: {PANEL}; }}
QTreeWidget::item {{ height: 40px; border-bottom: 1px solid #EEF0F3; }}
QTreeWidget::item:selected {{ background: {ACCENT_SOFT}; color: {TEXT}; }}
QHeaderView::section {{ background: {PANEL}; border: none; border-bottom: 1px solid {BORDER}; padding: 8px 6px;
    color: {MUTED}; font-size: 12px; font-weight: 600; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px 0 2px 2px; }}
QScrollBar::handle:vertical {{ background: #C3C9D1; border-radius: 4px; min-height: 48px; margin: 0 2px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
"""

ICONS = {
    "folder": '<path d="M3 7.5A2.5 2.5 0 0 1 5.5 5H9l2 2.2h7.5A2.5 2.5 0 0 1 21 9.7v7.8a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 '
              '2.5 0 0 1 3 17.5z"/>',
    "photos": '<rect x="3" y="5" width="18" height="14" rx="2.5"/><circle cx="9" cy="10" r="1.8"/>'
              '<path d="M4 17l5-4.5 3.5 3 3-2.5L20 17"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "pin": '<path d="M12 21s-6.5-5.6-6.5-10.8a6.5 6.5 0 0 1 13 0C18.5 15.4 12 21 12 21z"/>'
           '<circle cx="12" cy="10" r="2.3"/>',
    "calendar": '<rect x="3.5" y="5" width="17" height="15.5" rx="2.5"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
    "caption": '<path d="M4 6h16M4 11h16M4 16h9"/>',
    "grid": '<rect x="4" y="4" width="6.5" height="6.5" rx="1.5"/>'
            '<rect x="13.5" y="4" width="6.5" height="6.5" rx="1.5"/>'
            '<rect x="4" y="13.5" width="6.5" height="6.5" rx="1.5"/>'
            '<rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.5"/>',
    "tree": '<path d="M5 4v14.5M5 8h5M5 16h5"/><rect x="11" y="5.5" width="9" height="5" rx="1.5"/>'
            '<rect x="11" y="13.5" width="9" height="5" rx="1.5"/>',
    "timeline": '<circle cx="6" cy="6" r="2"/><circle cx="6" cy="18" r="2"/><path d="M6 8v8M11 6h9M11 18h9M11 12h6"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    "x": '<path d="M7 7l10 10M17 7L7 17"/>',
    "alert": '<path d="M12 4l9 16H3z"/><path d="M12 10v4.5M12 17.2v.3"/>',
    "play": '<path d="M8 5.5v13l10.5-6.5z" fill="currentColor"/>',
    "stop": '<rect x="7" y="7" width="10" height="10" rx="1.5" fill="currentColor"/>',
    "open": '<path d="M14 4h6v6M20 4l-9 9M18 14v4.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 4 18.5v-11'
            'A1.5 1.5 0 0 1 5.5 6H10"/>',
    "report": '<path d="M7 3.5h7l4 4V20a.5.5 0 0 1-.5.5h-10A.5.5 0 0 1 7 20V3.5z"/>'
              '<path d="M14 3.5V8h4M10 12h5M10 15.5h5"/>',
    "shield": '<path d="M12 3l7.5 3v5.5c0 4.6-3.2 8.2-7.5 9.5-4.3-1.3-7.5-4.9-7.5-9.5V6z"/>'
              '<path d="M8.5 12l2.5 2.5 4.5-5"/>',
    "chev": '<path d="M9 6l6 6-6 6"/>',
    "drop": '<path d="M12 4v11M7.5 10.5L12 15l4.5-4.5"/><path d="M4 15.5V18a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2.5"/>',
    "edit": '<path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>',
    "undo": '<path d="M9 14L4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>',
}


def icon(name: str, colour: str = MUTED, size: int = 18) -> QPixmap:
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{colour}" '
           f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" color="{colour}">{ICONS[name]}</svg>')
    pm = QPixmap(QSize(size, size) * 2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    QSvgRenderer(QByteArray(svg.replace("currentColor", colour).encode())).render(p)
    p.end()
    pm.setDevicePixelRatio(2)
    return pm


def to_pixmap(a: np.ndarray) -> QPixmap:
    a = np.ascontiguousarray(a)
    h, w = a.shape[:2]
    return QPixmap.fromImage(QImage(a.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy())


# ---------------------------------------------------------------- sample photos

@dataclass
class Photo:
    name: str
    pixels: np.ndarray
    badges: tuple[str, ...] = ()
    selected: bool = False
    state: str = ""  # "", "done", "running"
    pix: QPixmap | None = None


@dataclass
class Group:
    title: str
    detail: str
    place: str | None
    photos: list[Photo] = field(default_factory=list)


def sample_photos() -> list[Photo]:
    sources = sorted(PHOTOS.glob("*.png"))
    if not sources:
        raise SystemExit(f"No sample photos in {PHOTOS}: run make_photos() first")
    crops = [(0, 0, 1, 1), (0.25, 0.1, 0.95, 0.9), (0, 0.2, 0.6, 1), (0.4, 0, 1, 0.65)]
    photos = []
    n = 2041
    for crop in crops:
        for src in sources:
            a = np.asarray(Image.open(src).convert("RGB"))
            h, w = a.shape[:2]
            x0, y0, x1, y1 = crop
            photos.append(Photo(f"IMG_{n}.JPG", a[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]))
            n += 3
    return photos


def make_photos() -> None:
    """Decodes the downloaded test samples once into small PNGs under build/."""
    from app.core.decode import decode
    from app.core.exiftool import ExifTool
    from app.core.probe import probe

    PHOTOS.mkdir(parents=True, exist_ok=True)
    names = ["sony.arw", "nikon.nef", "canon.cr3", "fujifilm.raf", "panasonic.rw2", "iphone.dng", "pixel.dng",
             "ultrahdr_motion.jpg", "apple_gainmap.jpg"]
    with ExifTool() as et:
        for n in names:
            d = decode(probe(et, ROOT / "tests" / ".cache" / "raw" / n), (255, 255, 255))
            px = d.pixels if d.pixels.dtype == np.uint8 else (d.pixels >> 8).astype(np.uint8)
            im = Image.fromarray(px)
            im.thumbnail((1400, 1400), Image.Resampling.LANCZOS)
            im.save(PHOTOS / (n.split(".")[0] + ".png"))


# ---------------------------------------------------------------- small widgets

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


def row(*items, spacing: int = 8, margins=(0, 0, 0, 0)) -> QHBoxLayout:
    lay = QHBoxLayout()
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    for it in items:
        if it is None:
            lay.addStretch(1)
        elif isinstance(it, int):
            lay.addSpacing(it)
        elif isinstance(it, QWidget):
            lay.addWidget(it)
        else:
            lay.addLayout(it)
    return lay


def column(*items, spacing: int = 8, margins=(0, 0, 0, 0)) -> QVBoxLayout:
    lay = QVBoxLayout()
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    for it in items:
        if it is None:
            lay.addStretch(1)
        elif isinstance(it, int):
            lay.addSpacing(it)
        elif isinstance(it, QWidget):
            lay.addWidget(it)
        else:
            lay.addLayout(it)
    return lay


def boxed(layout, name: str = "panel") -> QFrame:
    f = QFrame()
    f.setObjectName(name)
    f.setLayout(layout)
    return f


def segmented(options: list[tuple[str, str | None]], checked: int) -> QFrame:
    box = QFrame()
    box.setObjectName("segbox")
    lay = row(spacing=2, margins=(3, 3, 3, 3))
    for i, (text, icon_name) in enumerate(options):
        b = QToolButton()
        b.setObjectName("seg")
        b.setText(text)
        b.setCheckable(True)
        b.setChecked(i == checked)
        if icon_name:
            b.setIcon(QIcon(icon(icon_name, TEXT if i == checked else MUTED)))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        lay.addWidget(b)
    box.setLayout(lay)
    box.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    return box


def combo(*items: str) -> QComboBox:
    c = QComboBox()
    c.addItems(items)
    return c


def field_row(title: str, widget: QWidget) -> QVBoxLayout:
    return column(label(title, "muted"), widget, spacing=5)


def section(title: str) -> QLabel:
    return label(title.upper(), "section")


# ---------------------------------------------------------------- photo grid

BADGE = {
    "no place": ("No place", "pin", WARN, WARN_SOFT),
    "no date": ("No date", "calendar", WARN, WARN_SOFT),
    "borrowed": ("Place borrowed", "pin", ACCENT_DARK, ACCENT_SOFT),
    "raw preview": ("Raw preview", "alert", WARN, WARN_SOFT),
}


def draw_photo(p: QPainter, photo: Photo, cell: QRect) -> None:
    """One cell: the photo fitted into a square, badges, selection and progress marks, name below."""
    img = QRect(cell.x(), cell.y(), cell.width(), cell.width())
    path = QPainterPath()
    path.addRoundedRect(QRectF(img), 8, 8)
    p.fillPath(path, QColor("#E6E9ED"))
    if photo.pix is None:
        photo.pix = to_pixmap(photo.pixels)
    pm = photo.pix.scaled(img.size() * 2, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                          Qt.TransformationMode.SmoothTransformation)
    pm = pm.copy((pm.width() - img.width() * 2) // 2, (pm.height() - img.height() * 2) // 2,
                 img.width() * 2, img.height() * 2)
    pm.setDevicePixelRatio(2)
    p.save()
    p.setClipPath(path)
    p.drawPixmap(img.topLeft(), pm)
    p.restore()
    if photo.state == "done":
        p.fillPath(path, QColor(255, 255, 255, 90))
    x = img.x() + 7
    for b in photo.badges:
        text, icon_name, fg, bg = BADGE[b]
        f = QFont(p.font())
        f.setPixelSize(11)
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        tw = p.fontMetrics().horizontalAdvance(text)
        r = QRect(x, img.bottom() - 27, tw + 30, 21)
        pill = QPainterPath()
        pill.addRoundedRect(QRectF(r), 10.5, 10.5)
        p.fillPath(pill, QColor(bg))
        p.drawPixmap(r.x() + 6, r.y() + 3, icon(icon_name, fg, 15))
        p.setPen(QColor(fg))
        p.drawText(r.adjusted(24, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, text)
        x = r.right() + 5
    if photo.selected:
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(ACCENT), 3))
        p.drawRoundedRect(QRectF(img).adjusted(1.5, 1.5, -1.5, -1.5), 8, 8)
        mark(p, QPoint(img.x() + 8, img.y() + 8), ACCENT, "check")
    if photo.state == "done":
        mark(p, QPoint(img.right() - 30, img.y() + 8), OK, "check")
    elif photo.state == "running":
        p.setPen(QPen(QColor(PANEL), 3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRect(img.right() - 30, img.y() + 8, 22, 22))
        pen = QPen(QColor(ACCENT), 3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawArc(QRect(img.right() - 30, img.y() + 8, 22, 22), 90 * 16, -250 * 16)
    f = QFont(p.font())
    f.setPixelSize(12)
    f.setWeight(QFont.Weight.Normal)
    p.setFont(f)
    p.setPen(QColor(MUTED))
    p.drawText(QRect(cell.x() + 2, img.bottom() + 5, cell.width(), 18), Qt.AlignmentFlag.AlignLeft, photo.name)


def mark(p: QPainter, at: QPoint, colour: str, icon_name: str) -> None:
    p.setPen(QPen(QColor(PANEL), 2))
    p.setBrush(QColor(colour))
    p.drawEllipse(QRect(at.x(), at.y(), 22, 22))
    p.drawPixmap(at.x() + 3, at.y() + 3, icon(icon_name, PANEL, 16))


class PhotoGrid(QWidget):
    """As many columns of at least CELL px as fit the width; cells grow to fill it."""

    CELL, NAME, GAP = 144, 26, 12

    def __init__(self, photos: list[Photo]):
        super().__init__()
        self.photos = photos
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def layout_for(self, width: int) -> tuple[int, int]:
        columns = max(1, (width + self.GAP) // (self.CELL + self.GAP))
        return columns, (width - (columns - 1) * self.GAP) // columns

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        columns, cell = self.layout_for(width)
        rows = (len(self.photos) + columns - 1) // columns
        return rows * (cell + self.NAME + self.GAP) - self.GAP

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(800, self.heightForWidth(800))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(self.CELL, self.CELL)

    def paintEvent(self, _):  # noqa: N802
        columns, cell = self.layout_for(self.width())
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        for i, photo in enumerate(self.photos):
            x = (i % columns) * (cell + self.GAP)
            y = (i // columns) * (cell + self.NAME + self.GAP)
            draw_photo(p, photo, QRect(x, y, cell, cell + self.NAME))
        p.end()


class SmallGrid(PhotoGrid):
    CELL, GAP = 104, 10


# ---------------------------------------------------------------- the window

@dataclass
class State:
    view: str = "grid"  # grid, folders, timeline, places, empty
    running: bool = False
    selected: int = 0
    place: str = ""  # the place picked in the Places view
    photo_place: tuple[str, str] = ("Pune, Maharashtra", "From GPS")  # the preview's place and where it came from


@dataclass
class Place:
    key: str
    name: str
    count: str
    note: str
    warn: str = ""


FOUND = [Place("pune", "Pune, Maharashtra", "22", "From GPS"),
         Place("khandala", "Khandala, Maharashtra", "6", "From GPS"),
         Place("lonavala", "Lonavala, Maharashtra", "37", "From GPS", "5 guessed")]
YOURS = [Place("goa", "Goa", "31", "Folder “Goa trip”"),
         Place("oldgoa", "Old Goa, Goa", "23", "Folder “Old Goa churches”"),
         Place("aaji", "Aaji's house, Pune", "9", "Photos you picked"),
         Place("sinhagad", "Sinhagad Fort", "", "Saved earlier")]
NO_PLACE = Place("none", "No place", "12", "Stamp has no place line")


class FrameTile(QFrame):
    """A small picture of a frame style, so the choice is seen rather than read."""

    def __init__(self, kind: str, title: str, checked: bool):
        super().__init__()
        self.kind, self.title, self.checked = kind, title, checked
        self.setFixedSize(72, 78)

    def paintEvent(self, _):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(3, 3, 66, 50)
        p.setPen(QPen(QColor(ACCENT if self.checked else BORDER), 2 if self.checked else 1))
        p.setBrush(QColor(ACCENT_SOFT if self.checked else PANEL))
        p.drawRoundedRect(box, 8, 8)
        photo = QRectF(16, 12, 40, 30)
        p.setPen(Qt.PenStyle.NoPen)
        if self.kind == "classic":
            p.setBrush(QColor("#30343A"))
            p.drawRect(photo.adjusted(-4, -4, 4, 4))
            p.setBrush(QColor("white"))
            p.drawRect(photo.adjusted(-2, -2, 2, 2))
        elif self.kind == "mat":
            p.setBrush(QColor("white"))
            p.setPen(QPen(QColor(LINE), 1))
            p.drawRect(photo.adjusted(-6, -6, 6, 6))
            p.setPen(Qt.PenStyle.NoPen)
        elif self.kind == "band":
            p.setBrush(QColor("white"))
            p.setPen(QPen(QColor(LINE), 1))
            p.drawRect(photo.adjusted(-3, -3, 3, 8))
            p.setPen(Qt.PenStyle.NoPen)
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
        f = QFont(p.font())
        f.setPixelSize(12)
        f.setWeight(QFont.Weight.DemiBold if self.checked else QFont.Weight.Normal)
        p.setFont(f)
        p.setPen(QColor(TEXT if self.checked else MUTED))
        p.drawText(QRect(0, 58, 72, 18), Qt.AlignmentFlag.AlignCenter, self.title)
        p.end()


class CornerPicker(QFrame):
    def __init__(self, corner: str):
        super().__init__()
        self.corner = corner
        self.setFixedSize(58, 36)

    def paintEvent(self, _):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(LINE), 1))
        p.setBrush(QColor(PANEL))
        p.drawRoundedRect(QRectF(0.5, 0.5, 57, 35), 7, 7)
        for c, (x, y) in {"tl": (6, 5), "tr": (40, 5), "bl": (6, 21), "br": (40, 21)}.items():
            on = c == self.corner
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(ACCENT if on else "#D5DAE0"))
            p.drawRoundedRect(QRectF(x, y, 12, 10), 2.5, 2.5)
        p.end()


PREVIEW_HEIGHT = 200


def preview_pixmap(photo: Photo, frame: str, width: int, place: str, close_up: bool = False) -> QPixmap:
    """The selected photo as it will come out; the close-up shows the stamp's corner at full output size."""
    lines = ("© RVM", place, "2 Nov 2024") if place else ("© RVM", "2 Nov 2024")
    out, _ = compose(photo.pixels, None, lines, StampStyle(), FrameStyle(kind=frame))
    if close_up:
        h, w = out.shape[:2]
        cw, ch = round(width * 1.6), round(width * 1.6 * 2 / 3)
        out = np.ascontiguousarray(out[h - ch:, w - cw:])
    pm = to_pixmap(out).scaled(QSize(width, PREVIEW_HEIGHT) * 2, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
    pm.setDevicePixelRatio(2)
    return pm


class Window(QWidget):
    def __init__(self, photos: list[Photo], state: State, size: QSize):
        super().__init__()
        self.setObjectName("root")
        self.photos, self.state = photos, state
        self.resize(size)
        outer = column(spacing=0)
        outer.addWidget(self.topbar())
        body = row(spacing=14, margins=(14, 14, 14, 14))
        body.addWidget(self.sources_panel())
        body.addWidget(self.photos_panel(), 1)
        body.addWidget(self.settings_panel())
        outer.addLayout(body, 1)
        outer.addWidget(self.bottombar())
        self.setLayout(outer)

    # top -----------------------------------------------------------------
    def topbar(self) -> QFrame:
        tabs = []
        for text, on in (("Photos", True), ("Videos  ·  coming later", False)):
            t = QToolButton()
            t.setObjectName("tab")
            t.setText(text)
            t.setCheckable(True)
            t.setChecked(on)
            t.setEnabled(on)
            tabs.append(t)
        preset = combo("Google Photos", "WhatsApp", "Print", "Archive")
        preset.setMinimumWidth(190)
        lay = row(label("Image & Video Tool", "app"), 28, *tabs, None, label("Preset", "muted"), preset, spacing=18,
                  margins=(20, 0, 16, 0))
        bar = boxed(lay, "topbar")
        bar.setFixedHeight(54)
        return bar

    # left ----------------------------------------------------------------
    def sources_panel(self) -> QFrame:
        lay = column(spacing=10, margins=(16, 16, 16, 16))
        lay.addWidget(section("Photos to process"))
        if self.state.view == "empty":
            lay.addWidget(label("Nothing added yet.", "muted"))
        else:
            for name, count in (("Diwali 2024", "86 photos"), ("Goa trip", "54 photos")):
                item = row(icon_label("folder", ACCENT), column(label(name), label(count, "small"), spacing=0),
                           None, icon_label("x", FAINT, 16), spacing=10, margins=(10, 8, 10, 8))
                lay.addWidget(boxed(item, "source"))
        lay.addWidget(button("Add a folder…", "plus"))
        lay.addWidget(button("Add photos…", "plus"))
        lay.addSpacing(14)
        lay.addWidget(section("Save to"))
        path = "D:\\Photos (processed)" if self.state.view != "empty" else "Chosen after adding photos"
        lay.addWidget(label(path, None if self.state.view != "empty" else "muted", wrap=True))
        lay.addWidget(button("Change…"), 0, Qt.AlignmentFlag.AlignLeft)
        lay.addStretch(1)
        hint = row(icon_label("shield", OK), label("Your original photos are never changed.", wrap=True),
                   spacing=10, margins=(12, 10, 12, 10))
        lay.addWidget(boxed(hint, "hint"))
        panel = boxed(lay)
        panel.setFixedWidth(246)
        if self.state.running:
            for b in panel.findChildren(QPushButton):
                b.setEnabled(False)
        return panel

    # centre --------------------------------------------------------------
    def photos_panel(self) -> QFrame:
        lay = column(spacing=12, margins=(18, 14, 18, 14))
        if self.state.view == "empty":
            lay.addWidget(self.drop_zone(), 1)
            return boxed(lay)
        view = {"grid": 0, "folders": 1, "timeline": 2, "places": 3}[self.state.view]
        lay.addLayout(row(segmented([("Grid", "grid"), ("Folders", "tree"), ("Timeline", "timeline"),
                                     ("Places", "pin")], view), None,
                          label(("140 photos", "2 folders, 140 photos", "140 photos, oldest first",
                                 "140 photos in 6 places")[view], "muted"), spacing=8))
        if self.state.view == "places":
            lay.addLayout(row(self.place_list(), self.vline(), self.place_detail(), spacing=16), 1)
            return boxed(lay)
        selected = sum(p.selected for p in self.photos) if view != 1 else 1
        if selected and not self.state.running:
            what = f"{selected} selected" if view != 1 else "Folder “Beach” selected"
            bar = row(label(what, "strong"), 10, button("Set place…", "pin"), button("Set date…", "calendar"),
                      button("Caption…", "caption"), None, self.link("Clear"), spacing=8, margins=(14, 8, 8, 8))
            lay.addWidget(boxed(bar, "selbar"))
        if self.state.view == "grid":
            lay.addWidget(self.scroll(PhotoGrid(self.photos)), 1)
        elif self.state.view == "folders":
            lay.addWidget(self.folder_tree(), 1)
            lay.addWidget(label("A place set on a folder goes on every photo inside it, unless a folder deeper down "
                                "or the photo itself has its own.", "small", wrap=True))
        else:
            lay.addWidget(self.scroll(self.timeline()), 1)
        return boxed(lay)

    def scroll(self, w: QWidget) -> QScrollArea:
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(w)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        return area

    def drop_zone(self) -> QFrame:
        lay = column(None, spacing=14, margins=(40, 40, 40, 40))
        big = QLabel()
        big.setPixmap(icon("drop", ACCENT, 54))
        lay.addWidget(big, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(label("Drop photos or folders here", "h1"), 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(label("Any photo from any camera or phone: JPEG, HEIC, PNG, raw and more.", "muted"), 0,
                      Qt.AlignmentFlag.AlignHCenter)
        lay.addSpacing(6)
        lay.addLayout(row(None, button("Choose folder…", "folder", "primary", "white"),
                          button("Choose photos…", "photos"), None, spacing=10))
        lay.addStretch(1)
        return boxed(lay, "drop")

    def folder_tree(self) -> QTreeWidget:
        t = QTreeWidget()
        t.setColumnCount(5)
        t.setHeaderLabels(["FOLDER", "PHOTOS", "PLACE ON THE STAMP", "SET BY", "DATES"])
        t.setIndentation(22)
        t.setRootIsDecorated(True)
        rows = [
            ("Diwali 2024", "86", "From each photo's GPS", "GPS", "1–3 Nov 2024", [
                ("Day 1 — Pune", "40", "From each photo's GPS", "GPS", "1 Nov 2024", []),
                ("Day 2 — Lonavala", "46", "From each photo's GPS", "GPS", "2–3 Nov 2024", []),
            ]),
            ("Goa trip", "54", "Goa", "This folder", "18–22 Dec 2024", [
                ("Beach", "31", "Goa", "Folder above", "18–20 Dec 2024", []),
                ("Old Goa churches", "23", "Old Goa, Goa", "This folder", "21–22 Dec 2024", []),
            ]),
        ]

        def add(parent, data):
            name, count, place, by, dates, kids = data
            it = QTreeWidgetItem([name, count, place, by, dates])
            it.setIcon(0, QIcon(icon("folder", ACCENT)))
            it.setIcon(2, QIcon(icon("pin", ACCENT if by == "This folder" else MUTED)))
            it.setForeground(3, QColor(ACCENT_DARK if by == "This folder" else MUTED))
            (parent.addChild(it) if isinstance(parent, QTreeWidgetItem) else t.addTopLevelItem(it))
            for k in kids:
                add(it, k)
            return it

        for r in rows:
            add(t, r)
        t.expandAll()
        t.setColumnWidth(0, 220)
        t.setColumnWidth(1, 70)
        t.setColumnWidth(2, 210)
        t.setColumnWidth(3, 110)
        t.topLevelItem(1).child(0).setSelected(True)
        return t

    def timeline(self) -> QWidget:
        w = QWidget()
        lay = column(spacing=10)
        groups = [
            Group("Saturday 2 November 2024", "9:14 – 9:52  ·  5 photos", None, self.photos[6:11]),
            Group("", "18:30 – 19:05  ·  6 photos", "Pune, Maharashtra", self.photos[0:6]),
            Group("Sunday 3 November 2024", "7:02 – 8:40  ·  6 photos", "Lonavala, Maharashtra", self.photos[11:17]),
        ]
        for g in groups:
            if g.title:
                lay.addSpacing(4)
                lay.addWidget(label(g.title, "h1"))
            place = (row(icon_label("pin", ACCENT, 16), label(g.place), spacing=4) if g.place
                     else row(icon_label("pin", WARN, 16), label("No place", "warn"), spacing=4))
            sel = QPushButton("Select group")
            sel.setObjectName("flat")
            lay.addLayout(row(label(g.detail, "muted"), 16, place, None, sel, spacing=8))
            lay.addWidget(PhotoGrid(g.photos))
        lay.addStretch(1)
        w.setLayout(lay)
        return w

    def vline(self) -> QFrame:
        f = QFrame()
        f.setObjectName("divider")
        f.setFixedWidth(1)
        return f

    def place_item(self, place: Place) -> QFrame:
        on = place.key == self.state.place
        missing = place is NO_PLACE
        sub_line = row(label(place.note, "small"), *([label("·", "small"), label(place.warn, "smallwarn")]
                                                      if place.warn else []), None, spacing=4)
        name = label(place.name, "strongwarn" if missing else ("strong" if on else None))
        lay = row(icon_label("pin", WARN if missing else (ACCENT if place.count else FAINT), 18),
                  column(name, sub_line, spacing=1), None, label(place.count, "warn" if missing else "muted"),
                  spacing=10, margins=(10, 7, 12, 7))
        return boxed(lay, "placeon" if on else "placeitem")

    def place_list(self) -> QWidget:
        add = button("Add", "plus", "flat", ACCENT)
        lay = column(section("Found in the photos"), *[self.place_item(p) for p in FOUND], 12,
                     row(section("Added by you"), None, add), *[self.place_item(p) for p in YOURS], 12,
                     section("Not set"), self.place_item(NO_PLACE), None, spacing=4)
        w = QWidget()
        w.setLayout(lay)
        w.setFixedWidth(250)
        return w

    def place_header(self, name: str, detail: str, missing: bool, *actions: QWidget) -> QVBoxLayout:
        return column(row(icon_label("pin", WARN if missing else ACCENT, 22), label(name, "h1"), None, *actions,
                          spacing=8),
                      label(detail, "muted", wrap=True), spacing=4)

    def place_detail(self) -> QWidget:
        key, photos = self.state.place, self.photos
        lay = column(spacing=12)
        selected = sum(p.selected for p in photos)
        if key == "none":
            lay.addLayout(self.place_header("No place", "These 12 photos have no GPS, and no place was set for "
                                                        "them. Their stamp has no place line.", True))
            if selected:
                bar = row(label(f"{selected} selected", "strong"), 8, button("Set place…", "pin"),
                          button("Set date…", "calendar"), None, self.link("Clear"), spacing=8, margins=(14, 8, 8, 8))
                lay.addWidget(boxed(bar, "selbar"))
            body = column(SmallGrid(photos[6:18]), 4,
                          row(icon_label("pin", MUTED, 16), label("Tip: you can also drag photos onto a place on "
                                                                  "the left.", "small"), None, spacing=6),
                          None, spacing=8)
        elif key == "lonavala":
            lay.addLayout(self.place_header("Lonavala, Maharashtra", "37 photos: 32 from GPS, 5 guessed.", False,
                                            button("Rename…", "edit")))
            guess = column(row(icon_label("alert", WARN, 18), label("Please check these", "strongwarn"), None,
                               button("Looks right", "check"), button("Set place…", "pin"), spacing=8),
                           label("They have no GPS. Each was taken within 2 hours of a photo here, so it borrows "
                                 "this place.", "small", wrap=True), spacing=6, margins=(14, 10, 10, 12))
            body = column(section("Guessed  ·  5 photos"), boxed(guess, "warnbox"), SmallGrid(photos[18:23]), 10,
                          section("From GPS  ·  32 photos"), SmallGrid(photos[23:36]), None, spacing=10)
        else:
            lay.addLayout(self.place_header("Goa", "31 photos. You set it on the folder “Goa trip”. Remove gives "
                                                   "these photos back their GPS place.", False,
                                            button("Rename…", "edit"), button("Remove", "undo")))
            body = column(SmallGrid(photos[:31]), None, spacing=8)
        inner = QWidget()
        inner.setLayout(body)
        lay.addWidget(self.scroll(inner), 1)
        w = QWidget()
        w.setLayout(lay)
        return w

    # right ---------------------------------------------------------------
    def settings_panel(self) -> QFrame:
        top = column(spacing=10, margins=(16, 16, 16, 6))
        lay = column(spacing=10, margins=(16, 10, 20, 16))
        if self.state.view != "empty":
            photo = self.photos[self.state.selected]
            close_up = self.state.view == "folders"
            top.addLayout(row(section("Preview"), None, segmented([("Whole photo", None), ("Close-up", None)],
                                                                  int(close_up))))
            pv = QLabel()
            pv.setFixedHeight(PREVIEW_HEIGHT)
            pv.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pv.setStyleSheet("background: #F4F5F7; border-radius: 6px;")
            place, source = self.state.photo_place
            pv.setPixmap(preview_pixmap(photo, "classic", 298, place, close_up))
            top.addWidget(pv)
            for icon_name, value, source, missing in (("pin", place or "No place", source, not place),
                                                      ("calendar", "2 Nov 2024, 9:14", "From the camera", False)):
                top.addLayout(row(icon_label(icon_name, WARN if missing else ACCENT, 18),
                                  column(label(value, "warn" if missing else None), label(source, "small"), spacing=0),
                                  None, self.link("Set" if missing else "Change"), spacing=10))
        if self.state.running:
            lock = row(icon_label("alert", MUTED, 16), label("Settings are locked until the photos are done.", "small",
                                                             wrap=True), spacing=8)
            lay.addLayout(lock)
        lay.addWidget(section("Stamp"))
        owner = QLineEdit("© RVM")
        lay.addLayout(field_row("Owner", owner))
        lay.addLayout(field_row("Place for all photos", combo("Auto (from GPS)", "Type one place…")))
        lines = row(*[label(t, "chip") for t in ("Owner", "Place", "Date")], None, self.link("Edit lines"), spacing=6)
        lay.addLayout(column(label("Lines", "muted"), lines, spacing=5))
        lay.addLayout(row(column(label("Corner", "muted"), CornerPicker("br"), spacing=5), 14,
                          column(label("Text colour", "muted"), combo("Auto"), spacing=5), spacing=0))
        lay.addSpacing(6)
        lay.addWidget(section("Frame"))
        lay.addLayout(row(*[FrameTile(k, t, k == "classic") for k, t in
                            (("none", "None"), ("classic", "Classic"), ("mat", "Mat"), ("band", "Band"))], spacing=4))
        lay.addSpacing(6)
        lay.addWidget(section("Size and quality"))
        lay.addLayout(row(column(label("Size", "muted"), combo("Original size"), spacing=5),
                          column(label("Quality", "muted"), combo("Auto"), spacing=5), spacing=10))
        lay.addWidget(label("Auto picks the smallest file that looks the same as the original.", "small", wrap=True))
        lay.addStretch(1)
        more = row(label("More settings"), None, icon_label("chev", MUTED, 16))
        lay.addLayout(more)
        inner = QWidget()
        inner.setLayout(lay)
        if self.state.running:
            for child in inner.findChildren(QWidget):
                if not isinstance(child, QLabel) or child.objectName() == "section":
                    child.setEnabled(False)
        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"background: {BORDER};")
        parts = [top, divider, self.scroll(inner)] if self.state.view != "empty" else [self.scroll(inner)]
        panel = boxed(column(*parts, spacing=0))
        panel.setFixedWidth(330)
        return panel

    def link(self, text: str) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("flat")
        return b

    # bottom --------------------------------------------------------------
    def bottombar(self) -> QFrame:
        if self.state.view == "empty":
            lay = row(label("Add photos to begin.", "muted"), None, self.start(False), margins=(20, 10, 16, 10))
        elif self.state.running:
            bar = QProgressBar()
            bar.setValue(62)
            bar.setTextVisible(False)
            bar.setFixedHeight(10)
            stop = button("Stop", "stop", colour=TEXT)
            lay = row(column(row(label("Processing  IMG_2101.JPG", "muted"), None,
                                 label("87 of 140  ·  about 4 min left", "muted")), bar, spacing=6), 20, stop,
                      spacing=12, margins=(20, 10, 16, 10))
        else:
            warn = row(icon_label("pin", WARN, 16), label("12 without place", "warn"), spacing=4)
            nodate = row(icon_label("calendar", WARN, 16), label("3 without date", "warn"), spacing=4)
            lay = row(label("140 photos", None), 6, warn, 6, nodate, 10, self.link("Show them"), None,
                      label("About 1.2 GB needed  ·  148 GB free", "muted"), 16, self.start(True), spacing=8,
                      margins=(20, 10, 16, 10))
        f = boxed(lay, "bottombar")
        f.setFixedHeight(68)
        return f

    def start(self, enabled: bool) -> QPushButton:
        b = button("Start", "play", "primary", "white")
        b.setEnabled(enabled)
        return b


# ---------------------------------------------------------------- dialogs

def dialog_frame(title: str, body: QVBoxLayout, buttons: list[QPushButton], width: int) -> QFrame:
    lay = column(*([label(title, "h1")] if title else []), body, 10, row(None, *buttons, spacing=10), spacing=14,
                 margins=(24, 22, 24, 20))
    f = boxed(lay)
    f.setObjectName("panel")
    f.setFixedWidth(width)
    f.adjustSize()
    return f


def set_place_dialog(count: int) -> QFrame:
    entry = QLineEdit()
    entry.setPlaceholderText("Type a new place, or pick one below")

    def choice(place: Place, on: bool) -> QFrame:
        r = row(icon_label("pin", ACCENT if on else MUTED, 16), label(place.name, "strong" if on else None), None,
                label(f"{place.count} photos" if place.count else place.note, "small"), spacing=8,
                margins=(10, 7, 10, 7))
        return boxed(r, "placeon" if on else "placeitem")

    body = column(label(f"It goes on the stamp of the {count} selected photos.", "muted", wrap=True), entry, 6,
                  section("Added by you"), *[choice(p, p.key == "aaji") for p in YOURS], 8,
                  section("Found in the photos"), *[choice(p, False) for p in FOUND], spacing=4)
    return dialog_frame(f"Set place for {count} photos", body,
                        [button("Cancel"), button("Set place", None, "primary")], 460)


def done_dialog() -> QFrame:
    tick = QLabel()
    tick.setFixedSize(56, 56)
    tick.setAlignment(Qt.AlignmentFlag.AlignCenter)
    tick.setStyleSheet(f"background: {OK_SOFT}; border-radius: 28px;")
    tick.setPixmap(icon("check", OK, 30))
    stats = QGridLayout()
    stats.setHorizontalSpacing(24)
    stats.setVerticalSpacing(10)
    for i, (k, v) in enumerate((("Processed", "137 photos"), ("Copied unchanged", "3 files (videos)"),
                                ("Space", "2.31 GB  →  1.06 GB, 54% smaller"), ("Time", "11 min"))):
        stats.addWidget(label(k, "muted"), i, 0)
        stats.addWidget(label(v), i, 1)
    note = row(icon_label("alert", WARN, 16), label("2 photos need a look: their date could not be read.", "warn",
                                                    wrap=True), spacing=8, margins=(12, 10, 12, 10))
    note_box = boxed(note, "plain")
    note_box.setStyleSheet(f"#plain {{ background: {WARN_SOFT}; border-radius: 8px; }}")
    body = column(row(tick, column(label("All done", "h1"),
                                   label("Saved to D:\\Photos (processed)", "muted"), spacing=2),
                      None, spacing=14), stats, note_box, spacing=16)
    return dialog_frame("", body, [button("Open report", "report"), button("Show the 2 photos"),
                                   button("Open folder", "open", "primary", "white")], 520)


# ---------------------------------------------------------------- rendering

def grab(w: QWidget) -> QPixmap:
    w.ensurePolished()
    w.adjustSize() if not w.testAttribute(Qt.WidgetAttribute.WA_Resized) else None
    w.show()
    QApplication.processEvents()
    return w.grab()


def with_dialog(base: QPixmap, dialog: QFrame) -> QPixmap:
    out = QPixmap(base)
    p = QPainter(out)
    p.fillRect(out.rect(), QColor(20, 24, 30, 110))
    d = grab(dialog)
    x, y = (base.width() - d.width()) // 2, (base.height() - d.height()) // 2 - 30
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    for i in range(14, 0, -2):
        p.setBrush(QColor(0, 0, 0, 7))
        p.drawRoundedRect(QRectF(x - i, y - i + 8, d.width() + 2 * i, d.height() + 2 * i), 10 + i, 10 + i)
    p.drawPixmap(x, y, d)
    p.end()
    return out


def render(photos: list[Photo], size: QSize, suffix: str = "", only: tuple[str, ...] = ()) -> None:
    def fresh() -> list[Photo]:
        for p in photos:
            p.selected, p.state, p.badges = False, "", ()
        return photos

    def shot(name: str, state: State, ps: list[Photo]) -> QPixmap:
        w = Window(ps, state, size)
        pm = grab(w)
        if not only or name in only:
            pm.save(str(OUT / f"{name}{suffix}.png"))
        w.close()
        return pm

    shot("1-start", State(view="empty"), fresh())

    ps = fresh()
    for i in (3, 10, 17):
        ps[i].badges = ("no place",)
    ps[7].badges = ("no date",)
    ps[13].badges = ("borrowed",)
    ps[21].badges = ("raw preview",)
    ps[1].selected = True
    grid = shot("2-grid", State(view="grid", selected=1), ps)
    shot("3-folders", State(view="folders", selected=1), ps)

    ps = fresh()
    for p in ps[6:11]:
        p.badges, p.selected = ("no place",), True
    ps[6].badges = ("no place",)
    timeline = shot("4-timeline", State(view="timeline", selected=6), ps)
    if not only:
        with_dialog(timeline, set_place_dialog(5)).save(str(OUT / f"5-set-place{suffix}.png"))

    ps = fresh()
    for i in (6, 8, 9, 13):
        ps[i].selected = True
    shot("8-places-no-place", State(view="places", place="none", selected=6, photo_place=("", "No GPS in this photo")),
         ps)
    ps = fresh()
    shot("9-places-guessed", State(view="places", place="lonavala", selected=18,
                                   photo_place=("Lonavala, Maharashtra", "Guessed from a nearby photo")), ps)
    shot("10-places-yours", State(view="places", place="goa", selected=2,
                                  photo_place=("Goa", "You set it on its folder")), ps)

    ps = fresh()
    for p in ps[:9]:
        p.state = "done"
    for p in ps[9:12]:
        p.state = "running"
    shot("6-running", State(view="grid", running=True, selected=9), ps)
    if only:
        return
    for p in ps:
        p.state = "done"
    finished = Window(ps, State(view="grid", selected=0), size)
    with_dialog(grab(finished), done_dialog()).save(str(OUT / f"7-done{suffix}.png"))
    finished.close()


def main() -> None:
    ARROW.parent.mkdir(parents=True, exist_ok=True)
    ARROW.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#5B6470" '
                     'stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg>')
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)
    if not any(PHOTOS.glob("*.png")):
        make_photos()
    photos = sample_photos()
    render(photos, QSize(1440, 900))
    render(photos, QSize(1366, 768), "-1366x768", only=("2-grid", "6-running", "8-places-no-place"))
    del app


if __name__ == "__main__":
    main()
