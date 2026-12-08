from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QCursor, QImage, QMouseEvent
from PySide6.QtWidgets import QApplication

from app.ui.canvas import PhotoCanvas, Section, paths_from_mime, photos_mime
from app.ui.theme import ACCENT, FAIL, WARN_SOFT

NONE = Qt.KeyboardModifier.NoModifier
CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


def photos(n: int, folder: str = "/p") -> tuple[Path, ...]:
    return tuple(Path(folder) / f"IMG_{i:05}.jpg" for i in range(n))


@pytest.fixture
def make(qapp):
    made = []

    def build(sections, size=(900, 700)) -> PhotoCanvas:
        c = PhotoCanvas()
        c.resize(*size)
        c.show()
        c.set_sections(sections)
        made.append(c)
        return c

    yield build
    for c in made:
        c.close()


def at(c: PhotoCanvas, photo: Path) -> QPoint:
    return c.cell_rect(photo).center() - QPoint(0, c.verticalScrollBar().value())


def mouse(c: PhotoCanvas, kind: QEvent.Type, pos: QPoint, mods=NONE) -> None:
    held = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton
    event = QMouseEvent(kind, QPointF(pos), QPointF(c.viewport().mapToGlobal(pos)), Qt.MouseButton.LeftButton,
                        held, mods)
    QApplication.sendEvent(c.viewport(), event)


def click(c: PhotoCanvas, pos: QPoint, mods=NONE) -> None:
    mouse(c, QEvent.Type.MouseButtonPress, pos, mods)
    mouse(c, QEvent.Type.MouseButtonRelease, pos, mods)


def point(c: PhotoCanvas, pos: QPoint) -> None:
    """Moves the pointer with no button held."""
    QApplication.sendEvent(c.viewport(), QMouseEvent(QEvent.Type.MouseMove, QPointF(pos),
                                                     QPointF(c.viewport().mapToGlobal(pos)), Qt.MouseButton.NoButton,
                                                     Qt.MouseButton.NoButton, NONE))


def leave(c: PhotoCanvas, to: QPoint) -> None:
    """The pointer leaves the photos for `to`, in the canvas's own coordinates."""
    QCursor.setPos(c.mapToGlobal(to))
    QApplication.sendEvent(c.viewport(), QEvent(QEvent.Type.Leave))


def test_click_then_point_shows_the_run_and_a_second_click_takes_it(make):
    ps = photos(30)
    c = make([Section("", "", ps)])
    click(c, at(c, ps[3]))
    point(c, at(c, ps[12]))
    assert c.selected() == [ps[3]] and c.run_size() == 10
    ratio = c.viewport().devicePixelRatioF()
    count = c.cell_rect(ps[12]).topRight() + QPoint(-11, 19)  # the count's pill, on the photo pointed at
    image = c.viewport().grab().toImage()
    assert close_to(image.pixelColor(round(count.x() * ratio), round(count.y() * ratio)), ACCENT, 10)
    point(c, at(c, ps[1]))  # backwards as well
    assert c.run_size() == 3
    gap = c.cell_rect(ps[1]).topRight() + QPoint(c.GAP // 2, 20)
    point(c, gap)
    assert c.run_size() == 3  # between photos the run stays
    click(c, at(c, ps[1]))
    assert c.selected() == list(ps[1:4]) and c.current() == ps[1] and c.run_size() == 0
    point(c, at(c, ps[9]))
    assert c.run_size() == 0  # the run was taken: pointing shows nothing until the next click
    click(c, at(c, ps[9]))
    assert c.selected() == [ps[9]]
    click(c, at(c, ps[9]))  # a second click on the same photo keeps it alone
    point(c, at(c, ps[15]))
    assert c.selected() == [ps[9]] and c.run_size() == 0


def test_a_run_follows_the_wheel_and_ends_when_the_pointer_leaves(make):
    ps = photos(300)
    c = make([Section("", "", ps)])
    click(c, at(c, ps[0]))
    spot = at(c, ps[5])
    point(c, spot)
    c.verticalScrollBar().setValue(c.cell_rect(ps[200]).y())
    under = c._photo_at(spot + QPoint(0, c.verticalScrollBar().value()))
    assert under is not None and c.run_size() == ps.index(under) + 1
    leave(c, QPoint(c.width() - 3, 40))  # onto the scroll bar
    assert c.run_size() == ps.index(under) + 1
    point(c, at(c, under))
    leave(c, QPoint(-40, -40))
    assert c.run_size() == 0
    click(c, at(c, under))
    assert c.selected() == [under]


def test_ctrl_shift_circle_and_escape_end_a_run(make):
    ps = photos(20)
    c = make([Section("", "", ps)])
    for end in (lambda: click(c, at(c, ps[8]), CTRL), lambda: click(c, circle(c, ps[8])),
                lambda: c.clear_selection()):
        click(c, at(c, ps[2]))
        point(c, at(c, ps[6]))
        end()
        assert c.run_size() == 0
        point(c, at(c, ps[10]))
        assert c.run_size() == 0


def test_dragging_from_the_last_click_carries_the_run(make, monkeypatch):
    ps = photos(12)
    c = make([Section("", "", ps)])
    dragged = []
    monkeypatch.setattr(c, "start_drag", dragged.append)
    click(c, at(c, ps[2]))
    point(c, at(c, ps[5]))
    mouse(c, QEvent.Type.MouseButtonPress, at(c, ps[5]))
    mouse(c, QEvent.Type.MouseMove, at(c, ps[5]) + QPoint(30, 30))
    mouse(c, QEvent.Type.MouseButtonRelease, at(c, ps[5]) + QPoint(30, 30))
    assert dragged == [list(ps[2:6])] and c.run_size() == 0


def test_click_ctrl_shift_selection(make):
    ps = photos(30)
    c = make([Section("", "", ps)])
    changes, currents = [], []
    c.selection_changed.connect(changes.append)
    c.current_changed.connect(currents.append)
    click(c, at(c, ps[2]))
    assert c.selected() == [ps[2]] and currents == [ps[2]]
    click(c, at(c, ps[5]), CTRL)
    assert c.selected() == [ps[2], ps[5]]
    click(c, at(c, ps[2]), CTRL)
    assert c.selected() == [ps[5]]
    click(c, at(c, ps[8]), SHIFT)
    assert c.selected() == list(ps[2:9])
    click(c, at(c, ps[9]))
    assert c.selected() == [ps[9]] and changes[-1] == [ps[9]] and c.current() == ps[9]


def test_click_on_a_selected_photo_keeps_the_group_until_release(make):
    ps = photos(10)
    c = make([Section("", "", ps)])
    c.select(ps[:4])
    mouse(c, QEvent.Type.MouseButtonPress, at(c, ps[1]))
    assert c.selected() == list(ps[:4])
    mouse(c, QEvent.Type.MouseButtonRelease, at(c, ps[1]))
    assert c.selected() == [ps[1]]


def test_rubber_band_selects_crossed_cells(make):
    ps = photos(30)
    c = make([Section("", "", ps)])
    c.select([ps[20]])
    first = c.cell_rect(ps[0])
    start = QPoint(first.right() + c.GAP // 2, first.center().y())  # the gap between two columns
    cols = sum(1 for p in ps if c.cell_rect(p).y() == 0)
    end = at(c, ps[cols + 2])
    mouse(c, QEvent.Type.MouseButtonPress, start)
    assert c.selected() == []
    mouse(c, QEvent.Type.MouseMove, end)
    mouse(c, QEvent.Type.MouseButtonRelease, end)
    assert c.selected() == [ps[1], ps[2], ps[cols + 1], ps[cols + 2]]


def test_select_group_link_and_select_all(make):
    a, b = photos(5, "/a"), photos(7, "/b")
    c = make([Section("Saturday", "9:14 – 9:52  ·  5 photos", a, place="Pune", selectable_header=True),
              Section("", "18:30 – 19:05  ·  7 photos", b, place_missing=True, selectable_header=True)])
    link = c.section_link_rect(1)
    assert link is not None
    click(c, link.center() - QPoint(0, c.verticalScrollBar().value()))
    assert c.selected() == list(b)
    c.setFocus()
    from PySide6.QtTest import QTest

    QTest.keyClick(c, Qt.Key.Key_A, CTRL)
    assert c.selected() == [*a, *b]
    QTest.keyClick(c, Qt.Key.Key_Escape)
    assert c.selected() == []


def test_only_visible_thumbnails_requested(make):
    ps = photos(10_000)
    asked: list[list[Path]] = []
    c = PhotoCanvas()
    c.thumbs_wanted.connect(asked.append)
    c.resize(1440, 900)
    c.show()
    c.set_sections([Section("", "", ps)])
    rows_per_screen = 900 // (c.cell_rect(ps[0]).height() + c.GAP) + 2
    cols = sum(1 for p in ps[:50] if c.cell_rect(p).y() == 0)
    per_screen = rows_per_screen * cols
    assert 0 < sum(map(len, asked)) <= 3 * per_screen
    assert asked[0][0] == ps[0]
    asked.clear()
    c.verticalScrollBar().setValue(c.cell_rect(ps[5000]).y())
    assert asked and asked[0][0] == ps[5000 - 5000 % cols]
    assert sum(map(len, asked)) <= 3 * per_screen
    c.close()


def test_thumbnail_cache_is_bounded_and_refetched(make):
    ps = photos(PhotoCanvas.CACHED + 50)
    c = make([Section("", "", ps)])
    image = QImage(32, 24, QImage.Format.Format_RGB888)
    image.fill(QColor("red"))
    c._asked.update(ps)
    for p in ps:
        c.set_thumbnail(p, image)
    assert len(c._thumbs) == PhotoCanvas.CACHED and ps[0] not in c._thumbs
    asked: list[list[Path]] = []
    c.thumbs_wanted.connect(asked.append)
    c.verticalScrollBar().setValue(1)
    c.verticalScrollBar().setValue(0)
    assert ps[0] in asked[-1]


def test_resize_keeps_first_visible_photo(make):
    ps = photos(2000)
    c = make([Section("", "", ps)], size=(1100, 700))
    c.verticalScrollBar().setValue(30_000)
    first = c.first_visible()
    assert first is not None and first != ps[0]
    offset = c.verticalScrollBar().value() - c.cell_rect(first).y()
    c.resize(760, 700)
    QApplication.processEvents()
    assert c.verticalScrollBar().value() - c.cell_rect(first).y() == offset  # still in the top row


def test_drag_carries_paths(make, monkeypatch):
    ps = photos(10)
    c = make([Section("", "", ps)])
    dragged = []
    monkeypatch.setattr(c, "start_drag", dragged.append)
    c.select([ps[4], ps[1], ps[6]])
    start = at(c, ps[4])
    mouse(c, QEvent.Type.MouseButtonPress, start)
    mouse(c, QEvent.Type.MouseMove, start + QPoint(30, 30))
    mouse(c, QEvent.Type.MouseButtonRelease, start + QPoint(30, 30))
    assert dragged == [[ps[1], ps[4], ps[6]]]
    assert c.selected() == [ps[1], ps[4], ps[6]]
    odd = [Path("/photos/पुणे trip/IMG 1.jpg"), Path("/photos/aé/b.jpg")]
    assert paths_from_mime(photos_mime(odd)) == odd


def close_to(pixel: QColor, colour: str, tolerance: int = 40) -> bool:
    want = QColor(colour)
    return max(abs(pixel.red() - want.red()), abs(pixel.green() - want.green()),
               abs(pixel.blue() - want.blue())) <= tolerance


def test_states_and_badges_paint(make):
    ps = photos(4)
    c = make([Section("", "", ps)])
    red = QImage(40, 30, QImage.Format.Format_RGB888)
    red.fill(QColor("#C02020"))
    c.set_thumbnail(ps[3], red)
    c.select([ps[0]])
    c.set_badges({ps[1]: ("no place",)})
    c.set_states({ps[2]: "failed"})
    shot = c.viewport().grab().toImage()
    ratio = shot.devicePixelRatio()

    def pixel(x: float, y: float) -> QColor:
        return shot.pixelColor(round(x * ratio), round(y * ratio))

    r0, r1, r2, r3 = (c.cell_rect(p) for p in ps)
    assert close_to(pixel(r0.x() + 1.5, r0.y() + r0.width() / 2), ACCENT)
    assert close_to(pixel(r1.x() + 9, r1.y() + r1.width() - 18), WARN_SOFT, 12)
    assert close_to(pixel(r2.x() + r2.width() - 19, r2.y() + 12), FAIL)
    assert close_to(pixel(r3.center().x(), r3.y() + r3.width() / 2), "#C02020", 12)


def circle(c: PhotoCanvas, photo: Path) -> QPoint:
    return c.circle_rect(photo).center() - QPoint(0, c.verticalScrollBar().value())


def test_circle_click_adds_or_removes_one_photo(make):
    ps = photos(10)
    c = make([Section("", "", ps)])
    click(c, at(c, ps[0]))
    click(c, circle(c, ps[3]))
    assert c.selected() == [ps[0], ps[3]] and c.current() == ps[3]
    click(c, circle(c, ps[0]))
    assert c.selected() == [ps[3]]
    click(c, circle(c, ps[7]), SHIFT)  # from the last circle pressed
    assert c.selected() == list(ps[:8])


def test_drag_from_a_circle_selects_the_run_it_crosses(make, monkeypatch):
    ps = photos(40)
    c = make([Section("Saturday", "9:14", ps[:12], selectable_header=True),
              Section("Sunday", "8:02", ps[12:], selectable_header=True)], size=(900, 1300))
    dragged = []
    monkeypatch.setattr(c, "start_drag", dragged.append)
    c.select([ps[0]])
    mouse(c, QEvent.Type.MouseButtonPress, circle(c, ps[5]))
    mouse(c, QEvent.Type.MouseMove, at(c, ps[15]))  # into the next group
    assert c.selected() == [ps[0], *ps[5:16]]
    mouse(c, QEvent.Type.MouseMove, at(c, ps[8]))
    assert c.selected() == [ps[0], *ps[5:9]]
    gap = c.cell_rect(ps[8]).topRight() + QPoint(c.GAP // 2, 20 - c.verticalScrollBar().value())
    mouse(c, QEvent.Type.MouseMove, gap)
    mouse(c, QEvent.Type.MouseButtonRelease, gap)
    assert c.selected() == [ps[0], *ps[5:9]] and dragged == []
    click(c, at(c, ps[11]), SHIFT)  # the circle press set the anchor
    assert c.selected() == list(ps[5:12])


def test_drag_from_a_selected_circle_lets_the_run_go(make):
    ps = photos(12)
    c = make([Section("", "", ps)])
    c.select(ps)
    mouse(c, QEvent.Type.MouseButtonPress, circle(c, ps[6]))
    mouse(c, QEvent.Type.MouseMove, at(c, ps[3]))
    mouse(c, QEvent.Type.MouseButtonRelease, at(c, ps[3]))
    assert c.selected() == [*ps[:3], *ps[7:]]


def test_circle_drag_held_below_the_view_scrolls_and_keeps_selecting(make):
    ps = photos(300)
    c = make([Section("", "", ps)])
    mouse(c, QEvent.Type.MouseButtonPress, circle(c, ps[0]))
    below = QPoint(at(c, ps[0]).x(), c.viewport().height() + 30)
    mouse(c, QEvent.Type.MouseMove, below)
    for _ in range(20):
        c._autoscroll()
    top = c.verticalScrollBar().value()
    assert top > 0
    last = c.selected()[-1]
    assert c.selected() == list(ps[: ps.index(last) + 1])
    assert c.cell_rect(last).bottom() > top + c.viewport().height() - c.cell_rect(last).height()
    mouse(c, QEvent.Type.MouseButtonRelease, below)
    c._autoscroll()
    assert c.verticalScrollBar().value() == top


def test_hover_shows_the_circle(make):
    ps = photos(4)
    c = make([Section("", "", ps)])
    spot = c.circle_rect(ps[1]).topLeft() + QPoint(19, 19)
    ratio = c.viewport().devicePixelRatioF()

    def shade() -> QColor:
        return c.viewport().grab().toImage().pixelColor(round(spot.x() * ratio), round(spot.y() * ratio))

    before = shade()
    move = QMouseEvent(QEvent.Type.MouseMove, QPointF(at(c, ps[1])), QPointF(c.viewport().mapToGlobal(at(c, ps[1]))),
                       Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, NONE)
    QApplication.sendEvent(c.viewport(), move)
    assert shade().lightness() < before.lightness() - 30
    QApplication.sendEvent(c.viewport(), QEvent(QEvent.Type.Leave))
    assert shade() == before
