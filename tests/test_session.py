from datetime import timedelta
from pathlib import Path

import pytest

import app.workspace.session as session_module
from app.core.places import PlaceSource
from app.workspace.prefs import Prefs, load_prefs
from app.workspace.session import Session
from tests.test_plan import tree

AUTO, BORROWED, PHOTO, FOLDER, SESSION = (PlaceSource.AUTO, PlaceSource.BORROWED, PlaceSource.PHOTO,
                                          PlaceSource.FOLDER, PlaceSource.SESSION)
PUNE = "Pune, Maharashtra"


@pytest.fixture
def root(et, tmp_path, fixtures_dir) -> Path:
    """Pune by GPS; a photo 90 min later without GPS; one at sea; one with no date or place."""
    root = tree(tmp_path, fixtures_dir, {
        "trip/pune.jpg": "metadata/gps_city.jpg", "trip/near.jpg": "formats/small.jpg",
        "trip/sea.jpg": "metadata/gps_ocean.jpg", "home/plain.png": "formats/small.png"})
    et.run("-overwrite_original", "-ExifIFD:DateTimeOriginal=2020:10:10 11:40:10",
           "-ExifIFD:OffsetTimeOriginal=+05:30", str(root / "trip" / "near.jpg"))
    return root


def session(et, tmp_path, root, prefs: Prefs | None = None) -> Session:
    s = Session(et, tmp_path / "app", prefs or Prefs())
    s.set_inputs([root])
    return s


def places(s: Session) -> dict[str, tuple[str, PlaceSource] | None]:
    return {p.src.name: (p.place.text, p.place.source) if p.place else None for p in s.snapshot().photos}


def test_snapshot_sources(et, tmp_path, root):
    s = session(et, tmp_path, root)
    assert places(s) == {"pune.jpg": (PUNE, AUTO), "near.jpg": (PUNE, BORROWED), "sea.jpg": None, "plain.png": None}
    snap = s.snapshot()
    assert (snap.without_place, snap.without_date, snap.others) == (2, 1, 0)
    assert snap.bytes_needed and snap.bytes_free and snap.out_root == root.parent / "in (processed)"


def test_set_place_for_photos_persists(et, tmp_path, root):
    s = session(et, tmp_path, root)
    s.set_value("place", "photos", "Goa", photos=[root / "home" / "plain.png"])
    s.save()
    (root / "home" / "plain.png").rename(root / "home" / "renamed.png")
    again = session(et, tmp_path, root, load_prefs(tmp_path / "app"))
    assert places(again)["renamed.png"] == ("Goa", PHOTO)
    assert again.prefs.saved_places == ["Goa"]


def test_folder_and_session_scopes(et, tmp_path, root):
    s = session(et, tmp_path, root)
    s.set_value("place", "folder", "Lonavala", folder=root / "trip")
    assert {places(s)[n] for n in ("pune.jpg", "near.jpg", "sea.jpg")} == {("Lonavala", FOLDER)}
    s.set_value("place", "session", "India")
    assert places(s)["plain.png"] == ("India", SESSION)
    s.set_value("place", "folder", None, folder=root / "trip")
    assert places(s)["pune.jpg"] == ("India", SESSION)
    s.set_value("place", "session", None)
    assert places(s)["pune.jpg"] == (PUNE, AUTO)


def test_rename_found_place_sets_photo_overrides(et, tmp_path, root):
    s = session(et, tmp_path, root)
    (pune,) = s.snapshot().places.found
    s.rename_place(pune, "Pune city")
    assert places(s)["pune.jpg"] == places(s)["near.jpg"] == ("Pune city", PHOTO)
    assert not s.snapshot().places.found


def test_rename_yours_rewrites_every_entry(et, tmp_path, root):
    s = session(et, tmp_path, root)
    s.set_value("place", "folder", "Goa", folder=root / "trip")
    s.set_value("place", "photos", "Goa", photos=[root / "home" / "plain.png"])
    (goa,) = [g for g in s.snapshot().places.yours if g.text == "Goa"]
    s.rename_place(goa, "Goa beach")
    assert places(s)["pune.jpg"] == ("Goa beach", FOLDER)
    assert places(s)["plain.png"] == ("Goa beach", PHOTO)


def test_remove_place_falls_back(et, tmp_path, root):
    s = session(et, tmp_path, root)
    s.set_value("place", "folder", "Goa", folder=root / "trip")
    s.remove_place("Goa")
    assert places(s)["pune.jpg"] == (PUNE, AUTO)


def test_accept_guesses_become_photo_overrides(et, tmp_path, root):
    s = session(et, tmp_path, root)
    s.accept_guesses([root / "trip" / "near.jpg", root / "trip" / "pune.jpg"])
    assert places(s)["near.jpg"] == (PUNE, PHOTO)
    assert places(s)["pune.jpg"] == (PUNE, AUTO)  # not a guess, so left alone


def test_shift_dates_writes_typed_dates(et, tmp_path, root):
    s = session(et, tmp_path, root)
    before = {p.src.name: p.date for p in s.snapshot().photos}
    s.shift_dates([root / "trip" / "near.jpg", root / "home" / "plain.png"], timedelta(hours=1))
    after = {p.src.name: p.date for p in s.snapshot().photos}
    assert after["near.jpg"].value == before["near.jpg"].value + timedelta(hours=1)
    assert after["near.jpg"].value.utcoffset() == timedelta(hours=5, minutes=30)
    assert after["near.jpg"].source == "typed"
    assert after["plain.png"] is None and after["pune.jpg"] == before["pune.jpg"]


def test_typed_place_matches_existing_spelling(et, tmp_path, root):
    s = session(et, tmp_path, root, Prefs(saved_places=["Sinhagad Fort"]))
    s.set_value("place", "photos", "  sinhagad   fort ", photos=[root / "home" / "plain.png"])
    s.set_value("place", "photos", "pune, MAHARASHTRA", photos=[root / "trip" / "sea.jpg"])
    assert places(s)["plain.png"] == ("Sinhagad Fort", PHOTO)
    assert places(s)["sea.jpg"] == (PUNE, PHOTO)


def test_owner_is_app_wide(et, tmp_path, root):
    s = session(et, tmp_path, root, Prefs(owner="© Test"))
    assert all(p.stamp_lines[0] == "© Test" for p in s.snapshot().photos)
    s.set_value("owner", "session", "© Other")
    assert s.prefs.owner == "© Other"


def test_plan_uses_session_state(et, tmp_path, root):
    s = session(et, tmp_path, root)
    s.set_value("place", "photos", "Goa", photos=[root / "home" / "plain.png"])
    jobs = {j.src.name: j for j in s.plan().photos}
    assert "Goa" in jobs["plain.png"].stamp_lines


def test_digest_only_for_named_photos(et, tmp_path, root, monkeypatch):
    s = session(et, tmp_path, root)
    hashed = []
    real = session_module.content_hash
    monkeypatch.setattr(session_module, "content_hash", lambda p: hashed.append(p) or real(p))
    s.set_value("place", "photos", "Goa", photos=[root / "home" / "plain.png"])
    s.plan()
    assert hashed == [root / "home" / "plain.png"]


def test_inputs_added_later_keep_this_sessions_overrides(et, tmp_path, root, fixtures_dir):
    s = Session(et, tmp_path / "app", Prefs())
    s.set_inputs([root / "trip"])
    s.set_value("place", "photos", "Goa", photos=[root / "trip" / "sea.jpg"])
    s.set_inputs([root / "trip", root / "home"])
    assert places(s)["sea.jpg"] == ("Goa", PHOTO)


def test_removing_a_folder_whose_place_was_set(et, tmp_path, root):
    s = Session(et, tmp_path / "app", Prefs())
    trip, home = root / "trip", root / "home"
    s.set_inputs([trip, home])
    s.set_value("place", "folder", "Goa", folder=trip)
    s.set_inputs([home])
    s.save()
    assert places(s) == {"plain.png": None}
    s.set_inputs([home, trip])
    assert places(s)["sea.jpg"] == ("Goa", FOLDER)


def test_shifting_a_date_past_the_calendar_leaves_it(et, tmp_path, root):
    et.run("-overwrite_original", "-ExifIFD:DateTimeOriginal=9999:12:31 23:00:00", str(root / "trip" / "sea.jpg"))
    s = session(et, tmp_path, root)
    photos = [p.src for p in s.snapshot().photos]
    s.shift_dates(photos, timedelta(days=2))
    dates = {p.src.name: p.date.value.year for p in s.snapshot().photos if p.date}
    assert dates["sea.jpg"] == 9999


def test_dates_before_the_year_1000_can_be_shifted(et, tmp_path, root):
    et.run("-overwrite_original", "-ExifIFD:DateTimeOriginal=0987:01:01 00:00:00", str(root / "trip" / "sea.jpg"))
    s = session(et, tmp_path, root)
    s.shift_dates([p.src for p in s.snapshot().photos if p.src.name == "sea.jpg"], timedelta(days=1))
    assert [p.date.value.isoformat() for p in s.snapshot().photos if p.src.name == "sea.jpg"] == ["0987-01-02T00:00:00"]
