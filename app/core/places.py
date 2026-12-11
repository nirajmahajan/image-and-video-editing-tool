"""Where a photo was taken: user overrides, the file's own location, GPS lookup, or a nearby photo."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from app import __version__
from app.core.dates import CaptureDate
from app.core.exiftool import ExifTool, ExifToolError
from app.core.probe import Probe

log = logging.getLogger(__name__)
StampField = Literal["place", "date", "owner", "caption"]
BORROW_WINDOW = timedelta(hours=2)
_NO_PLACE = "No suitable location in Geolocation database"
_SAVE_EVERY_S = 5.0  # writing the whole cache after each of thousands of places would take longer than finding them
_ONLINE_TIMEOUT_S = 10
_ONLINE_RETRY_S = 60.0  # after a lookup failed, how long the rest of the photos go without


class PlaceSource(StrEnum):
    PHOTO = "photo"
    FOLDER = "folder"
    SESSION = "session"
    FILE = "file"
    AUTO = "auto"
    ONLINE = "online"
    BORROWED = "borrowed"


@dataclass(frozen=True)
class Place:
    text: str
    source: PlaceSource
    city: str | None = None
    region: str | None = None
    country: str | None = None
    country_code: str | None = None


@dataclass
class FieldOverrides:
    photo: dict[str, str] = field(default_factory=dict)  # file content SHA-256 → value
    folder: dict[Path, str] = field(default_factory=dict)
    session: str | None = None  # None: automatic


Overrides = dict[StampField, FieldOverrides]


def empty_overrides() -> Overrides:
    return {name: FieldOverrides() for name in ("place", "date", "owner", "caption")}


def resolve_override(fo: FieldOverrides, path: Path, content_hash: str | None) -> tuple[str, PlaceSource] | None:
    """The photo's own value, else its nearest folder's up the tree, else the session's."""
    if content_hash and content_hash in fo.photo:
        return fo.photo[content_hash], PlaceSource.PHOTO
    for folder in path.parents:
        if folder in fo.folder:
            return fo.folder[folder], PlaceSource.FOLDER
    if fo.session is not None:
        return fo.session, PlaceSource.SESSION
    return None


def content_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class OverrideStore:
    """Overrides remembered per input folder, kept in the app's own data folder."""

    def __init__(self, app_dir: Path) -> None:
        self._dir = app_dir / "overrides"

    def _file(self, input_root: Path) -> Path:
        key = hashlib.sha256(str(input_root.resolve()).encode("utf-8")).hexdigest()[:16]
        return self._dir / f"{key}.json"

    def load(self, input_root: Path) -> Overrides:
        root = input_root.resolve()
        try:
            fields = json.loads(self._file(input_root).read_text(encoding="utf-8"))["fields"]
            return empty_overrides() | {name: FieldOverrides(
                photo=dict(data["photo"]),
                folder={root / rel: text for rel, text in data["folder"].items()},
                session=data["session"],
            ) for name, data in fields.items()}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, LookupError, AttributeError):  # cut short by a power failure
            log.warning("What was remembered for %s could not be read", root, exc_info=True)
        return empty_overrides()

    def save(self, input_root: Path, o: Overrides) -> None:
        root = input_root.resolve()
        fields = {
            name: {
                "photo": fo.photo,
                "folder": {_relative(f.resolve(), root): text for f, text in fo.folder.items()},
                "session": fo.session,
            }
            for name, fo in o.items()
        }
        file = self._file(input_root)
        file.parent.mkdir(parents=True, exist_ok=True)
        part = file.with_suffix(".part")
        part.write_text(json.dumps({"input_root": str(root), "fields": fields}, ensure_ascii=False, indent=1),
                        encoding="utf-8")
        part.replace(file)


def _relative(folder: Path, root: Path) -> str:
    """`folder` from `root`, or in full when it is elsewhere: in an input since removed, or on another drive."""
    return (folder.relative_to(root) if folder.is_relative_to(root) else folder).as_posix()


class _JsonCache:
    """A dictionary kept in a file. The file only saves time, so one that cannot be read or written is done without."""

    def __init__(self, path: Path | None) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._data: dict[str, Any] = {}
        self._unsaved = False
        self._saved_at = time.monotonic()
        try:
            stored = json.loads(path.read_text(encoding="utf-8")) if path and path.exists() else {}
            self._data = {k: v for k, v in stored.items() if v is None or isinstance(v, dict)}
        except (OSError, ValueError, AttributeError):
            log.warning("%s could not be read", path, exc_info=True)

    def get(self, key: str) -> Any:
        return self._data.get(key)

    def __contains__(self, key: str) -> bool:
        return key in self._data

    def put(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = value
            self._unsaved = True
        if time.monotonic() - self._saved_at >= _SAVE_EVERY_S:
            self.save()

    def save(self) -> None:
        with self._lock:
            if not self._path or not self._unsaved:
                return
            self._unsaved = False
            self._saved_at = time.monotonic()
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                part = self._path.with_suffix(".part")
                part.write_text(json.dumps(self._data, ensure_ascii=False), encoding="utf-8")
                part.replace(self._path)
            except OSError:
                log.warning("%s could not be saved", self._path, exc_info=True)


def _key(lat: float, lon: float) -> str:
    return f"{lat:.3f},{lon:.3f}"


def _place(source: PlaceSource, found: Mapping[str, Any] | None) -> Place | None:
    if not found or not found.get("city"):
        return None
    return Place(text=found["city"], source=source, city=found["city"], region=found.get("region"),
                 country=found.get("country"), country_code=found.get("country_code"))


class Geolocator:
    """Offline reverse geocoding with ExifTool's database of places with 500+ people."""

    def __init__(self, et: ExifTool, geo_dir: Path, cache_file: Path | None = None) -> None:
        self._et = et
        self._geo_dir = geo_dir
        self._cache = _JsonCache(cache_file)

    def lookup(self, lat: float, lon: float) -> Place | None:
        key = _key(lat, lon)
        if key not in self._cache:
            self._cache.put(key, self._query(lat, lon))
        return _place(PlaceSource.AUTO, self._cache.get(key))

    def save(self) -> None:
        """Keeps what was found for the next start."""
        self._cache.save()

    def _query(self, lat: float, lon: float) -> dict[str, Any] | None:
        try:
            out = self._et.run(
                "-api", f"GeoDir={self._geo_dir}", "-api", f"geolocation={lat},{lon},num=5",
                "-api", "GeolocMaxDist=10", "-j", "-G3", "-n", "-Geolocation*", str(self._geo_dir / "README"),
            )
        except ExifToolError as e:
            if _NO_PLACE in str(e):
                return None
            raise
        tags = json.loads(out)[0]
        rows = {k.split(":")[0] for k in tags if k.endswith(":GeolocationCity")}
        best = max(rows, key=lambda g: (tags.get(f"{g}:GeolocationPopulation") or 0, g == "Main"))
        return {
            "city": tags.get(f"{best}:GeolocationCity"),
            "region": tags.get(f"{best}:GeolocationRegion"),
            "country": tags.get(f"{best}:GeolocationCountry"),
            "country_code": tags.get(f"{best}:GeolocationCountryCode"),
        }


def _nominatim(url: str) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"User-Agent": f"image-and-video-editing-tool/{__version__}"})
    with urllib.request.urlopen(request, timeout=_ONLINE_TIMEOUT_S) as response:
        return json.loads(response.read().decode("utf-8"))


class OnlineGeocoder:
    """OpenStreetMap Nominatim: names landmarks and neighbourhoods. Off unless the user turns it on.

    Without a network it finds nothing, and the caller's offline database names the place instead.
    """

    def __init__(self, cache_file: Path | None = None, fetch: Callable[[str], dict[str, Any]] = _nominatim,
                 min_interval: float = 1.0) -> None:
        self._cache = _JsonCache(cache_file)
        self._fetch = fetch
        self._min_interval = min_interval
        self._last = 0.0
        self._retry_at = 0.0
        self._lock = threading.Lock()

    def lookup(self, lat: float, lon: float) -> Place | None:
        key = _key(lat, lon)
        if key not in self._cache and time.monotonic() >= self._retry_at:
            try:
                self._cache.put(key, self._query(*map(float, key.split(","))))
            except (OSError, ValueError, AttributeError) as e:  # no network, or an answer that is not a place
                log.warning("No online place names for now: %s", e)
                self._retry_at = time.monotonic() + _ONLINE_RETRY_S
        return _place(PlaceSource.ONLINE, self._cache.get(key))

    def save(self) -> None:
        """Keeps what was found for the next start."""
        self._cache.save()

    def _query(self, lat: float, lon: float) -> dict[str, Any] | None:
        with self._lock:
            wait = self._last + self._min_interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            query = urllib.parse.urlencode(
                {"format": "jsonv2", "lat": lat, "lon": lon, "zoom": 16, "accept-language": "en"})
            try:
                data = self._fetch(f"https://nominatim.openstreetmap.org/reverse?{query}")
            finally:
                self._last = time.monotonic()
        address = data.get("address") or {}
        town = next((address[k] for k in ("city", "town", "village", "municipality", "county") if k in address),
                    None)
        spot = data.get("name") or address.get("suburb") or address.get("neighbourhood")
        city = f"{spot}, {town}" if spot and town and spot != town else (spot or town)
        if not city:
            return None
        return {"city": city, "region": address.get("state"), "country": address.get("country"),
                "country_code": (address.get("country_code") or "").upper() or None}


def file_place(p: Probe) -> Place | None:
    """A location already written into the file's IPTC or XMP fields."""
    t = p.tags
    city = t.get("IPTC:City") or t.get("XMP-photoshop:City")
    sub = t.get("IPTC:Sub-location") or t.get("XMP-iptcCore:Location")
    name = f"{sub}, {city}" if sub and city and sub != city else (sub or city)
    if not name:
        return None
    return Place(
        text=str(name), source=PlaceSource.FILE, city=str(name),
        region=t.get("IPTC:Province-State") or t.get("XMP-photoshop:State"),
        country=t.get("IPTC:Country-PrimaryLocationName") or t.get("XMP-photoshop:Country"),
        country_code=(_two_letter(t.get("XMP-iptcCore:CountryCode"))
                      or _two_letter(t.get("IPTC:Country-PrimaryLocationCode"))),
    )


def _two_letter(code: object) -> str | None:
    """ISO 3166 two-letter codes, the kind the place database and the home-country setting use."""
    text = str(code).strip().upper() if code is not None else ""
    return text if len(text) == 2 else None


def place_tags(p: Place) -> dict[str, str]:
    """IPTC and XMP location fields holding `p`; fields it lacks are cleared so no stale level is left behind.

    The country code goes to XMP only: IPTC's field takes three-letter codes, and the place database has two.
    """
    values = {"city": p.city or p.text, "region": p.region or "", "country": p.country or "",
              "code": p.country_code or "", "sub": ""}
    fields = {
        "city": ("IPTC:City", "XMP-photoshop:City"),
        "region": ("IPTC:Province-State", "XMP-photoshop:State"),
        "country": ("IPTC:Country-PrimaryLocationName", "XMP-photoshop:Country"),
        "code": ("XMP-iptcCore:CountryCode",),
        "sub": ("IPTC:Sub-location", "XMP-iptcCore:Location"),
    }
    return {tag: values[name] for name, tags in fields.items() for tag in tags}


def format_place(p: Place, home_country: str | None) -> str:
    """`Place, Region` at home and `Place, Country` abroad, without repeated levels."""
    abroad = p.country_code is not None and home_country is not None and p.country_code != home_country
    parts = [p.city, p.country if abroad else p.region]
    unique = [x for i, x in enumerate(parts) if x and x not in parts[:i]]
    return ", ".join(str(x) for x in unique) or p.text


def _complete_from_batch(places: dict[Path, Place | None]) -> None:
    """A town a file names without its region takes the region and country the batch's other photos give that town,
    so one town has one name; a name the batch finds in two regions is left as the file has it."""
    levels: dict[str, set[tuple[str, str | None, str | None]]] = defaultdict(set)
    for p in places.values():
        if p and p.source in (PlaceSource.FILE, PlaceSource.AUTO, PlaceSource.ONLINE) and p.city and p.region:
            levels[_folded(p.city)].add((p.region, p.country, p.country_code))
    for path, p in places.items():
        if p is None or p.source is not PlaceSource.FILE or p.region or not p.city:
            continue
        found = levels.get(_folded(p.city), set())
        if len(found) != 1:
            continue
        region, country, code = next(iter(found))
        if p.country_code is None or code is None or p.country_code == code:
            places[path] = replace(p, region=region, country=p.country or country, country_code=p.country_code or code)


def _folded(text: str) -> str:
    return " ".join(text.split()).casefold()


def _naive(d: CaptureDate) -> datetime:
    return d.value.replace(tzinfo=None)


def resolve_places(
    items: list[tuple[Path, str | None, Probe, CaptureDate | None]],
    overrides: Overrides,
    geo: Geolocator,
    online: OnlineGeocoder | None,
    home_country: str | None,
) -> dict[Path, Place | None]:
    """Place per photo, in the design's order: overrides, the file's own place, GPS lookup, borrowing."""
    places: dict[Path, Place | None] = {}
    from_gps: list[tuple[datetime, Place]] = []
    for path, digest, p, date in items:
        chosen = resolve_override(overrides["place"], path, digest)
        if chosen:
            places[path] = Place(text=chosen[0], source=chosen[1])
            if p.gps and date:  # it lends the place it shows, so a borrower matches the photos around it
                from_gps.append((_naive(date), places[path]))
            continue
        place = file_place(p)
        if place is None and p.gps:
            place = (online.lookup(*p.gps) if online else None) or geo.lookup(*p.gps)
            if place and date:
                from_gps.append((_naive(date), place))
        places[path] = place
    for path, _digest, p, date in items:
        if places[path] is None and not p.gps and date and from_gps:
            when, near = min(from_gps, key=lambda g: abs(g[0] - _naive(date)))
            if abs(when - _naive(date)) <= BORROW_WINDOW:
                places[path] = Place(near.text, PlaceSource.BORROWED, near.city, near.region, near.country,
                                     near.country_code)
    _complete_from_batch(places)
    codes = [p.country_code for p in places.values() if p and p.country_code]
    home = home_country or (Counter(codes).most_common(1)[0][0] if codes else None)
    return {
        path: p if p is None or p.source in (PlaceSource.PHOTO, PlaceSource.FOLDER, PlaceSource.SESSION)
        else Place(format_place(p, home), p.source, p.city, p.region, p.country, p.country_code)
        for path, p in places.items()
    }
