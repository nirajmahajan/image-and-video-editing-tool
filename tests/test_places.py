import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.core.dates import CaptureDate
from app.core.places import (
    FieldOverrides,
    Geolocator,
    OnlineGeocoder,
    OverrideStore,
    Place,
    PlaceSource,
    empty_overrides,
    file_place,
    format_place,
    place_tags,
    resolve_override,
    resolve_places,
)
from app.core.probe import Probe, probe
from app.tools import geo_dir

T0 = datetime(2024, 8, 8, 12, 0, 0)


@pytest.fixture(scope="module")
def geo(et, tmp_path_factory):
    return Geolocator(et, geo_dir(), tmp_path_factory.mktemp("geo") / "cache.json")


def photo(name: str, gps=None, minutes: float | None = 0, **tags) -> tuple[Path, str, Probe, CaptureDate | None]:
    t = {k.replace("__", ":"): v for k, v in tags.items()}
    if gps:
        t["Composite:GPSLatitude"], t["Composite:GPSLongitude"] = gps
    path = Path("/photos/trip") / name
    date = None if minutes is None else CaptureDate(T0 + timedelta(minutes=minutes), None, "EXIF DateTimeOriginal")
    return path, f"hash-{name}", Probe.from_tags(path, t), date


def test_lookup_prefers_populous(geo):
    p = geo.lookup(18.5204, 73.8567)
    assert (p.city, p.region, p.country_code, p.source) == ("Pune", "Maharashtra", "IN", PlaceSource.AUTO)
    assert geo.lookup(19.1136, 72.8697).city == "Mumbai"


def test_ocean_gives_none(geo):
    assert geo.lookup(-0.5, -30.0) is None


def test_lookup_cached(et, tmp_path):
    cache = tmp_path / "cache.json"
    first = Geolocator(et, geo_dir(), cache)
    first.lookup(48.8566, 2.3522)
    first.save()
    assert "48.857,2.352" in cache.read_text(encoding="utf-8")
    assert Geolocator(et, tmp_path / "no-database", cache).lookup(48.8566, 2.3522).city == "Paris"


def test_lookup_from_unicode_folder(et, tmp_path):
    folder = tmp_path / "दिवाळी geo"
    shutil.copytree(geo_dir(), folder)
    assert Geolocator(et, folder).lookup(18.5204, 73.8567).city == "Pune"


def test_format_home_vs_abroad():
    pune = Place("Pune", PlaceSource.AUTO, "Pune", "Maharashtra", "India", "IN")
    paris = Place("Paris", PlaceSource.AUTO, "Paris", "Île-de-France", "France", "FR")
    delhi = Place("Delhi", PlaceSource.AUTO, "Delhi", "Delhi", "India", "IN")
    assert format_place(pune, "IN") == "Pune, Maharashtra"
    assert format_place(paris, "IN") == "Paris, France"
    assert format_place(paris, "FR") == "Paris, Île-de-France"
    assert format_place(delhi, "IN") == "Delhi"


def test_override_order():
    fo = FieldOverrides(
        photo={"h1": "Photo place"},
        folder={Path("/photos"): "Outer", Path("/photos/trip"): "Inner"},
        session="Session place",
    )
    assert resolve_override(fo, Path("/photos/trip/a.jpg"), "h1") == ("Photo place", PlaceSource.PHOTO)
    assert resolve_override(fo, Path("/photos/trip/day1/a.jpg"), "h2") == ("Inner", PlaceSource.FOLDER)
    assert resolve_override(fo, Path("/photos/other/a.jpg"), "h2") == ("Outer", PlaceSource.FOLDER)
    assert resolve_override(fo, Path("/elsewhere/a.jpg"), "h2") == ("Session place", PlaceSource.SESSION)
    assert resolve_override(FieldOverrides(), Path("/elsewhere/a.jpg"), "h2") is None


def test_overrides_beat_file_and_gps(geo):
    items = [
        photo("a.jpg", gps=(18.5204, 73.8567), IPTC__City="Lonavala"),
        photo("b.jpg", gps=(18.5204, 73.8567)),
        photo("c.jpg", gps=(18.5204, 73.8567)),
    ]
    o = empty_overrides()
    o["place"].photo["hash-c.jpg"] = "Grandma's house"
    found = resolve_places(items, o, geo, None, "IN")
    assert [(found[i[0]].text, found[i[0]].source) for i in items] == [
        ("Lonavala", PlaceSource.FILE), ("Pune, Maharashtra", PlaceSource.AUTO),
        ("Grandma's house", PlaceSource.PHOTO)]
    o["place"].session = "Somewhere"
    assert {p.text for p in resolve_places(items, o, geo, None, "IN").values()} == {"Grandma's house", "Somewhere"}


def test_a_town_a_file_names_without_its_state_takes_it_from_the_other_photos(geo):
    items = [photo("gps.jpg", gps=(18.5204, 73.8567)),
             photo("named.jpg", minutes=None, **{"XMP-photoshop__City": "Pune"}),
             photo("lonavala.jpg", minutes=None, IPTC__City="Lonavala")]
    found = resolve_places(items, empty_overrides(), geo, None, "IN")
    assert [(found[i[0]].text, found[i[0]].source) for i in items] == [
        ("Pune, Maharashtra", PlaceSource.AUTO), ("Pune, Maharashtra", PlaceSource.FILE),
        ("Lonavala", PlaceSource.FILE)]  # no other photo says where Lonavala is


def test_a_town_the_batch_finds_in_two_states_keeps_the_files_name(geo):
    aurangabad = {"IPTC__City": "Aurangabad"}
    items = [photo("bihar.jpg", **aurangabad, **{"IPTC__Province-State": "Bihar"}),
             photo("maharashtra.jpg", **aurangabad, **{"IPTC__Province-State": "Maharashtra"}),
             photo("named.jpg", minutes=None, **aurangabad)]
    found = resolve_places(items, empty_overrides(), geo, None, "IN")
    assert [found[i[0]].text for i in items] == ["Aurangabad, Bihar", "Aurangabad, Maharashtra", "Aurangabad"]


def test_home_country_defaults_to_majority(geo):
    items = [photo("a.jpg", gps=(48.8566, 2.3522)), photo("b.jpg", gps=(48.8566, 2.3522)),
             photo("c.jpg", gps=(18.5204, 73.8567))]
    found = resolve_places(items, empty_overrides(), geo, None, None)
    assert [found[i[0]].text for i in items] == ["Paris, Île-de-France", "Paris, Île-de-France", "Pune, India"]


def test_borrow_within_two_hours(geo):
    items = [photo("gps.jpg", gps=(18.5204, 73.8567), minutes=0), photo("near.jpg", minutes=90),
             photo("far.jpg", minutes=180), photo("undated.jpg", minutes=None),
             photo("at_sea.jpg", gps=(15.0, 65.0), minutes=30)]
    found = resolve_places(items, empty_overrides(), geo, None, "IN")
    near = found[items[1][0]]
    assert (near.text, near.source) == ("Pune, Maharashtra", PlaceSource.BORROWED)
    assert found[items[2][0]] is None and found[items[3][0]] is None
    assert found[items[4][0]] is None  # it has GPS of its own, just no named place there


def test_a_photo_given_a_place_still_lends_it_to_nearby_photos_without_gps(geo):
    items = [photo("gps.jpg", gps=(18.5204, 73.8567), minutes=0), photo("near.jpg", minutes=30)]
    o = empty_overrides()
    o["place"].photo["hash-gps.jpg"] = "Mahabaleshwar, Maharashtra"
    near = resolve_places(items, o, geo, None, "IN")[items[1][0]]
    assert (near.text, near.source) == ("Mahabaleshwar, Maharashtra", PlaceSource.BORROWED)


def test_online_used_first_and_rate_limited(geo, tmp_path):
    calls = []

    def fetch(url):
        calls.append(url)
        return {"name": "Shaniwar Wada", "address": {"city": "Pune", "state": "Maharashtra", "country": "India",
                                                     "country_code": "in"}}

    online = OnlineGeocoder(tmp_path / "online.json", fetch=fetch, min_interval=0.2)
    items = [photo("a.jpg", gps=(18.52012, 73.85535)), photo("b.jpg", gps=(18.51988, 73.85531)),
             photo("c.jpg", gps=(18.75, 73.4))]
    found = resolve_places(items, empty_overrides(), geo, online, "IN")
    assert found[items[0][0]].text == "Shaniwar Wada, Pune, Maharashtra"
    assert found[items[0][0]].source == PlaceSource.ONLINE
    assert len(calls) == 2 and "lat=18.52&" in calls[0]


def test_override_keyed_by_content(tmp_path):
    fo = FieldOverrides(photo={"abc": "Kept"})
    assert resolve_override(fo, tmp_path / "renamed.jpg", "abc") == ("Kept", PlaceSource.PHOTO)


def test_overrides_cover_other_fields():
    o = empty_overrides()
    o["owner"].folder[Path("/photos/dad")] = "© Dad"
    o["caption"].session = "Diwali 2024"
    assert resolve_override(o["owner"], Path("/photos/dad/a.jpg"), None) == ("© Dad", PlaceSource.FOLDER)
    assert resolve_override(o["caption"], Path("/photos/dad/a.jpg"), None) == ("Diwali 2024", PlaceSource.SESSION)


def test_override_store_roundtrip(tmp_path):
    root = tmp_path / "Photos – दिवाळी"
    (root / "day1").mkdir(parents=True)
    app_dir = tmp_path / "app-data"
    o = empty_overrides()
    o["place"].folder[root / "day1"] = "Lonavala"
    o["place"].photo["abc"] = "Home"
    o["owner"].session = "© RVM"
    OverrideStore(app_dir).save(root, o)
    loaded = OverrideStore(app_dir).load(root)
    assert loaded["place"].folder == {root.resolve() / "day1": "Lonavala"}
    assert loaded["place"].photo == {"abc": "Home"}
    assert loaded["owner"].session == "© RVM"
    assert list(root.rglob("*")) == [root / "day1"]
    assert OverrideStore(app_dir).load(tmp_path / "other")["place"].session is None


def test_written_place_reads_back_the_same(et, tmp_path, fixtures_dir):
    path = tmp_path / "a.jpg"
    shutil.copy(fixtures_dir / "formats" / "small.jpg", path)
    et.run("-overwrite_original", "-IPTC:Country-PrimaryLocationCode=IND", "-XMP-photoshop:State=Kerala", str(path))
    auto = Place("Pune", PlaceSource.AUTO, "Pune", "Maharashtra", "India", "IN")
    et.run("-overwrite_original", "-charset", "iptc=UTF8",
           *(f"-{k}={v}" for k, v in place_tags(auto).items()), str(path))
    back = file_place(probe(et, path))
    assert back is not None and back.country_code == "IN"
    assert format_place(back, "IN") == "Pune, Maharashtra" and format_place(back, "FR") == "Pune, India"

    typed = Place("Goa", PlaceSource.SESSION)
    et.run("-overwrite_original", "-charset", "iptc=UTF8",
           *(f"-{k}={v}" for k, v in place_tags(typed).items()), str(path))
    back = file_place(probe(et, path))
    assert back is not None and (back.text, back.region, back.country) == ("Goa", None, None)


@pytest.mark.parametrize("junk", [b"", bytes(300), b"{", b"[]", b"null", b'{"fields": 3}',
                                  b'{"fields": {"place": {}}}'])
def test_files_cut_short_by_a_power_failure_are_done_without(et, tmp_path, junk):
    store, root = OverrideStore(tmp_path), tmp_path / "photos"
    store.save(root, empty_overrides())
    (saved,) = (tmp_path / "overrides").iterdir()
    saved.write_bytes(junk)
    assert store.load(root) == empty_overrides()
    cache = tmp_path / "offline.json"
    cache.write_bytes(junk)
    assert Geolocator(et, geo_dir(), cache).lookup(18.5204, 73.8567).city == "Pune"


def test_a_cache_that_cannot_be_saved_still_finds_places(et, tmp_path):
    (tmp_path / "file").write_text("x")
    geo = Geolocator(et, geo_dir(), tmp_path / "file" / "cache.json")
    assert geo.lookup(18.5204, 73.8567).city == "Pune"
    geo.save()


def test_places_of_folders_outside_the_root_are_kept(tmp_path):
    store, o = OverrideStore(tmp_path / "app"), empty_overrides()
    o["place"].folder = {tmp_path / "delhi" / "day 1": "Delhi", tmp_path / "goa": "Goa"}
    store.save(tmp_path / "delhi", o)
    assert store.load(tmp_path / "delhi")["place"].folder == o["place"].folder


@pytest.mark.parametrize("error", [OSError("no network"), TimeoutError(), ValueError("not JSON")])
def test_no_network_names_places_offline(geo, tmp_path, error):
    calls = []

    def fetch(url):
        calls.append(url)
        raise error

    online = OnlineGeocoder(tmp_path / "online.json", fetch, min_interval=0)
    items = [photo(f"{n}.jpg", (18.5204 + n / 10, 73.8567)) for n in range(5)]
    found = resolve_places(items, empty_overrides(), geo, online, None)
    assert all(p is not None and p.source is PlaceSource.AUTO for p in found.values())
    assert len(calls) == 1  # a slow network is waited for once, not once per photo
