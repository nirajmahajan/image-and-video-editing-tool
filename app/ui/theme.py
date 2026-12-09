"""The look of the app: its name, colours, style sheet and line icons."""

from __future__ import annotations

from functools import cache
from pathlib import Path

import numpy as np
from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

APP_TITLE = "Image & Video Tool"
ASSETS = Path(__file__).resolve().parent / "assets"
ARROW = ASSETS / "chevron-down.svg"
ARROW_UP = ASSETS / "chevron-up.svg"
APP_ICON = ASSETS / "app-icon.svg"
APP_ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)

BG, PANEL, BORDER, LINE = "#F2F3F5", "#FFFFFF", "#DFE3E8", "#C9CFD6"
TEXT, MUTED, FAINT = "#1A1D21", "#5B6470", "#8A929C"
ACCENT, ACCENT_DARK, ACCENT_SOFT = "#1F5FD6", "#1A50B5", "#E7EEFC"
WARN, WARN_SOFT, OK, OK_SOFT = "#8A5300", "#FFF1D1", "#17783F", "#DDF3E5"
FAIL, FAIL_SOFT = "#B42318", "#FDE8E7"

QSS = f"""
* {{ font-size: 14px; color: {TEXT}; }}
#root {{ background: {BG}; }}
#topbar {{ background: {PANEL}; border-bottom: 1px solid {BORDER}; }}
#bottombar {{ background: {PANEL}; border-top: 1px solid {BORDER}; }}
#updatebar {{ background: {ACCENT_SOFT}; border-bottom: 1px solid {BORDER}; }}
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
#selhint {{ background: {BG}; border-radius: 10px; }}
#strong {{ font-weight: 600; }}
#strongwarn {{ font-weight: 600; color: {WARN}; }}
#smallwarn {{ color: {WARN}; font-size: 12px; }}
#smalledit {{ color: {ACCENT_DARK}; font-size: 12px; }}
#edit {{ color: {ACCENT_DARK}; }}
#placeitem {{ background: transparent; border-radius: 8px; }}
#placeon {{ background: {ACCENT_SOFT}; border-radius: 8px; }}
#placedrop {{ background: {ACCENT_SOFT}; border: 1px dashed {ACCENT}; border-radius: 8px; }}
#h1warn {{ font-size: 17px; font-weight: 600; color: {WARN}; }}
#warnbox {{ background: {WARN_SOFT}; border-radius: 10px; }}
#divider {{ background: {BORDER}; }}
#lineitem {{ background: #F7F8FA; border: 1px solid {BORDER}; border-radius: 8px; }}
#chipbox {{ background: {ACCENT_SOFT}; border-radius: 6px; }}
#chiptext {{ color: {ACCENT_DARK}; font-size: 13px; }}
QLineEdit#chipedit {{ border-radius: 6px; padding: 3px 6px; min-height: 18px; font-size: 13px; }}
QToolButton#addpart {{ border: 1px dashed {LINE}; border-radius: 6px; padding: 3px 8px; color: {ACCENT};
    background: {PANEL}; }}
QToolButton#addpart::menu-indicator {{ image: none; width: 0; }}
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
QToolButton#icon {{ border: none; background: transparent; padding: 3px; border-radius: 6px; }}
QToolButton#icon:hover {{ background: #EEF0F3; }}
QPushButton#more {{ border: none; background: transparent; color: {TEXT}; padding: 6px 0; text-align: left; }}
QPushButton#more:hover {{ color: {ACCENT}; }}
QPushButton#more:disabled {{ color: {FAINT}; }}
QComboBox, QLineEdit {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 8px; padding: 6px 10px;
    min-height: 22px; }}
QComboBox::drop-down {{ border: none; width: 28px; }}
QComboBox::down-arrow {{ image: url("{ARROW.as_posix()}"); width: 14px; height: 14px; }}
QListWidget#choices {{ border: none; background: transparent; outline: none; }}
QListWidget#choices::item {{ border-radius: 8px; }}
QListWidget#choices::item:hover {{ background: #F4F6F8; }}
QListWidget#choices::item:selected {{ background: {ACCENT_SOFT}; }}
QListWidget#places {{ border: none; background: transparent; outline: none; }}
QListWidget#places::item {{ border-radius: 8px; }}
QListWidget#places::item:selected, QListWidget#places::item:hover {{ background: transparent; }}
#placeitem:hover {{ background: #F4F6F8; }}
QSpinBox, QDateTimeEdit {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 8px; padding: 5px 8px;
    min-height: 22px; }}
QDateTimeEdit::drop-down {{ border: none; width: 28px; }}
QDateTimeEdit::down-arrow {{ image: url("{ARROW.as_posix()}"); width: 14px; height: 14px; }}
QSpinBox {{ padding-right: 26px; }}
QSpinBox::up-button, QSpinBox::down-button {{ subcontrol-origin: border; border: none; width: 22px;
    background: transparent; }}
QSpinBox::up-button {{ subcontrol-position: top right; margin: 4px 4px 0 0; }}
QSpinBox::down-button {{ subcontrol-position: bottom right; margin: 0 4px 4px 0; }}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{ background: #EEF0F3; border-radius: 4px; }}
QSpinBox::up-arrow {{ image: url("{ARROW_UP.as_posix()}"); width: 11px; height: 11px; }}
QSpinBox::down-arrow {{ image: url("{ARROW.as_posix()}"); width: 11px; height: 11px; }}
QCalendarWidget QToolButton {{ border: none; background: transparent; color: {TEXT}; padding: 4px 8px;
    border-radius: 6px; font-weight: 600; }}
QCalendarWidget QToolButton:hover {{ background: #EEF0F3; }}
QCalendarWidget QAbstractItemView {{ selection-background-color: {ACCENT}; selection-color: white; outline: none; }}
#qt_calendar_navigationbar {{ background: {PANEL}; border-bottom: 1px solid {BORDER}; }}
QPushButton#warnlink {{ border: none; background: transparent; color: {WARN}; padding: 4px 4px; }}
QPushButton#warnlink:hover {{ text-decoration: underline; }}
QMenu {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; padding: 4px; }}
QMenu::item {{ padding: 7px 18px; border-radius: 6px; }}
QMenu::item:selected {{ background: {ACCENT_SOFT}; color: {TEXT}; }}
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
    "more": '<circle cx="5.5" cy="12" r="1.2" fill="currentColor"/><circle cx="12" cy="12" r="1.2" '
            'fill="currentColor"/><circle cx="18.5" cy="12" r="1.2" fill="currentColor"/>',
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
    "chev-left": '<path d="M15 6l-6 6 6 6"/>',
    "up": '<path d="M12 19V5M6 11l6-6 6 6"/>',
    "down": '<path d="M12 5v14M6 13l6 6 6-6"/>',
    "trash": '<path d="M5 7h14M10 7V4.5h4V7M7 7l1 13h8l1-13"/>',
    "drop": '<path d="M12 4v11M7.5 10.5L12 15l4.5-4.5"/><path d="M4 15.5V18a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2.5"/>',
    "edit": '<path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>',
    "video": '<rect x="3" y="6" width="12.5" height="12" rx="2.5"/><path d="M15.5 10.5l5.5-3.2v9.4l-5.5-3.2z"/>',
    "crop": '<path d="M6.5 3v12.5a2 2 0 0 0 2 2H21M3 6.5h12.5a2 2 0 0 1 2 2V21"/>',
    "undo": '<path d="M9 14L4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>',
}


@cache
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


def app_icon_image(size: int) -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(str(APP_ICON)).render(p)
    p.end()
    return img


def app_icon() -> QIcon:
    """Drawn at each size window and task bars use, so none is a blurred scale of another."""
    out = QIcon()
    for size in APP_ICON_SIZES:
        out.addPixmap(QPixmap.fromImage(app_icon_image(size)))
    return out


def to_qimage(a: np.ndarray) -> QImage:
    """A QImage holding its own copy of 8-bit RGB pixels."""
    a = np.ascontiguousarray(a)
    h, w = a.shape[:2]
    return QImage(a.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
