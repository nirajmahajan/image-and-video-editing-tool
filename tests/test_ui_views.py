from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PySide6.QtCore import QDateTime, QPoint, Qt
from PySide6.QtTest import QTest

from app.core.dates import CaptureDate
from app.core.places import PlaceSource
from app.ui.dialogs import SetDateDialog, SetPlaceDialog
from app.ui.places import NO_PLACE
from app.ui.views import ALL_DEVICES, FOLDERS, GRID, PLACES, TIMELINE
from app.workspace.groups import PlaceGroup, PlaceGroups
from tests.conftest import settled, wait_until
from tests.test_plan import tree
from tests.test_ui_canvas import click

ROLE = Qt.ItemDataRole.UserRole
IST = timezone(timedelta(hours=5, minutes=30))


@pytest.fixture
def root(tmp_path, fixtures_dir) -> Path:
    return tree(tmp_path, fixtures_dir, {
        "trip/pune.jpg": "metadata/gps_city.jpg", "trip/day2/near.jpg": "formats/small.jpg",
        "trip/day2/sea.jpg": "metadata/gps_ocean.jpg", "home/plain.png": "formats/small.png"})


@pytest.fixture
def loaded(window, root):
    window.add_inputs([root])
    wait_until(lambda: settled(window))
    return window


def after(window, action) -> None:
    """Runs `action` and waits for the snapshot that includes its change."""
    before = window.snap.version
    action()
    wait_until(lambda: window.snap.version > before and window.worker._ran == window.worker.submitted)


def info(window, name: str):
    return next(p for p in window.snap.photos if p.src.name == name)


def place(window, name: str) -> tuple[str, PlaceSource] | None:
    p = info(window, name).place
    return (p.text, p.source) if p else None


def answers(panel, hook: str, *replies):
    """Replaces one of the panel's dialogs with canned replies; returns the arguments each call got."""
    asked, queue = [], list(replies)
    setattr(panel, hook, lambda *args: (asked.append(args), queue.pop(0))[1])
    return asked


def choose_folder(panel, folder: Path) -> None:
    items, todo = [], [panel.tree.invisibleRootItem()]
    while todo:
        it = todo.pop()
        for i in range(it.childCount()):
            items.append(it.child(i))
            todo.append(it.child(i))
    panel.tree.setCurrentItem(next(it for it in items if it.data(0, ROLE) == folder))


def test_set_place_on_selection(loaded, root):
    panel = loaded.photos
    near, plain = root / "trip/day2/near.jpg", root / "home/plain.png"
    panel.grid.select([near, plain])
    assert panel.sel_label.text() == "2 selected" and panel.selbar.currentWidget() is panel.actionbar
    asked = answers(panel, "place_answer", ("set", "  Old   Goa "))
    after(loaded, panel.ask_place)
    assert asked == [("Set place for 2 photos", "It goes on the stamp of the 2 selected photos.", False)]
    assert place(loaded, "near.jpg") == place(loaded, "plain.png") == ("Old Goa", PlaceSource.PHOTO)
    assert place(loaded, "pune.jpg")[1] is PlaceSource.AUTO
    assert "Old Goa" in [g.text for g in loaded.snap.places.yours]
    panel.set_running(True)
    assert panel.selbar.isHidden()


def test_selection_bar_keeps_its_place_when_nothing_is_selected(loaded, root):
    loaded.show()
    panel = loaded.photos
    panel.grid.select([root / "home/plain.png"])
    height = panel.selbar.height()
    top = panel.stack.geometry().top()
    panel.clear_selection()
    assert panel.selbar.isVisible() and panel.selbar.currentWidget() is panel.hintbar
    assert "Shift-click" in panel.hint.text()
    assert (panel.selbar.height(), panel.stack.geometry().top()) == (height, top)
    panel.show_view(FOLDERS)
    assert "folder" in panel.hint.text()


def test_set_place_dialog_lists_yours_apart_from_found(qapp, tmp_path):
    a, b = tmp_path / "a.jpg", tmp_path / "b.jpg"
    groups = PlaceGroups(
        found=(PlaceGroup("Pune, Maharashtra", "found", (a,), (), ""),
               PlaceGroup("Panaji, Goa", "found", (a, b), (), "")),
        yours=(PlaceGroup("Grandma's house", "yours", (), (), "Not used yet"),), none=())
    d = SetPlaceDialog(None, "Set place", "intro", groups, can_clear=False)
    rows = [d.choices.item(i).data(ROLE) for i in range(d.choices.count())]
    assert rows == [None, "Grandma's house", None, "Pune, Maharashtra", "Panaji, Goa"]
    assert d.clear_link.isHidden() and not d.ok.isEnabled()
    d.entry.setText("PAN")
    assert [i.data(ROLE) for i in d._visible_places()] == ["Panaji, Goa"]
    assert d.choices.item(0).isHidden() and not d.choices.item(2).isHidden()
    QTest.keyClick(d.entry, Qt.Key.Key_Down)
    assert d.value() == ("set", "Panaji, Goa") and d.ok.isEnabled()
    QTest.keyClick(d.entry, Qt.Key.Key_Up)
    assert d.choices.currentItem() is None and d.value() == ("set", "PAN")
    d.entry.setText("nowhere")
    assert d.choices.isHidden() and d.value() == ("set", "nowhere")
    d.entry.setText("   ")
    assert d.value() is None and not d.ok.isEnabled()
    d.reject()


def test_use_gps_instead_shown_only_when_overridden(loaded, root):
    panel = loaded.photos
    gps = place(loaded, "pune.jpg")
    assert gps is not None and gps[1] is PlaceSource.AUTO
    panel.grid.select([root / "trip/pune.jpg"])
    asked = answers(panel, "place_answer", ("set", "Home"), ("clear", ""))
    after(loaded, panel.ask_place)
    assert place(loaded, "pune.jpg") == ("Home", PlaceSource.PHOTO)
    after(loaded, panel.ask_place)
    assert [can_clear for _, _, can_clear in asked] == [False, True]
    assert place(loaded, "pune.jpg") == gps
    d = SetPlaceDialog(None, "t", "i", loaded.snap.places, can_clear=True)
    assert not d.clear_link.isHidden()
    d.clear_link.click()
    assert d.value() == ("clear", "")


def test_clear_what_i_set(loaded, root):
    panel = loaded.photos
    gps = place(loaded, "pune.jpg")
    panel.grid.select([root / "trip/pune.jpg"])
    answers(panel, "place_answer", ("set", "Home"))
    answers(panel, "text_answer", "Diwali morning")
    after(loaded, panel.ask_place)
    after(loaded, panel.ask_caption)
    assert "Diwali morning" in info(loaded, "pune.jpg").stamp_lines
    after(loaded, panel.clear_mine)
    assert place(loaded, "pune.jpg") == gps
    assert "Diwali morning" not in info(loaded, "pune.jpg").stamp_lines


def test_folder_set_place_and_inheritance(loaded, root):
    panel = loaded.photos
    panel.show_view(FOLDERS)
    choose_folder(panel, root / "trip")
    scope, photos, folder = panel.target()
    assert (scope, folder) == ("folder", root / "trip")
    assert sorted(p.name for p in photos) == ["near.jpg", "pune.jpg", "sea.jpg"]
    assert panel.sel_label.text() == "Folder “trip” selected"
    asked = answers(panel, "place_answer", ("set", "Goa"), ("set", "Old Goa"))
    after(loaded, panel.ask_place)
    assert asked[0] == ("Set place for folder “trip”", "It goes on the stamp of every photo in “trip”.", False)
    for name in ("pune.jpg", "near.jpg", "sea.jpg"):
        assert place(loaded, name) == ("Goa", PlaceSource.FOLDER)
    assert place(loaded, "plain.png") is None
    rows = {r.name: r for r in panel._rows()}
    assert (rows["trip"].set_by, rows["day2"].set_by) == ("This folder", "Folder above")
    assert panel.tree.chosen() == root / "trip"
    choose_folder(panel, root / "trip/day2")
    after(loaded, panel.ask_place)
    assert place(loaded, "near.jpg") == place(loaded, "sea.jpg") == ("Old Goa", PlaceSource.FOLDER)
    assert place(loaded, "pune.jpg") == ("Goa", PlaceSource.FOLDER)
    choose_folder(panel, root / "trip")
    asked_again = answers(panel, "place_answer", None)
    panel.ask_place()
    assert asked_again[0][2] is True


def test_timeline_groups_and_select_group(loaded, root):
    loaded.show()
    panel = loaded.photos
    panel.show_view(TIMELINE)
    canvas = panel.timeline
    sections = canvas._sections
    assert sections[-1].title == "No date"
    assert sorted(p.name for p in sections[-1].photos) == ["near.jpg", "plain.png"]
    assert sections[-1].place_missing and sections[-1].selectable_header
    dated = [s for s in sections if s.title != "No date"]
    assert dated[0].title and all(s.photos for s in dated)
    assert panel.count_label.text() == "4 photos, oldest first"
    wait_until(lambda: canvas.section_link_rect(len(sections) - 1) is not None)
    canvas.scroll_to_section(len(sections) - 1)
    link = canvas.section_link_rect(len(sections) - 1)
    click(canvas, link.center() - QPoint(0, canvas.verticalScrollBar().value()))
    assert sorted(p.name for p in canvas.selected()) == ["near.jpg", "plain.png"]
    assert panel.sel_label.text() == "2 selected"
    loaded.close()


def test_set_date_typed_and_shift(loaded, root):
    panel = loaded.photos
    before = {n: info(loaded, n).date.value for n in ("pune.jpg", "sea.jpg")}
    panel.grid.select([root / "trip/day2/near.jpg"])
    asked = answers(panel, "date_answer", "2024-11-02 18:30:00")
    after(loaded, panel.ask_date)
    assert asked[0][2:] == (None, False)
    assert info(loaded, "near.jpg").date.value.replace(tzinfo=None) == datetime(2024, 11, 2, 18, 30)
    panel.grid.select([root / "trip/pune.jpg", root / "trip/day2/sea.jpg"])
    asked = answers(panel, "date_answer", timedelta(hours=-2))
    after(loaded, panel.ask_date)
    assert asked[0][2:] == (None, True)
    for name, was in before.items():
        assert info(loaded, name).date.value == was - timedelta(hours=2)


def test_set_date_dialog_values(qapp):
    current = CaptureDate(datetime(2024, 11, 2, 9, 14, tzinfo=IST), None, "EXIF DateTimeOriginal")
    d = SetDateDialog(None, "t", "i", current, can_shift=True)
    assert d.when.dateTime().toPython() == datetime(2024, 11, 2, 9, 14)
    d.when.setDateTime(QDateTime(datetime(2024, 11, 3, 7, 5)))
    assert d.value() == "2024-11-03 07:05:00+05:30"
    d.mode.set_index(1)
    d.direction.setCurrentText("Earlier")
    d.days.setValue(1)
    d.minutes.setValue(30)
    assert d.value() == -timedelta(days=1, minutes=30)
    assert "2 Nov 2024, 9:14 becomes 1 Nov 2024, 8:44" in d.example.text()
    unknown = SetDateDialog(None, "t", "i", None, can_shift=False)
    assert not unknown.mode.isEnabled() and unknown.when.dateTime().toPython().year >= 2026
    d.reject()
    unknown.reject()


def test_caption_adds_caption_line(loaded, root):
    panel = loaded.photos
    assert not any("{caption}" in line for line in loaded.snap.settings.template)
    panel.grid.select([root / "trip/pune.jpg"])
    asked = answers(panel, "text_answer", "Diwali morning", "")
    after(loaded, panel.ask_caption)
    assert asked[0][4] == "Your stamp gets a caption line, under the owner."
    assert any("{caption}" in line for line in loaded.snap.settings.template)
    assert "Diwali morning" in info(loaded, "pune.jpg").stamp_lines
    after(loaded, panel.ask_caption)
    assert asked[1][4] == ""
    assert "Diwali morning" not in info(loaded, "pune.jpg").stamp_lines


def test_device_filter_shown_for_several_devices(window, root, et):
    et.run("-overwrite_original", "-Make=Apple", "-Model=iPhone 13", str(root / "trip/pune.jpg"))
    et.run("-overwrite_original", "-Make=Google", "-Model=Pixel 8", str(root / "trip/day2/sea.jpg"))
    window.add_inputs([root])
    wait_until(lambda: settled(window))
    panel = window.photos
    names = [panel.device.itemText(i) for i in range(panel.device.count())]
    assert names[0] == ALL_DEVICES and len(names) == 3
    assert not panel.device.isHidden()
    panel.device.setCurrentIndex(1)
    shown = panel.grid._order
    assert len(shown) == 1 and info(window, shown[0].name).device == names[1]
    assert panel.count_label.text() == "1 photo"
    panel.show_view(TIMELINE)
    assert panel.device.isHidden() and len(panel.timeline._order) == 4


def test_device_filter_hidden_for_one_device(loaded):
    assert loaded.photos.device.isHidden()


def test_bottom_links_open_views(loaded):
    panel = loaded.photos
    loaded.no_place.click()
    assert panel.stack.currentIndex() == PLACES and panel.views.index() == PLACES
    assert panel.places.list.current_key() == NO_PLACE
    loaded.no_date.click()
    assert panel.stack.currentIndex() == TIMELINE
    panel.show_view(GRID)
    assert panel.views.index() == GRID


def test_narrow_window_shows_icons_named_in_tooltips(loaded, root):
    loaded.show()
    panel = loaded.photos
    panel.show_view(TIMELINE)
    panel.timeline.select([root / "home/plain.png"])
    seg = panel.views.group.button(TIMELINE)
    loaded.resize(1180, 700)
    wait_until(lambda: seg.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly)
    assert (seg.toolTip(), panel.set_place.text(), panel.set_place.toolTip()) == ("Timeline", "", "Set place…")
    assert panel.actionbar.sizeHint().width() <= panel.selbar.width()
    loaded.resize(1440, 900)
    wait_until(lambda: seg.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    assert (seg.toolTip(), panel.set_place.text(), panel.set_place.toolTip()) == ("", "Set place…", "")
