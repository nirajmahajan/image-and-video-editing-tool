from __future__ import annotations

import sqlite3
import threading
from collections.abc import Generator
from contextlib import closing
from pathlib import Path

import pytest

from app.core import place_index
from app.core.exiftool import ExifToolError
from app.core.place_index import PlaceIndex

FAKE_DUMP = [
    "Geolocation database:",
    "City,Region,Subregion,CountryCode,Country,TimeZone,FeatureCode,Population,Latitude,Longitude,AltNames",
    "Lonavla,Maharashtra,Pune Division,IN,India,Asia/Kolkata,PPL,59000,18.7528,73.4058,Lonauli,Lonavala,Lonavla",
    "Kamshet, Station,Maharashtra,Pune Division,IN,India,Asia/Kolkata,PPL,8000,18.76,73.55",
]


@pytest.fixture(scope="module")
def index_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The index of the real bundled database, built once for this module."""
    file = tmp_path_factory.mktemp("place_index") / "places.sqlite"
    PlaceIndex(file).build()
    return file


@pytest.fixture(scope="module")
def index(index_file: Path) -> PlaceIndex:
    return PlaceIndex(index_file)


@pytest.fixture
def dumps(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Counts dumps of the place database, each listing FAKE_DUMP instead of running ExifTool."""
    calls: list[int] = []

    def fake_rows() -> Generator[list[str]]:
        calls.append(1)
        yield from (line.split(",") for line in FAKE_DUMP)

    monkeypatch.setattr(place_index, "_rows", fake_rows)
    monkeypatch.setattr(place_index, "source_key", lambda: "first")
    return calls


def test_start_of_a_home_town_name_finds_it_first(index: PlaceIndex) -> None:
    assert index.search("pun", "IN")[0] == "Pune, Maharashtra"
    assert index.search("Lonav", "IN")[0] == "Lonavla, Maharashtra"


def test_alternate_name_finds_the_town(index: PlaceIndex) -> None:
    assert "Lonavla, Maharashtra" in index.search("lonavala", "IN")


def test_accents_case_and_spaces_are_ignored(index: PlaceIndex) -> None:
    assert "Talegaon Dābhāde, Maharashtra" in index.search("talegaon dabhade", "IN")
    assert "Talegaon Dābhāde, Maharashtra" in index.search("  TALEGAON   Dabhade", "IN")


def test_later_word_of_a_name_finds_the_town(index: PlaceIndex) -> None:
    assert index.search("blair", "IN")[0] == "Port Blair, Andaman and Nicobar"


def test_home_country_comes_first(index: PlaceIndex, index_file: Path) -> None:
    with closing(sqlite3.connect(index_file)) as db:
        regions = {name for (name,) in db.execute("SELECT name FROM regions WHERE code = 'IN'")}
    at_home = [text.rsplit(", ", 1)[-1] in regions for text in index.search("par", "IN", limit=100)]
    assert True in at_home and False in at_home
    assert at_home == sorted(at_home, reverse=True)
    assert "Paris, France" in index.search("paris", "IN")


def test_towns_with_the_same_text_are_shown_once(index: PlaceIndex) -> None:
    found = index.search("ajani khurd", "IN")
    assert found == ["Ajani Khurd, Maharashtra"]


def test_spellings_differing_only_in_accents_show_once_and_plain(index: PlaceIndex) -> None:
    found = index.search("mahabaleshwar", "IN")
    assert [t for t in found if t.startswith("Mah")] == ["Mahabaleshwar, Maharashtra"]


def test_text_after_a_comma_narrows_by_region(index: PlaceIndex) -> None:
    found = index.search("pune,ma", "IN")
    assert found and found[0] == "Pune, Maharashtra" and all(t.startswith("Pune, Ma") for t in found)
    assert index.search("Mahabaleshwar, Maharashtra", "IN") == ["Mahabaleshwar, Maharashtra"]
    assert index.search("pune, nowhere", "IN") == []


def test_too_short_text_or_missing_index_finds_nothing(index: PlaceIndex, tmp_path: Path) -> None:
    assert index.search("p", "IN") == []
    assert index.search(" P ", "IN") == []
    missing = PlaceIndex(tmp_path / "places.sqlite")
    assert not missing.ready
    assert missing.search("pune", "IN") == []


def test_build_keeps_a_current_file(index_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_dump() -> Generator[list[str]]:
        raise AssertionError("dumped the database again")

    monkeypatch.setattr(place_index, "_rows", no_dump)
    fresh = PlaceIndex(index_file)
    assert fresh.ready
    fresh.build()


def test_build_reruns_the_dump_only_when_the_database_changes(
    dumps: list[int], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "places.sqlite"
    index = PlaceIndex(file)
    index.build()
    index.build()
    assert len(dumps) == 1 and index.ready
    monkeypatch.setattr(place_index, "source_key", lambda: "second")
    assert not index.ready
    index.build()
    assert len(dumps) == 2 and index.ready
    assert list(tmp_path.iterdir()) == [file]


def test_corrupt_file_is_rebuilt(dumps: list[int], tmp_path: Path) -> None:
    file = tmp_path / "places.sqlite"
    file.write_bytes(b"not a database" * 100)
    index = PlaceIndex(file)
    assert not index.ready
    index.build()
    assert len(dumps) == 1 and index.ready


def test_rows_shifted_by_a_comma_in_a_name_are_skipped(dumps: list[int], tmp_path: Path) -> None:
    index = PlaceIndex(tmp_path / "places.sqlite")
    index.build()
    assert index.search("lonauli", "IN") == ["Lonavla, Maharashtra"]
    assert index.search("kamshet", "IN") == []


def test_built_on_another_thread_searched_on_this_one(dumps: list[int], tmp_path: Path) -> None:
    index = PlaceIndex(tmp_path / "places.sqlite")
    worker = threading.Thread(target=index.build)
    worker.start()
    worker.join()
    assert index.search("lonavla", "IN") == ["Lonavla, Maharashtra"]


def test_failed_build_leaves_no_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def broken_rows() -> Generator[list[str]]:
        yield FAKE_DUMP[2].split(",")
        raise ExifToolError("ExifTool could not list the place database")

    monkeypatch.setattr(place_index, "_rows", broken_rows)
    index = PlaceIndex(tmp_path / "places.sqlite")
    with pytest.raises(ExifToolError):
        index.build()
    assert not index.ready
    assert list(tmp_path.iterdir()) == []
