"""One session of the Photos workspace, without Qt: inputs, settings, the user's overrides and what they give."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Literal

from app.core.dates import CaptureDate, shift
from app.core.exiftool import ExifTool
from app.core.fingerprint import Origin
from app.core.places import (
    OverrideStore,
    Overrides,
    Place,
    PlaceSource,
    StampField,
    content_hash,
    empty_overrides,
)
from app.core.probe import Probe
from app.core.settings import Settings
from app.jobs.plan import (
    Batch,
    PhotoJob,
    Scan,
    Shot,
    estimated_bytes,
    free_space,
    plan_scan,
    resolve_shots,
    scan_inputs,
)
from app.workspace.groups import (
    FolderRow,
    PlaceGroup,
    PlaceGroups,
    SourceGroup,
    TimeGroup,
    folder_rows,
    place_groups,
    source_groups,
    timeline,
)
from app.workspace.prefs import Prefs, apply_preset, same_place, save_prefs, with_caption_line

Scope = Literal["photos", "folder", "session"]
Progress = Callable[[int, int], None]


@dataclass(frozen=True)
class PhotoInfo:
    src: Path
    key: Path  # the shot's processed file, whose content hash keys photo overrides
    date: CaptureDate | None
    place: Place | None
    stamp_lines: tuple[str, ...]
    device: str | None
    probe: Probe  # the shot's merged tags


@dataclass(frozen=True)
class Snapshot:
    version: int
    sources: tuple[SourceGroup, ...]
    photos: tuple[PhotoInfo, ...]
    places: PlaceGroups
    timeline: tuple[TimeGroup, ...]
    folders: tuple[FolderRow, ...]
    settings: Settings
    without_place: int
    without_date: int
    others: int  # files copied unchanged
    bytes_needed: int | None
    bytes_free: int | None
    out_root: Path | None
    preset: str
    owner: str
    session_place: str | None  # one place for every photo, or None for Auto


def device_name(p: Probe) -> str | None:
    make, model = (str(p.tags.get(t) or "").strip() for t in ("IFD0:Make", "IFD0:Model"))
    name = model if make and model.casefold().startswith(make.split()[0].casefold()) else f"{make} {model}".strip()
    serial = str(p.tags.get("ExifIFD:SerialNumber") or "").strip()
    return f"{name} · {serial[-4:]}" if name and serial else (name or None)


def date_text(d: CaptureDate) -> str:
    """The date as `typed_date` reads it back, offset included."""
    v = d.value
    text = f"{v.year:04}-{v:%m-%d %H:%M:%S}"
    if v.utcoffset() is not None:
        minutes = int(v.utcoffset().total_seconds() // 60)  # type: ignore[union-attr]
        text += f"{'-' if minutes < 0 else '+'}{abs(minutes) // 60:02}:{abs(minutes) % 60:02}"
    return text


class Session:
    """All calls are synchronous and may read files; the UI runs them on a worker thread."""

    def __init__(self, et: ExifTool, app_dir: Path, prefs: Prefs) -> None:
        self.et, self.app_dir, self.prefs = et, app_dir, prefs
        self.store = OverrideStore(app_dir)
        self.inputs: list[Path] = []
        self.out_root: Path | None = None
        self.scan: Scan | None = None
        self.overrides: Overrides = empty_overrides()
        self.digests: dict[Path, str] = {}
        self._shots: list[Shot] = []
        self._by_src: dict[Path, Shot] = {}
        self._others: list[tuple[Path, str]] = []
        self._version = 0
        self._apply_owner()

    # ------------------------------------------------------------------ inputs
    @property
    def settings(self) -> Settings:
        return dataclasses.replace(self.prefs.settings, out_root=self.out_root)

    def _root(self) -> Path | None:
        if not self.scan:
            return None
        return self.scan.base or self.scan.roots[0]

    def set_inputs(self, paths: Sequence[Path], on_progress: Progress = lambda done, total: None) -> None:
        """Scans the inputs and loads the overrides remembered for them, keeping any made this session."""
        scan = scan_inputs(list(paths), self.out_root, self.et, on_progress) if paths else None
        if self.scan:
            self.save()
        mine = self.overrides
        self.inputs, self.scan = list(paths), scan
        if not self.inputs:
            self._shots, self._by_src, self._others = [], {}, []
            self.overrides = empty_overrides()
            self._apply_owner()
            self._version += 1
            return
        self.overrides = self.store.load(self._root())  # type: ignore[arg-type]
        for name, fo in mine.items():
            self.overrides[name].photo.update(fo.photo)
            self.overrides[name].folder.update(fo.folder)
            if fo.session is not None:
                self.overrides[name].session = fo.session
        self._apply_owner()
        self._resolve()
        if any(fo.photo for fo in self.overrides.values()):  # stored photo overrides: match them by content
            for s in self._shots:
                self._digest(s.src)
            self._resolve()

    def set_out_root(self, out_root: Path | None, on_progress: Progress = lambda done, total: None) -> None:
        if self.inputs:
            self.scan = scan_inputs(self.inputs, out_root, self.et, on_progress)
        self.out_root = out_root
        if self.inputs:
            self._resolve()

    def _apply_owner(self) -> None:
        self.overrides["owner"].session = self.prefs.owner

    def _resolve(self) -> None:
        if self.scan:
            resolved = resolve_shots(self.scan, self.settings, self.overrides, self.et, self.app_dir, self.digests)
            self._shots, self._others = resolved.shots, resolved.copies
        self._by_src = {s.src: s for s in self._shots}
        self._version += 1

    # ------------------------------------------------------------------ the user's changes
    def _present(self, photos: Sequence[Path]) -> list[Path]:
        """The photos still in the batch: a request can name photos whose folder was removed meanwhile."""
        return [src for src in photos if src in self._by_src]

    def _key(self, src: Path) -> Path:
        return self._by_src[src].metadata_from[-1]

    def _digest(self, src: Path) -> str:
        key = self._key(src)
        if key not in self.digests:
            self.digests[key] = content_hash(key)
        return self.digests[key]

    def canonical_place(self, text: str) -> str:
        """Trimmed, and spelled like a place already in use or saved when it matches ignoring case and spaces."""
        text = " ".join(text.split())
        known = [s.place.text for s in self._shots if s.place] + self.prefs.saved_places
        return next((k for k in known if same_place(k, text)), text)

    def set_value(self, name: StampField, scope: Scope, value: str | None, photos: Sequence[Path] = (),
                  folder: Path | None = None) -> None:
        """Sets or (with None) clears one stamp field for some photos, a folder, or the whole session.

        A caption also adds the caption line to the stamp when it has none, so the caption shows.
        """
        if value is not None:
            value = self.canonical_place(value) if name == "place" else value.strip()
        self._put(name, scope, value, photos, folder)
        if name == "place" and value:
            self.prefs.remember_place(value)
        if name == "caption" and value:
            self.prefs.settings = dataclasses.replace(self.prefs.settings,
                                                      template=with_caption_line(self.prefs.settings.template))
        self._resolve()

    def clear_values(self, scope: Scope, photos: Sequence[Path] = (), folder: Path | None = None) -> None:
        """Takes away everything the user set for these photos or this folder: place, date, owner and caption."""
        for name in self.overrides:
            self._put(name, scope, None, photos, folder)
        self._resolve()

    def _put(self, name: StampField, scope: Scope, value: str | None, photos: Sequence[Path],
             folder: Path | None) -> None:
        fo = self.overrides[name]
        if scope == "photos":
            for src in self._present(photos):
                digest = self._digest(src)
                if value is None:
                    fo.photo.pop(digest, None)
                else:
                    fo.photo[digest] = value
        elif scope == "folder":
            assert folder is not None
            if value is None:
                fo.folder.pop(folder, None)
            else:
                fo.folder[folder] = value
        else:
            fo.session = value
            if name == "owner":
                self.prefs.owner = value or ""

    def rename_place(self, group: PlaceGroup, text: str) -> None:
        text = self.canonical_place(text)
        if group.kind == "found":
            self.set_value("place", "photos", text, photos=group.photos)
            return
        fo = self.overrides["place"]
        fo.photo = {k: text if v == group.text else v for k, v in fo.photo.items()}
        fo.folder = {k: text if v == group.text else v for k, v in fo.folder.items()}
        if fo.session == group.text:
            fo.session = text
        if not group.photos:
            self.prefs.forget_place(group.text)
        self.prefs.remember_place(text)
        self._resolve()

    def remove_place(self, text: str) -> None:
        """Takes the user's place off every photo, folder and the session; the photos fall back to the next source."""
        fo = self.overrides["place"]
        fo.photo = {k: v for k, v in fo.photo.items() if v != text}
        fo.folder = {k: v for k, v in fo.folder.items() if v != text}
        if fo.session == text:
            fo.session = None
        self._resolve()

    def accept_guesses(self, photos: Sequence[Path]) -> None:
        """Guessed places become the user's own, so they stay even if the photo they came from leaves the batch."""
        fo = self.overrides["place"]
        for src in self._present(photos):
            place = self._by_src[src].place
            if place and place.source is PlaceSource.BORROWED:
                fo.photo[self._digest(src)] = place.text
        self._resolve()

    def shift_dates(self, photos: Sequence[Path], delta: timedelta) -> None:
        fo = self.overrides["date"]
        for src in self._present(photos):
            d = self._by_src[src].date
            if d:
                try:
                    fo.photo[self._digest(src)] = date_text(shift(d, delta))
                except OverflowError:  # past the years a date can hold: the photo keeps its date
                    continue
        self._resolve()

    def add_saved_place(self, text: str) -> None:
        self.prefs.remember_place(self.canonical_place(text))
        self._version += 1

    def forget_saved_place(self, text: str) -> None:
        self.prefs.forget_place(text)
        self._version += 1

    def update_settings(self, **changes: object) -> None:
        self.prefs.settings = dataclasses.replace(self.prefs.settings, **changes)  # type: ignore[arg-type]
        self._resolve()

    def apply_preset(self, name: str) -> None:
        self.prefs.preset = name
        self.prefs.settings = apply_preset(self.prefs.settings, name)
        self._resolve()

    # ------------------------------------------------------------------ results
    def snapshot(self) -> Snapshot:
        infos = tuple(PhotoInfo(s.src, s.metadata_from[-1], s.date, s.place, s.stamp_lines, device_name(s.probe),
                                s.probe) for s in self._shots)
        groups = place_groups(infos, self.overrides["place"], self.prefs.saved_places)
        needed = free = None
        if self.scan:
            settings = self.settings
            needed = sum(estimated_bytes(self._estimate_job(s), settings) for s in self._shots)
            if settings.copy_other_files:
                needed += sum(src.stat().st_size for src, _ in self._others if src.exists())
            free = free_space(self.scan.out_root)
        return Snapshot(
            version=self._version, photos=infos,
            sources=source_groups(self.scan.inputs, self.scan.roots, infos) if self.scan else (),
            places=groups, timeline=timeline(infos), settings=self.settings,
            folders=folder_rows(infos, self.scan.roots if self.scan else (), self.overrides["place"],
                                self.settings.date_format),
            without_place=len(groups.none), without_date=sum(1 for p in infos if not p.date),
            others=len(self._others), bytes_needed=needed, bytes_free=free,
            out_root=self.scan.out_root if self.scan else None, preset=self.prefs.preset, owner=self.prefs.owner,
            session_place=self.overrides["place"].session)

    def _estimate_job(self, s: Shot) -> PhotoJob:
        own = self.scan.probes[s.src]  # type: ignore[union-attr]
        return PhotoJob(s.src, s.src, own, s.metadata_from, s.sidecar, s.date, s.place, s.stamp_lines, Origin.NEW)

    def plan(self) -> Batch:
        assert self.scan is not None
        return plan_scan(self.scan, self.settings, self.overrides, self.et, self.app_dir, self.digests)

    def save(self) -> None:
        if root := self._root():
            self.store.save(root, self.overrides)
        save_prefs(self.app_dir, self.prefs)
