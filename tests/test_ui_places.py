from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, QPointF, Qt
from PySide6.QtGui import QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QLabel, QPushButton

from app.core.places import PlaceSource
from app.ui.canvas import photos_mime
from app.ui.places import NO_PLACE, ROLE
from app.ui.views import PLACES
from tests.conftest import settled, wait_until
from tests.test_plan import tree
from tests.test_ui_views import after, answers, place


@pytest.fixture
def root(tmp_path, fixtures_dir, et) -> Path:
    r = tree(tmp_path, fixtures_dir, {
        "trip/pune.jpg": "metadata/gps_city.jpg", "trip/guess.jpg": "formats/small.jpg",
        "trip/sea.jpg": "metadata/gps_ocean.jpg", "home/plain.png": "formats/small.png"})
    et.run("-overwrite_original", "-DateTimeOriginal=2024:11:02 09:14:00", str(r / "trip/pune.jpg"))
    et.run("-overwrite_original", "-DateTimeOriginal=2024:11:02 10:00:00", str(r / "trip/guess.jpg"))
    return r


@pytest.fixture
def shown(window, root):
    window.add_inputs([root])
    wait_until(lambda: settled(window))
    window.show()
    window.photos.show_view(PLACES)
    yield window
    window.close()


def gps_name(w) -> str:
    found = place(w, "pune.jpg")
    assert found is not None and found[1] is PlaceSource.AUTO
    return found[0]


def names(paths) -> list[str]:
    return sorted(p.name for p in paths)


def drag(lst, key, paths: list[Path], drop: bool):
    item = next(lst.item(i) for i in range(lst.count()) if lst.item(i).data(ROLE) == key)
    pos = QPointF(lst.visualItemRect(item).center())
    mime = photos_mime(paths) if paths else QMimeData()
    args = (pos, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    event = QDropEvent(*args) if drop else QDragMoveEvent(*args)
    (lst.dropEvent if drop else lst.dragMoveEvent)(event)
    return event


def test_three_sections_in_order_with_counts(shown):
    lst, pune = shown.photos.places.list, gps_name(shown)
    assert lst.keys() == [("found", pune), NO_PLACE]
    titles = [lab.text() for i in range(lst.count()) if not lst.item(i).data(ROLE)
              for lab in lst.itemWidget(lst.item(i)).findChildren(QLabel) if lab.objectName() == "section"]
    assert titles == ["FOUND IN THE PHOTOS", "ADDED BY YOU", "NOT SET"]
    found = lst.group(("found", pune))
    assert names(found.photos) == ["guess.jpg", "pune.jpg"] and names(found.guessed) == ["guess.jpg"]
    counts = {key: [lab.text() for lab in frame.findChildren(QLabel)] for key, (frame, _, _) in lst._frames.items()}
    assert "2" in counts[("found", pune)] and "2" in counts[NO_PLACE]
    assert lst.current_key() == ("found", pune)
    assert shown.photos.count_label.text() == "4 photos in 1 place"


def test_select_group_shows_its_photos(shown):
    view = shown.photos.places
    view.choose(NO_PLACE)
    assert names(view.canvas._order) == ["plain.png", "sea.jpg"]
    assert view.title.text() == "No place" and view.title.objectName() == "h1warn"
    assert view.about.text().startswith("These 2 photos have no GPS")
    assert view.banner.isHidden() and view.rename.isHidden() and view.remove.isHidden()
    view.choose(("found", gps_name(shown)))
    assert names(view.canvas._order) == ["guess.jpg", "pune.jpg"] and view.title.objectName() == "h1"


def test_guessed_banner_and_looks_right(shown, root):
    view, pune = shown.photos.places, gps_name(shown)
    assert not view.banner.isHidden()
    assert view.banner_text.text().startswith("This photo has no GPS. It was taken within 2 hours")
    assert view.about.text() == "2 photos: 1 from GPS, 1 guessed."
    sections = view.canvas._sections
    assert [(s.detail, names(s.photos)) for s in sections] == [
        ("Guessed  ·  1 photo", ["guess.jpg"]), ("From GPS  ·  1 photo", ["pune.jpg"])]
    after(shown, view.looks_right.click)
    assert place(shown, "guess.jpg") == (pune, PlaceSource.PHOTO)
    assert names(view.list.group(("yours", pune)).photos) == ["guess.jpg"]
    assert view.list.current_key() == ("found", pune) and view.banner.isHidden()


def test_banner_set_place_asks_for_the_guessed_photos(shown):
    view = shown.photos.places
    asked = answers(shown.photos, "place_answer", ("set", "Lonavala"))
    after(shown, view.banner_set.click)
    assert asked[0][0] == "Set place for 1 photo"
    assert place(shown, "guess.jpg") == ("Lonavala", PlaceSource.PHOTO)


def test_rename_found_moves_to_yours(shown):
    view, pune = shown.photos.places, gps_name(shown)
    asked = answers(shown.photos, "text_answer", "Home  town")
    after(shown, view.rename.click)
    assert asked[0][0] == f"Rename “{pune}”" and asked[0][2] == pune
    assert place(shown, "pune.jpg") == place(shown, "guess.jpg") == ("Home town", PlaceSource.PHOTO)
    assert ("found", pune) not in view.list.keys()
    assert view.list.current_key() == ("yours", "Home town")


def test_remove_returns_photos_to_gps(shown, root):
    view, pune = shown.photos.places, gps_name(shown)
    after(shown, lambda: shown.worker.submit(
        lambda s: s.set_value("place", "photos", "Home", photos=[root / "trip/pune.jpg"])))
    view.choose(("yours", "Home"))
    assert not view.remove.isHidden() and view.forget.isHidden()
    after(shown, view.remove.click)
    assert place(shown, "pune.jpg") == (pune, PlaceSource.AUTO)
    assert view.list.current_key() == ("yours", "Home") and not view.list.group(("yours", "Home")).photos
    assert view.remove.isHidden() and not view.forget.isHidden()


def test_drop_photos_on_place(shown, root):
    lst, pune = shown.photos.places.list, gps_name(shown)
    dropped = [root / "trip/sea.jpg", root / "home/plain.png"]
    assert drag(lst, ("found", pune), dropped, drop=False).isAccepted()
    after(shown, lambda: drag(lst, ("found", pune), dropped, drop=True))
    assert place(shown, "sea.jpg") == place(shown, "plain.png") == (pune, PlaceSource.PHOTO)


def test_no_place_rejects_drops(shown, root):
    lst, pune = shown.photos.places.list, gps_name(shown)
    before = shown.worker.submitted
    assert not drag(lst, NO_PLACE, [root / "trip/pune.jpg"], drop=False).isAccepted()
    assert not drag(lst, NO_PLACE, [root / "trip/pune.jpg"], drop=True).isAccepted()
    assert not drag(lst, ("found", pune), [], drop=True).isAccepted()
    assert shown.worker.submitted == before


def test_add_place_appears_unused_then_used(shown, root):
    view = shown.photos.places
    asked = answers(shown.photos, "text_answer", "Sinhagad Fort")
    add = next(b for b in view.list.findChildren(QPushButton) if b.text() == "Add")
    after(shown, add.click)
    assert asked[0][0] == "Add a place"
    key = ("yours", "Sinhagad Fort")
    assert key in view.list.keys() and view.list.current_key() == key
    assert view.about.text().startswith("On no photo yet") and not view.forget.isHidden()
    after(shown, lambda: drag(view.list, key, [root / "trip/sea.jpg"], drop=True))
    group = view.list.group(key)
    assert names(group.photos) == ["sea.jpg"] and group.note == "Photos you picked"
    assert names(view.canvas._order) == ["sea.jpg"]


def test_forget_saved_place(shown):
    view, pune = shown.photos.places, gps_name(shown)
    after(shown, lambda: shown.worker.submit(lambda s: s.add_saved_place("Fort")))
    view.choose(("yours", "Fort"))
    menus = []
    view.list.menu_requested.connect(lambda group, _where: menus.append(group.text))
    for key in (("yours", "Fort"), ("found", pune)):
        item = next(view.list.item(i) for i in range(view.list.count()) if view.list.item(i).data(ROLE) == key)
        view.list.customContextMenuRequested.emit(view.list.visualItemRect(item).center())
    assert menus == ["Fort"]
    after(shown, view.forget.click)
    assert ("yours", "Fort") not in view.list.keys()
    assert view.list.current_key() == ("found", pune)
