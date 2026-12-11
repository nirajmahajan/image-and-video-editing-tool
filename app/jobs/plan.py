"""Turns the files and folders the user picked into photo jobs, byte-for-byte copies and skips."""

from __future__ import annotations

import dataclasses
import functools
import itertools
import os
import shutil
import stat
import uuid
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from app.core.dates import CaptureDate, capture_date, typed_date
from app.core.decode import Reader, is_photo_file, reader
from app.core.exiftool import ExifTool, ExifToolError
from app.core.files import copy_file, file_size, same_bytes
from app.core.fingerprint import Origin, origin, read_fingerprint
from app.core.layout import render_lines, stamp_fields
from app.core.places import (
    Geolocator,
    OnlineGeocoder,
    Overrides,
    Place,
    content_hash,
    resolve_override,
    resolve_places,
)
from app.core.probe import Probe, probe_many
from app.core.settings import Mode, Settings, settings_hash
from app.tools import geo_dir

ALREADY_STAMPED = frozenset({Origin.OURS_OTHER, Origin.OURS_UNTAGGED, Origin.OLD_TOOL})
VIDEO = "video — Videos workspace"
ANIMATED = "animated image"
RAW_HALF = "raw half of a raw + processed shot"
NOT_MEDIA = "not a photo or video"
ALREADY_PROCESSED = "already processed with these settings"
ALREADY_COPIED = "already copied"
# Rough upper bounds of output bytes per pixel, for the free-space warning only.
_BYTES_PER_PIXEL = {Mode.AUTO: 0.6, Mode.MANUAL: 1.0, Mode.UNCHANGED: 2.0}
_LOSSLESS_BYTES_PER_PIXEL = 3.0
MB = 1 << 20  # as Windows Explorer counts them
PROBE_CHUNK = 200


class PlanError(Exception):
    """A batch that cannot start, with the reason to show the user."""


@dataclass(frozen=True)
class Scan:
    """The inputs walked and probed once; planning again after an edit reuses it."""

    inputs: tuple[Path, ...]
    base: Path | None  # the inputs' common folder; None when they are on different drives
    roots: tuple[Path, ...]
    out_root: Path
    found: Mapping[Path, Path]  # every file → the input it was found under
    probes: Mapping[Path, Probe]
    readers: Mapping[Path, Reader | None]  # judged once from each header, so a file removed later is still a photo
    unopened: tuple[tuple[Path, str], ...] = ()  # folders inside the inputs that could not be read, with the reason

    def out_dir(self, path: Path) -> Path:
        if self.base:
            return self.out_root / path.relative_to(self.base).parent
        root = self.found[path]  # inputs on different drives: each mirrored under its own folder's name
        return self.out_root / (root.name or root.anchor.strip(":\\/")) / path.relative_to(root).parent


@dataclass(frozen=True)
class Shot:
    """One photo as it will be stamped: its files, merged tags, and the date, place and lines they give."""

    src: Path
    metadata_from: tuple[Path, ...]
    sidecar: Path | None
    probe: Probe  # the shot's merged tags (raw, then processed, then sidecar)
    digest: str | None  # content hash of the processed file, which keys photo overrides
    date: CaptureDate | None
    place: Place | None
    stamp_lines: tuple[str, ...]


@dataclass(frozen=True)
class PhotoJob:
    src: Path  # the file whose pixels are used
    dst: Path
    probe: Probe  # src's own tags
    metadata_from: tuple[Path, ...]  # copied in order, later files winning: a shot's raw, then its processed file
    sidecar: Path | None
    date: CaptureDate | None
    place: Place | None
    stamp_lines: tuple[str, ...]
    origin: Origin


@dataclass(frozen=True)
class CopyJob:
    src: Path
    dst: Path
    reason: str

    def copy(self, stopped: Callable[[], bool] = lambda: False) -> None:
        copy_file(self.src, self.dst, stopped)


@dataclass(frozen=True)
class Batch:
    photos: tuple[PhotoJob, ...]
    copies: tuple[CopyJob, ...]
    skipped: tuple[tuple[Path, str], ...]
    out_root: Path
    bytes_needed: int
    bytes_free: int

    @property
    def short_of_space(self) -> bool:
        return self.bytes_needed > self.bytes_free


def pixel_steps(settings: Settings, origin: Origin, stamp_lines: tuple[str, ...]) -> tuple[str, ...]:
    """Pixel changes a photo gets; one already stamped by this app or the old tool is not stamped or framed again."""
    redraw = not (settings.skip_already_stamped and origin in ALREADY_STAMPED)
    steps = []
    if redraw and stamp_lines:
        steps.append("stamp")
    if redraw and settings.frame.kind != "none":
        steps.append("frame")
    if settings.resize != "none":
        steps.append("resize")
    return tuple(steps)


def keeps_bytes(settings: Settings, p: Probe, origin: Origin, steps: tuple[str, ...]) -> bool:
    """Whether the output is the source file itself, with at most its metadata changed."""
    return origin is Origin.OURS_SAME or (settings.mode is Mode.UNCHANGED and not steps and keepable(settings, p))


def keepable(settings: Settings, p: Probe) -> bool:
    """GPS inside an appended motion video can only be removed by rebuilding the file around it."""
    return not (settings.remove_gps and p.motion_video)


def free_space(path: Path) -> int:
    return shutil.disk_usage(_existing(path)).free


def _existing(path: Path) -> Path:
    """`path`, or the nearest folder above it that exists; the drive itself when it is not there at all."""
    return next((p for p in (path, *path.parents) if p.exists()), Path(path.anchor))


def plan_batch(inputs: list[Path], settings: Settings, overrides: Overrides, et: ExifTool, app_dir: Path,
               disk_free: Callable[[Path], int] = free_space) -> Batch:
    return plan_scan(scan_inputs(inputs, settings.out_root, et), settings, overrides, et, app_dir,
                     disk_free=disk_free)


def scan_inputs(inputs: list[Path], out_root: Path | None, et: ExifTool,
                on_progress: Callable[[int, int], None] = lambda done, total: None) -> Scan:
    """Walks and probes the inputs, reporting progress after every chunk of files."""
    items = [p.resolve() for p in inputs]
    if missing := [p for p in items if not p.exists()]:
        raise PlanError(f"Not found: {missing[0]}")
    roots = [p if p.is_dir() else p.parent for p in items]
    try:
        base: Path | None = Path(os.path.commonpath(roots))
    except ValueError:  # different drives
        base = None
    out = _out_root(out_root, base or roots[0], roots)
    found, unopened = _walk(items, out)
    paths = list(found)
    probes: dict[Path, Probe] = {}
    readers: dict[Path, Reader | None] = {}
    for start in range(0, len(paths), PROBE_CHUNK):
        chunk = paths[start : start + PROBE_CHUNK]
        probes.update(zip(chunk, _probe_each(et, chunk), strict=True))
        readers.update((path, reader(path)) for path in chunk)
        on_progress(len(probes), len(paths))
    return Scan(tuple(items), base, tuple(roots), out, found, probes, readers, tuple(unopened))


def _probe_each(et: ExifTool, paths: list[Path]) -> list[Probe]:
    """As `probe_many`, but a file ExifTool stops at (one removed since it was found) is only unknown itself."""
    try:
        return probe_many(et, paths)
    except (ExifToolError, ValueError):
        if len(paths) == 1:
            return [Probe.from_tags(paths[0], {})]
        half = len(paths) // 2
        return _probe_each(et, paths[:half]) + _probe_each(et, paths[half:])


def plan_scan(scan: Scan, settings: Settings, overrides: Overrides, et: ExifTool, app_dir: Path,
              digests: Mapping[Path, str] | None = None, disk_free: Callable[[Path], int] = free_space) -> Batch:
    if _out_root(settings.out_root, scan.base or scan.roots[0], list(scan.roots)) != scan.out_root:
        raise PlanError("Scan again: the output folder changed")
    if reason := unwritable(scan.out_root):
        raise PlanError(reason)
    shots, others, left_out = resolve_shots(scan, settings, overrides, et, app_dir, digests)
    photos = [_photo_job(shot, scan, settings, et) for shot in shots]
    copies = [CopyJob(src, scan.out_dir(src) / src.name, reason) for src, reason in others]

    names = _Names()
    planned_photos: list[PhotoJob] = []
    planned_copies: list[CopyJob] = []
    skipped: list[tuple[Path, str]] = list(left_out)
    needed = 0
    for job in sorted([*photos, *copies], key=lambda j: str(j.src)):
        if isinstance(job, CopyJob):
            if not settings.copy_other_files:
                skipped.append((job.src, job.reason))
                continue
            dst = names.claim(job.dst, lambda existing, j=job: same_bytes(j.src, existing))
            if dst is None:
                skipped.append((job.src, ALREADY_COPIED))
                continue
            planned_copies.append(dataclasses.replace(job, dst=dst))
            needed += file_size(job.src) or 0
            continue
        dst = names.claim(job.dst, _finished_check(job, settings, et))
        if dst is None:
            skipped.append((job.src, ALREADY_PROCESSED))
            continue
        planned_photos.append(dataclasses.replace(job, dst=dst))
        needed += estimated_bytes(job, settings)
    return Batch(tuple(planned_photos), tuple(planned_copies), tuple(skipped), scan.out_root, needed,
                 disk_free(scan.out_root))


def _out_root(chosen: Path | None, base: Path, roots: list[Path]) -> Path:
    if chosen:
        out = chosen.resolve()
    else:
        out = default_out_root(base, "Pictures", "Photos")
    if any(out == root or out in root.parents for root in roots):
        raise PlanError("The output folder must not contain the photos being processed")
    return out


def default_out_root(folder: Path, home_folder: str, name: str) -> Path:
    """Next to `folder`. A whole drive or the home folder has nothing next to it that takes files, and a memory card
    often has not: those are saved in `home_folder` (Pictures, Movies), called `name` when the folder has no name."""
    if folder.parent != folder:
        beside = folder.parent / f"{folder.name} (processed)"
        if not unwritable(beside):
            return beside
    return Path.home() / home_folder / f"{name if folder == Path.home() else folder.name or name} (processed)"


def unwritable(out_root: Path) -> str | None:
    """Why nothing can be saved in the folder, or under the nearest one above it that exists, for the user."""
    attempt = _existing(out_root) / f".ivet-{uuid.uuid4().hex}"  # tempfile would retry for ever on Windows
    try:
        attempt.mkdir()
        attempt.rmdir()
    except OSError as e:
        return f"Nothing can be saved in {out_root}: {e.strerror or e}. Choose another output folder."
    return None


def _hidden(path: Path) -> bool:
    attributes = getattr(path.lstat(), "st_file_attributes", 0)  # Windows only
    return path.name.startswith(".") or bool(attributes & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM))


def _walk(items: list[Path], out_root: Path) -> tuple[dict[Path, Path], list[tuple[Path, str]]]:
    """Every file under the inputs, mapped to the input folder it was found under, and the folders that could not be
    opened; hidden files are left out."""
    found: dict[Path, Path] = {}
    unopened: list[tuple[Path, str]] = []

    def failed(e: OSError) -> None:
        unopened.append((Path(e.filename), f"this folder can't be opened: {e.strerror or e}"))

    for item in items:
        if item.is_file():
            found.setdefault(item, item.parent)
            continue
        for folder, dirs, names in os.walk(item, onerror=failed):
            here = Path(folder)
            dirs[:] = sorted(d for d in dirs if here / d != out_root and _shown(here / d))
            for name in sorted(names):
                path = here / name
                if _shown(path) and os.path.isfile(path):
                    found.setdefault(path, item)
        if unopened and unopened[-1][0] == item:
            raise PlanError(f"{item.name or item} can't be opened: {unopened[-1][1].partition(': ')[2]}")
    return found, unopened


def _shown(path: Path) -> bool:
    try:
        return not _hidden(path)
    except OSError:  # removed since it was listed, or out of reach
        return False


def _shots(probes: Mapping[Path, Probe], readers: Mapping[Path, Reader | None], use_raw: bool
           ) -> tuple[list[tuple[Path, tuple[Path, ...]]], list[tuple[Path, str]], list[tuple[Path, str]]]:
    """Photos as (pixel source, metadata sources), the media files to copy, and the files left out, with reasons."""
    others: list[tuple[Path, str]] = []
    left_out: list[tuple[Path, str]] = []
    damaged: list[tuple[Path, tuple[Path, ...]]] = []
    groups: dict[tuple[Path, str], tuple[list[Path], list[Path]]] = defaultdict(lambda: ([], []))
    for path, p in probes.items():
        if (p.mime or "").startswith("video/"):
            others.append((path, VIDEO))
        elif p.animated:
            others.append((path, ANIMATED))
        elif (kind := readers[path]) is None and is_photo_file(p):
            damaged.append((path, (path,)))  # the run reports what is wrong with it
        elif kind is None:
            left_out.append((path, f"{NOT_MEDIA} ({p.file_type})" if p.file_type else NOT_MEDIA))
        else:
            groups[path.parent, path.stem.casefold()][kind != "libraw"].append(path)
    shots: list[tuple[Path, tuple[Path, ...]]] = []
    for raws, processed in groups.values():
        if len(raws) == 1 and len(processed) == 1 and _same_time(probes[raws[0]], probes[processed[0]]):
            shot = (raws[0], processed[0])
            shots.append((shot[0] if use_raw else shot[1], shot))
            if not use_raw:
                others.append((shot[0], RAW_HALF))
        else:
            shots.extend((path, (path,)) for path in raws + processed)
    return shots + damaged, others, left_out


def _same_time(a: Probe, b: Probe) -> bool:
    da, db = capture_date(a), capture_date(b)
    return da is None or db is None or da.value.replace(tzinfo=None) == db.value.replace(tzinfo=None)


def _sidecars(probes: Mapping[Path, Probe]) -> dict[tuple[Path, str], Path]:
    """XMP files by folder and the name they describe: `IMG_1.xmp` describes `IMG_1`, `IMG_1.jpg.xmp` `IMG_1.jpg`."""
    return {(path.parent, path.stem.casefold()): path for path, p in probes.items() if p.file_type == "XMP"}


def _sidecar_for(metadata_from: tuple[Path, ...], sidecars: Mapping[tuple[Path, str], Path]) -> Path | None:
    keys = [(p.parent, p.name.casefold()) for p in reversed(metadata_from)]
    keys += [(p.parent, p.stem.casefold()) for p in reversed(metadata_from)]
    return next((sidecars[k] for k in keys if k in sidecars), None)


@functools.cache
def _online_geocoder(cache_file: Path) -> OnlineGeocoder:
    """One for the app's life, so its pauses between requests and after a failure hold from one plan to the next."""
    return OnlineGeocoder(cache_file)


class Resolved(NamedTuple):
    shots: list[Shot]
    copies: list[tuple[Path, str]]  # videos and other media the photo step leaves as they are, with the reason
    left_out: list[tuple[Path, str]]  # documents and every other file that is neither a photo nor a video


def resolve_shots(scan: Scan, settings: Settings, overrides: Overrides, et: ExifTool, app_dir: Path,
                  digests: Mapping[Path, str] | None = None) -> Resolved:
    """The photos with their date, place and stamp lines; the media files to copy; and the files left out.

    Photo overrides are keyed by the content hash of a shot's processed file, which stays the same whichever half
    gives the pixels. Without `digests`, hashes are computed when some photo override exists; with them, the caller
    has hashed every file an override could match, and a file missing from them has none.
    """
    probes = scan.probes
    pairs, others, left_out = _shots(probes, scan.readers, settings.use_raw)
    sidecars = _sidecars(probes)
    attached = {src: _sidecar_for(metadata_from, sidecars) for src, metadata_from in pairs}
    used = set(attached.values())
    left_out = [(src, reason) for src, reason in left_out if src not in used] + list(scan.unopened)
    keyed = digests is None and any(fo.photo for fo in overrides.values())
    known = digests or {}
    rows = []
    for src, metadata_from in pairs:
        tags: dict[str, object] = {}
        sidecar = attached[src]
        for path in (*metadata_from, *([sidecar] if sidecar else [])):
            tags.update(probes[path].tags)
        merged = Probe.from_tags(src, tags)
        key = metadata_from[-1]
        digest = known.get(key) or (content_hash(key) if keyed else None)
        typed = resolve_override(overrides["date"], src, digest)
        date = typed_date(typed[0]) if typed else capture_date(merged)
        rows.append((src, metadata_from, sidecar, merged, digest, date))

    geo = Geolocator(et, geo_dir(), app_dir / "places" / "offline.json")
    online = _online_geocoder(app_dir / "places" / "online.json") if settings.online_places else None
    try:
        places = resolve_places([(src, digest, merged, date) for src, _m, _s, merged, digest, date in rows],
                                overrides, geo, online, settings.home_country)
    finally:
        for geocoder in (geo, online):
            if geocoder:
                geocoder.save()

    shots = []
    for src, metadata_from, sidecar, merged, digest, date in rows:
        owner, caption = (resolve_override(overrides[name], src, digest) for name in ("owner", "caption"))
        fields = stamp_fields(merged, date, places[src], owner[0] if owner else None, caption[0] if caption else None,
                              settings.date_format)
        shots.append(Shot(src, metadata_from, sidecar, merged, digest, date, places[src],
                          render_lines(settings.template, fields)))
    return Resolved(shots, others, left_out)


def _photo_job(shot: Shot, scan: Scan, settings: Settings, et: ExifTool) -> PhotoJob:
    own = scan.probes[shot.src]
    try:
        found = origin(et, own, settings_hash(settings, shot.stamp_lines))
    except (OSError, ExifToolError):
        found = Origin.NEW  # removed since the scan, or unreadable: the run reports it
    suffix = (shot.src.suffix if keeps_bytes(settings, own, found, pixel_steps(settings, found, shot.stamp_lines))
              else ".png" if settings.mode is Mode.UNCHANGED and settings.lossless_png else ".jpg")
    return PhotoJob(src=shot.src, dst=scan.out_dir(shot.src) / (shot.src.stem + suffix), probe=own,
                    metadata_from=shot.metadata_from, sidecar=shot.sidecar, date=shot.date, place=shot.place,
                    stamp_lines=shot.stamp_lines, origin=found)


def _finished_check(job: PhotoJob, settings: Settings, et: ExifTool) -> Callable[[Path], bool]:
    """Whether an existing output already holds this job's result: our tag with the same settings hash."""
    if job.origin is Origin.OURS_SAME:
        return lambda existing: same_bytes(job.src, existing)
    wanted = settings_hash(settings, job.stamp_lines)

    def check(existing: Path) -> bool:
        try:
            fp = read_fingerprint(et.read(existing, "XMP-ivet:all"))
        except ExifToolError:  # cut short, or not a photo
            return False
        return fp is not None and fp.settings_hash == wanted

    return check


def estimated_bytes(job: PhotoJob, settings: Settings) -> int:
    """A rough upper bound of the output's size, for the free-space warning."""
    p = job.probe
    steps = pixel_steps(settings, job.origin, job.stamp_lines)
    if keeps_bytes(settings, p, job.origin, steps) or not p.pixels:
        return file_size(job.src) or 0
    if settings.mode is Mode.TARGET:
        return round((settings.target_mb or 0) * MB)
    pixels = p.pixels
    if settings.resize != "none":
        kind, n = settings.resize
        scale = min(1.0, n / max(p.width or 1, p.height or 1)) if kind == "long" else min(1.0, n / 100)
        pixels = round(pixels * scale * scale)
    lossless = settings.mode is Mode.UNCHANGED and settings.lossless_png
    return round(pixels * (_LOSSLESS_BYTES_PER_PIXEL if lossless else _BYTES_PER_PIXEL[settings.mode]))


class _Names:
    """Output names handed out in this batch; matching is case-blind, as on Windows and macOS disks."""

    def __init__(self) -> None:
        self._taken: set[str] = set()

    def claim(self, wanted: Path, finished: Callable[[Path], bool]) -> Path | None:
        """The first free name of `wanted`, `wanted (2)`, …; None when an existing file already holds the result."""
        for n in itertools.count(1):
            candidate = wanted if n == 1 else wanted.with_name(f"{wanted.stem} ({n}){wanted.suffix}")
            key = str(candidate).casefold()
            if key in self._taken:
                continue
            if candidate.exists():
                if finished(candidate):
                    self._taken.add(key)
                    return None
                continue
            self._taken.add(key)
            return candidate
        raise AssertionError("unreachable")
