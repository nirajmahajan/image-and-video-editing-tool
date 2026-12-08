"""The ways the workspace groups one session's photos: by time, by folder and by place."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from app.core.dates import MONTHS, CaptureDate, format_date
from app.core.places import FieldOverrides, PlaceSource
from app.workspace.prefs import same_place

if TYPE_CHECKING:
    from app.workspace.session import PhotoInfo

GROUP_GAP = timedelta(hours=3)
FOUND = frozenset({PlaceSource.FILE, PlaceSource.AUTO, PlaceSource.ONLINE, PlaceSource.BORROWED})
SetBy = Literal["This folder", "Folder above", "All photos", "GPS", "Several", "Not set"]


@dataclass(frozen=True)
class SourceGroup:
    """A folder added to the session, or the photos picked one by one from one folder."""

    folder: Path
    paths: tuple[Path, ...]
    picked: bool
    photos: int


def source_groups(inputs: Sequence[Path], roots: Sequence[Path],
                  photos: Sequence[PhotoInfo]) -> tuple[SourceGroup, ...]:
    """`roots[i]` is `inputs[i]` when that is a folder, else the folder holding it."""
    groups: dict[tuple[Path, bool], list[Path]] = {}
    for item, root in zip(inputs, roots, strict=True):
        groups.setdefault((root, item != root), []).append(item)
    out = []
    for (folder, picked), paths in groups.items():
        if picked:
            chosen = set(paths)
            n = sum(1 for p in photos if p.src in chosen or p.key in chosen)
        else:
            n = sum(1 for p in photos if p.src.is_relative_to(folder))
        out.append(SourceGroup(folder, tuple(paths), picked, n))
    return tuple(out)


def _when(d: CaptureDate) -> datetime:
    return d.value.replace(tzinfo=None)


@dataclass(frozen=True)
class TimeGroup:
    day: date | None  # None: the photos with no date, always last
    start: datetime | None
    end: datetime | None
    photos: tuple[Path, ...]


def timeline(photos: Sequence[PhotoInfo], gap: timedelta = GROUP_GAP) -> tuple[TimeGroup, ...]:
    """Oldest first; a gap of `gap` or more between neighbours starts a new group."""
    dated = sorted((p for p in photos if p.date), key=lambda p: (_when(p.date), str(p.src)))  # type: ignore[arg-type]
    groups: list[list[PhotoInfo]] = []
    for p in dated:
        if groups and _when(p.date) - _when(groups[-1][-1].date) < gap:  # type: ignore[arg-type]
            groups[-1].append(p)
        else:
            groups.append([p])
    out = [TimeGroup(_when(g[0].date).date(), _when(g[0].date), _when(g[-1].date),  # type: ignore[arg-type]
                     tuple(p.src for p in g)) for g in groups]
    undated = tuple(p.src for p in photos if not p.date)
    if undated:
        out.append(TimeGroup(None, None, None, undated))
    return tuple(out)


WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def day_title(day: date) -> str:
    """`Saturday 2 November 2024`, in English whatever the computer's language."""
    return f"{WEEKDAYS[day.weekday()]} {day.day} {MONTHS[day.month - 1]} {day.year}"


def time_span(start: datetime, end: datetime) -> str:
    """`9:14 – 9:52`, or one time when both are the same minute."""
    a, b = f"{start.hour}:{start.minute:02}", f"{end.hour}:{end.minute:02}"
    return a if a == b else f"{a} – {b}"


def date_range(first: CaptureDate, last: CaptureDate, fmt: str) -> str:
    """`1–3 Nov 2024`, `28 Oct – 3 Nov 2024` or both dates in full, as short as the format allows."""
    a, b = first.value, last.value
    if a.date() == b.date():
        return format_date(first, fmt)
    if fmt in ("8 Aug 2024", "8 August 2024"):
        month = (lambda m: MONTHS[m - 1][:3]) if fmt == "8 Aug 2024" else (lambda m: MONTHS[m - 1])
        if (a.year, a.month) == (b.year, b.month):
            return f"{a.day}–{b.day} {month(a.month)} {a.year}"
        if a.year == b.year:
            return f"{a.day} {month(a.month)} – {b.day} {month(b.month)} {a.year}"
    return f"{format_date(first, fmt)} – {format_date(last, fmt)}"


@dataclass(frozen=True)
class FolderRow:
    path: Path
    name: str
    count: int
    place_label: str
    set_by: SetBy
    dates: str
    children: tuple[FolderRow, ...]
    places: tuple[tuple[str, int], ...]  # what the stamps inside will say, most used first
    without_place: int


def home_country(photos: Iterable[PhotoInfo], chosen: str | None) -> str | None:
    """The home country chosen in the settings, else the one most of the photos' places are in."""
    if chosen:
        return chosen
    counts: dict[str, int] = defaultdict(int)
    for p in photos:
        if p.place and p.place.country_code:
            counts[p.place.country_code] += 1
    return max(counts, key=counts.__getitem__) if counts else None


def places_used(photos: Iterable[PhotoInfo]) -> tuple[tuple[str, int], ...]:
    """Each place the photos' stamps will show, with its photo count, most used first."""
    counts: dict[str, int] = {}
    for p in photos:
        if p.place:
            counts[p.place.text] = counts.get(p.place.text, 0) + 1
    return tuple(sorted(counts.items(), key=lambda kv: -kv[1]))


def places_label(used: Sequence[tuple[str, int]], without_place: int = 0) -> str:
    """`Pune, Maharashtra`, or `Pune, Maharashtra + 2 more` when the photos get several places.

    Photos left with no place count as one more, so a folder never reads as fully placed when it is not.
    """
    if not used:
        return "No place"
    more = len(used) - 1 + bool(without_place)
    return used[0][0] + (f" + {more} more" if more else "")


def folder_rows(photos: Sequence[PhotoInfo], roots: Iterable[Path], places: FieldOverrides,
                date_fmt: str) -> tuple[FolderRow, ...]:
    """One tree per input folder, holding only folders with photos somewhere inside."""
    by_folder: dict[Path, list[PhotoInfo]] = defaultdict(list)
    for p in photos:
        by_folder[p.src.parent].append(p)

    def inside(folder: Path) -> list[PhotoInfo]:
        return [p for f, ps in by_folder.items() if f == folder or folder in f.parents for p in ps]

    def row(folder: Path, root: Path) -> FolderRow | None:
        mine = inside(folder)
        if not mine:
            return None
        kids = sorted({(folder / f.relative_to(folder).parts[0]) for f in by_folder
                       if folder in f.parents}, key=lambda f: f.name.casefold())
        used, without = places_used(mine), sum(1 for p in mine if not p.place)
        label, by = _folder_place(folder, root, mine, places, used, without)
        dates = sorted((p.date for p in mine if p.date), key=_when)
        return FolderRow(folder, folder.name, len(mine), label, by,
                         date_range(dates[0], dates[-1], date_fmt) if dates else "",
                         tuple(r for k in kids if (r := row(k, root))), used, without)

    unique_roots = sorted({r for r in roots}, key=str)
    return tuple(r for root in unique_roots if (r := row(root, root)))


def _folder_place(folder: Path, root: Path, mine: list[PhotoInfo], places: FieldOverrides,
                  used: Sequence[tuple[str, int]], without_place: int) -> tuple[str, SetBy]:
    """The folder's own or inherited place; otherwise the places its photos will actually get."""
    if folder in places.folder:
        return places.folder[folder], "This folder"
    for above in folder.parents:
        if above in places.folder:
            return places.folder[above], "Folder above"
        if above == root:
            break
    sources = {p.place.source if p.place else None for p in mine}
    if sources == {None}:
        return "No place", "Not set"
    if sources <= FOUND | {None}:
        return places_label(used, without_place), "GPS"
    if sources == {PlaceSource.SESSION}:
        return mine[0].place.text, "All photos"  # type: ignore[union-attr]
    return places_label(used, without_place), "Several"


@dataclass(frozen=True)
class PlaceGroup:
    text: str
    kind: Literal["found", "yours"]
    photos: tuple[Path, ...]
    guessed: tuple[Path, ...]
    note: str


@dataclass(frozen=True)
class PlaceGroups:
    found: tuple[PlaceGroup, ...]
    yours: tuple[PlaceGroup, ...]
    none: tuple[Path, ...]


def place_groups(photos: Sequence[PhotoInfo], places: FieldOverrides, saved: Sequence[str]) -> PlaceGroups:
    """Places found in the photos, then the ones the user set, then the photos with none; each list in time order.

    The same name can appear in both lists: one holds the photos that found it, the other those the user gave it.
    """
    found: dict[str, list[PhotoInfo]] = defaultdict(list)
    yours: dict[str, list[PhotoInfo]] = defaultdict(list)
    for p in photos:
        if p.place:
            (found if p.place.source in FOUND else yours)[p.place.text].append(p)

    def first_seen(item: tuple[str, list[PhotoInfo]]) -> tuple[int, datetime, str]:
        text, members = item
        dated = [_when(p.date) for p in members if p.date]
        return (0, min(dated), text) if dated else (1, datetime.max, text)

    found_groups = tuple(
        PlaceGroup(text, "found", tuple(p.src for p in ms),
                   tuple(p.src for p in ms if p.place.source is PlaceSource.BORROWED),  # type: ignore[union-attr]
                   _found_note(ms))
        for text, ms in sorted(found.items(), key=first_seen))
    your_groups = [PlaceGroup(text, "yours", tuple(p.src for p in ms), (), _your_note(ms, places))
                   for text, ms in sorted(yours.items(), key=first_seen)]
    for text in saved:
        if not any(same_place(text, g.text) for g in your_groups):
            your_groups.append(PlaceGroup(text, "yours", (), (), "Saved earlier"))
    return PlaceGroups(found_groups, tuple(your_groups), tuple(p.src for p in photos if not p.place))


def _found_note(members: list[PhotoInfo]) -> str:
    sources = {p.place.source for p in members}  # type: ignore[union-attr]
    if sources == {PlaceSource.BORROWED}:
        return "Guessed from a nearby photo"
    return "Saved in the photos" if sources == {PlaceSource.FILE} else "From GPS"


def _your_note(members: list[PhotoInfo], places: FieldOverrides) -> str:
    sources = {p.place.source for p in members}  # type: ignore[union-attr]
    if sources == {PlaceSource.PHOTO}:
        return "Photos you picked"
    if sources == {PlaceSource.SESSION}:
        return "All photos"
    if sources == {PlaceSource.FOLDER}:
        folders = {next(f for f in p.src.parents if f in places.folder) for p in members}
        if len(folders) == 1:
            return f"Folder “{folders.pop().name}”"
    return "Several ways"


def devices(photos: Iterable[PhotoInfo]) -> list[str]:
    return sorted({p.device for p in photos if p.device}, key=str.casefold)
