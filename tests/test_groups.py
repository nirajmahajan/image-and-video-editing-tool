from datetime import date, datetime, timedelta
from pathlib import Path

from app.core.dates import CaptureDate
from app.core.places import FieldOverrides, Place, PlaceSource
from app.core.probe import Probe
from app.workspace.groups import date_range, devices, folder_rows, place_groups, timeline
from app.workspace.session import PhotoInfo

ROOT = Path("/in")


def info(rel: str, when: str | None = None, place: str | None = None, source: PlaceSource = PlaceSource.AUTO,
         device: str | None = None) -> PhotoInfo:
    src = ROOT / rel
    d = CaptureDate(datetime.fromisoformat(when), None, "EXIF DateTimeOriginal") if when else None
    return PhotoInfo(src, src, d, Place(place, source) if place else None, (), device, Probe.from_tags(src, {}))


def test_timeline_splits_on_three_hour_gaps():
    photos = [info("a.jpg", "2024-11-02T09:14"), info("b.jpg", "2024-11-02T09:52"),
              info("c.jpg", "2024-11-02T18:30"), info("d.jpg", "2024-11-02T19:05"),
              info("e.jpg", "2024-11-02T22:04")]  # 2 h 59 min after d
    groups = timeline(photos)
    assert [[p.name for p in g.photos] for g in groups] == [["a.jpg", "b.jpg"], ["c.jpg", "d.jpg", "e.jpg"]]
    assert groups[0].day == date(2024, 11, 2) and groups[1].start == datetime(2024, 11, 2, 18, 30)
    three_hours = timeline([info("a.jpg", "2024-11-02T09:00"), info("b.jpg", "2024-11-02T12:00")])
    assert len(three_hours) == 2


def test_undated_group_last():
    groups = timeline([info("x.jpg"), info("a.jpg", "2024-11-02T09:14"), info("y.jpg")])
    assert groups[-1].day is None and [p.name for p in groups[-1].photos] == ["x.jpg", "y.jpg"]
    assert groups[0].photos == (ROOT / "a.jpg",)


def test_date_range():
    first = CaptureDate(datetime(2024, 11, 1), None, "typed")
    assert date_range(first, CaptureDate(datetime(2024, 11, 3), None, "typed"), "8 Aug 2024") == "1–3 Nov 2024"
    assert date_range(first, first, "8 Aug 2024") == "1 Nov 2024"
    assert (date_range(CaptureDate(datetime(2024, 10, 28), None, "typed"), first, "8 Aug 2024")
            == "28 Oct – 1 Nov 2024")
    assert (date_range(first, CaptureDate(datetime(2024, 11, 3), None, "typed"), "08/08/2024")
            == "01/11/2024 – 03/11/2024")


def test_folder_rows_counts_and_set_by():
    photos = [info("Diwali/Day 1/a.jpg", "2024-11-01T10:00", "Pune, Maharashtra"),
              info("Diwali/Day 2/b.jpg", "2024-11-03T10:00", "Lonavala, Maharashtra"),
              info("Goa/Beach/c.jpg", "2024-12-18T10:00", "Goa", PlaceSource.FOLDER),
              info("Goa/Old Goa/d.jpg", "2024-12-21T10:00", "Old Goa, Goa", PlaceSource.FOLDER),
              info("Goa/Old Goa/e.jpg", "2024-12-22T10:00", "Old Goa, Goa", PlaceSource.FOLDER),
              info("Misc/f.jpg", None, None), info("Mixed/g.jpg", None, "Home", PlaceSource.PHOTO),
              info("Mixed/h.jpg", None, "Pune, Maharashtra")]
    places = FieldOverrides(folder={ROOT / "Goa": "Goa", ROOT / "Goa" / "Old Goa": "Old Goa, Goa"})
    (top,) = folder_rows(photos, [ROOT], places, "8 Aug 2024")
    assert (top.count, [k.name for k in top.children]) == (8, ["Diwali", "Goa", "Misc", "Mixed"])
    diwali, goa, misc, mixed = top.children
    assert (diwali.set_by, diwali.dates, diwali.count) == ("GPS", "1–3 Nov 2024", 2)
    assert diwali.place_label == "Pune, Maharashtra + 1 more"
    assert diwali.places == (("Pune, Maharashtra", 1), ("Lonavala, Maharashtra", 1))
    assert [k.place_label for k in diwali.children] == ["Pune, Maharashtra", "Lonavala, Maharashtra"]
    assert (goa.set_by, goa.place_label) == ("This folder", "Goa")
    beach, old = goa.children
    assert (beach.set_by, beach.place_label) == ("Folder above", "Goa")
    assert (old.set_by, old.place_label, old.count) == ("This folder", "Old Goa, Goa", 2)
    assert (misc.set_by, misc.place_label, misc.dates) == ("Not set", "No place", "")
    assert (mixed.set_by, mixed.place_label) == ("Several", "Home + 1 more")
    assert (misc.places, misc.without_place, top.without_place) == ((), 1, 1)


def test_folder_with_some_photos_unplaced_does_not_read_as_placed():
    photos = [info("Diwali/Day 1/a.jpg", "2024-11-01T10:00", "Pune, Maharashtra"),
              info("Diwali/Day 2/b.jpg", "2024-11-03T10:00")]
    (diwali,) = folder_rows(photos, [ROOT / "Diwali"], FieldOverrides(), "8 Aug 2024")
    assert (diwali.place_label, diwali.set_by, diwali.without_place) == ("Pune, Maharashtra + 1 more", "GPS", 1)
    assert [k.place_label for k in diwali.children] == ["Pune, Maharashtra", "No place"]


def test_place_groups_sections():
    photos = [info("a.jpg", "2024-11-01T10:00", "Pune, Maharashtra"),
              info("b.jpg", "2024-11-01T11:00", "Pune, Maharashtra", PlaceSource.BORROWED),
              info("c.jpg", "2024-11-03T10:00", "Lonavala, Maharashtra", PlaceSource.FILE),
              info("Goa trip/d.jpg", "2024-12-18T10:00", "Goa", PlaceSource.FOLDER),
              info("e.jpg", "2024-10-01T10:00", "Pune, Maharashtra", PlaceSource.PHOTO),
              info("f.jpg", None, "Everywhere", PlaceSource.SESSION),
              info("g.jpg", "2024-11-05T10:00")]
    groups = place_groups(photos, FieldOverrides(folder={ROOT / "Goa trip": "Goa"}), [])
    assert [(g.text, len(g.photos), g.note) for g in groups.found] == [
        ("Pune, Maharashtra", 2, "From GPS"), ("Lonavala, Maharashtra", 1, "Saved in the photos")]
    assert groups.found[0].guessed == (ROOT / "b.jpg",)
    assert [(g.text, g.note) for g in groups.yours] == [
        ("Pune, Maharashtra", "Photos you picked"), ("Goa", "Folder “Goa trip”"), ("Everywhere", "All photos")]
    assert groups.none == (ROOT / "g.jpg",)


def test_a_place_every_photo_guessed_says_so():
    photos = [info("a.jpg", "2024-11-01T10:00", "Mahabaleshwar, Maharashtra", PlaceSource.BORROWED)]
    (group,) = place_groups(photos, FieldOverrides(), []).found
    assert (group.note, group.guessed) == ("Guessed from a nearby photo", (ROOT / "a.jpg",))
    from app.ui.places import describe

    assert describe(group, 0) == "1 photo · Guessed from a nearby photo."


def test_unused_saved_places_listed_last_with_no_photos():
    photos = [info("a.jpg", "2024-11-01T10:00", "Goa", PlaceSource.PHOTO)]
    groups = place_groups(photos, FieldOverrides(), ["Sinhagad Fort", "goa", "Home"])
    assert [(g.text, len(g.photos), g.note) for g in groups.yours] == [
        ("Goa", 1, "Photos you picked"), ("Sinhagad Fort", 0, "Saved earlier"), ("Home", 0, "Saved earlier")]


def test_devices_distinct_sorted():
    photos = [info("a.jpg", device="Pixel 7"), info("b.jpg", device="NIKON Z 6"), info("c.jpg", device="Pixel 7"),
              info("d.jpg")]
    assert devices(photos) == ["NIKON Z 6", "Pixel 7"]


def test_big_timeline_is_quick():
    start = datetime(2024, 1, 1)
    photos = [info(f"{i}.jpg", (start + timedelta(minutes=7 * i)).isoformat()) for i in range(20_000)]
    t0 = datetime.now()
    timeline(photos)
    assert datetime.now() - t0 < timedelta(seconds=1)
