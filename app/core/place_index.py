"""Town suggestions for typed place names, from an index of ExifTool's bundled place database."""

from __future__ import annotations

import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata
from collections.abc import Generator
from contextlib import closing
from pathlib import Path

from app.core.exiftool import ExifToolError
from app.core.places import Place, PlaceSource, format_place
from app.tools import exiftool_cmd, geo_dir

_FORMAT = "1"
_BATCH = 5000
_COUNTRY_CODE = re.compile(r"[A-Z]{2}")
_WORD_START = re.compile(r"(?<=[^\w'’‘`])\w")
_MAIN, _OTHER = 0, 1
_SCHEMA = """
PRAGMA journal_mode = OFF;
PRAGMA synchronous = OFF;
PRAGMA cache_size = -8192;
CREATE TABLE meta (name TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
CREATE TABLE countries (code TEXT PRIMARY KEY, name TEXT) WITHOUT ROWID;
CREATE TABLE regions (id INTEGER PRIMARY KEY, name TEXT, code TEXT);
CREATE TABLE places (id INTEGER PRIMARY KEY, city TEXT, region INTEGER);
CREATE TABLE keys (
    key TEXT, place INTEGER, kind INTEGER, code TEXT, population INTEGER, PRIMARY KEY (key, place)
) WITHOUT ROWID;
"""
# Ranks on the keys table alone, so a short prefix's thousands of keys need no lookups into the other tables.
_SEARCH = """
SELECT p.city, r.name, c.name, r.code
FROM (
    SELECT place, kind, code, population FROM keys WHERE key >= :low AND key < :high
    ORDER BY code = :home DESC, kind, population DESC, place LIMIT :cap
) AS k
JOIN places p ON p.id = k.place JOIN regions r ON r.id = p.region JOIN countries c ON c.code = r.code
ORDER BY k.code = :home DESC, k.kind, k.population DESC, k.place
"""


_MOST_ROWS = 2000  # a keystroke's search stops here; towns past the largest 2000 named so are not offered


def _fold(text: str) -> str:
    """`text` as names are matched: accents dropped, case folded, spaces collapsed."""
    if not text.isascii():
        text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(text.casefold().split())


def source_key() -> str:
    """Identifies the bundled database files, so an index built from other ones is rebuilt."""
    stats = [(geo_dir() / name).stat() for name in ("Geolocation.dat", "AltNames.dat")]
    return " ".join([_FORMAT, *(f"{s.st_size}:{s.st_mtime_ns}" for s in stats)])


def _rows() -> Generator[list[str]]:
    """The bundled database's lines, streamed from ExifTool as their comma-separated fields."""
    with subprocess.Popen(
        [*exiftool_cmd(), "-api", f"GeoDir={geo_dir()}", "-listgeo"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    ) as proc:
        assert proc.stdout and proc.stderr
        for line in proc.stdout:
            yield line.rstrip("\r\n").split(",")
        error = proc.stderr.read().strip()
    if proc.returncode:
        raise ExifToolError(f"ExifTool could not list the place database: {error}")


def _keys(city: str, alt_names: list[str]) -> dict[str, int]:
    """A place's match keys: its main name, its alternate names and every later word start of its main name."""
    main = _fold(city)
    keys = {main: _MAIN}
    for name in alt_names:
        keys.setdefault(_fold(name), _OTHER)
    for word in _WORD_START.finditer(main):
        keys.setdefault(main[word.start():], _OTHER)
    keys.pop("", None)
    return keys


def _fill(db: sqlite3.Connection) -> None:
    """Writes every well-formed row of the bundled database into the empty tables of `db`."""
    countries: dict[str, str] = {}
    regions: dict[tuple[str, str], int] = {}
    places: list[tuple[int, str, int]] = []
    keys: list[tuple[str, int, int, str, int]] = []
    # Closed on failure too, so ExifTool is not left blocked on a full pipe.
    with closing(_rows()) as rows:
        for place_id, fields in enumerate(rows):
            # A comma inside a name shifts the columns; the country code is the field that shows it.
            if len(fields) < 10 or not _COUNTRY_CODE.fullmatch(fields[3]):
                continue
            city, region, _subregion, code, country, _zone, _feature, population = fields[:8]
            countries[code] = country
            region_id = regions.setdefault((region, code), len(regions))
            size = int(population) if population.isdecimal() else 0
            places.append((place_id, city, region_id))
            keys.extend((key, place_id, kind, code, size) for key, kind in _keys(city, fields[10:]).items())
            if len(places) >= _BATCH:
                _insert(db, places, keys)
    _insert(db, places, keys)
    if not countries:
        raise ExifToolError("ExifTool listed no places")
    db.executemany("INSERT INTO countries VALUES (?, ?)", countries.items())
    db.executemany("INSERT INTO regions VALUES (?, ?, ?)", ((i, name, code) for (name, code), i in regions.items()))


def _insert(db: sqlite3.Connection, places: list[tuple[int, str, int]],
            keys: list[tuple[str, int, int, str, int]]) -> None:
    db.executemany("INSERT INTO places VALUES (?, ?, ?)", places)
    db.executemany("INSERT INTO keys VALUES (?, ?, ?, ?, ?)", keys)
    places.clear()
    keys.clear()


def _replace(part: Path, file: Path) -> None:
    """Moves `part` over `file`, waiting out a reader that has `file` open on Windows."""
    for attempt in range(50):
        try:
            os.replace(part, file)
            return
        except PermissionError:
            if attempt == 49:
                raise
            time.sleep(0.1)


class PlaceIndex:
    """Towns from the bundled place database, searchable by the start of any of their names."""

    def __init__(self, file: Path) -> None:
        self._file = file
        self._built_from: str | None = None
        self._lock = threading.Lock()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(f"{self._file.resolve().as_uri()}?mode=ro", uri=True)

    def _stored_key(self) -> str | None:
        """The source key the index file was built from; None when it is missing or unreadable."""
        try:
            with closing(self._connect()) as db:
                row = db.execute("SELECT value FROM meta WHERE name = 'source'").fetchone()
        except sqlite3.DatabaseError:
            return None
        return row[0] if row else None

    @property
    def ready(self) -> bool:
        """Whether an index file built from the current bundled database exists."""
        key = source_key()
        if self._built_from != key:
            self._built_from = self._stored_key()
        return self._built_from == key

    def build(self) -> None:
        """Builds the index file from the bundled database unless the file is already current."""
        with self._lock:
            key = source_key()
            if self._stored_key() == key:
                self._built_from = key
                return
            self._file.parent.mkdir(parents=True, exist_ok=True)
            part = self._file.with_name(f"{self._file.name}.{os.getpid()}.part")
            part.unlink(missing_ok=True)
            try:
                with closing(sqlite3.connect(part)) as db:
                    db.executescript(_SCHEMA)
                    _fill(db)
                    db.execute("INSERT INTO meta VALUES ('source', ?)", (key,))
                    db.commit()
                    db.execute("VACUUM")
                _replace(part, self._file)
            finally:
                part.unlink(missing_ok=True)
            self._built_from = key

    def search(self, text: str, home_country: str | None, limit: int = 6) -> list[str]:
        """Display texts of towns with a name starting with `text`: home first, then main names, then the largest.

        Text after a comma narrows the towns by the region and country shown after the name."""
        typed = _fold(", ".join(part.strip() for part in text.split(",")))
        prefix = typed.split(",")[0].strip()
        if len(prefix) < 2 or not self.ready:
            return []
        query = {"low": prefix, "high": prefix + "\U0010ffff", "home": home_country, "cap": limit * 4}
        with closing(self._connect()) as db:
            while True:
                rows = db.execute(_SEARCH, query).fetchall()
                # Spellings that differ only in accents are one town to the reader; the plain one is kept.
                texts: dict[str, str] = {}
                for city, region, country, code in rows:
                    text = format_place(Place(text=city, source=PlaceSource.AUTO, city=city, region=region or None,
                                              country=country or None, country_code=code), home_country)
                    key = _fold(text)
                    if "," in typed and not key.startswith(typed):
                        continue
                    if key not in texts or text.isascii() and not texts[key].isascii():
                        texts[key] = text
                # One town matches once per key, and some towns share a name, so a full page can repeat texts.
                if len(texts) >= limit or len(rows) < query["cap"] or query["cap"] == _MOST_ROWS:
                    return list(texts.values())[:limit]
                query["cap"] = min(query["cap"] * 4, _MOST_ROWS)
