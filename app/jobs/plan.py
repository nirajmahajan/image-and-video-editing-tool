"""Turns the files and folders the user picked into photo jobs, byte-for-byte copies and skips."""

from __future__ import annotations

import dataclasses
import itertools
import os
import shutil
import stat
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from app.core.dates import CaptureDate, capture_date, typed_date
from app.core.decode import reader
from app.core.exiftool import ExifTool
from app.core.files import copy_file, same_bytes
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
ALREADY_PROCESSED = "already processed with these settings"
ALREADY_COPIED = "already copied"
# Rough upper bounds of output bytes per pixel, for the free-space warning only.
_BYTES_PER_PIXEL = {Mode.AUTO: 0.6, Mode.MANUAL: 1.0, Mode.UNCHANGED: 2.0}
_LOSSLESS_BYTES_PER_PIXEL = 3.0
MB = 1 << 20  # as Windows Explorer counts them


class PlanError(Exception):
    """A batch that cannot start, with the reason to show the user."""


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

    def copy(self) -> None:
        copy_file(self.src, self.dst)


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


def _disk_free(path: Path) -> int:
    existing = next(p for p in (path, *path.parents) if p.exists())
    return shutil.disk_usage(existing).free


def plan_batch(inputs: list[Path], settings: Settings, overrides: Overrides, et: ExifTool, app_dir: Path,
               disk_free: Callable[[Path], int] = _disk_free) -> Batch:
    items = [p.resolve() for p in inputs]
    if missing := [p for p in items if not p.exists()]:
        raise PlanError(f"Not found: {missing[0]}")
    roots = [p if p.is_dir() else p.parent for p in items]
    try:
        base: Path | None = Path(os.path.commonpath(roots))
    except ValueError:  # different drives
        base = None
    out_root = _out_root(settings, base or roots[0], roots)

    found = _walk(items, out_root)
    probes = dict(zip(found, probe_many(et, list(found)), strict=True))
    shots, others = _shots(probes, settings.use_raw)
    sidecars = _sidecars(probes)
    attached = {src: _sidecar_for(metadata_from, sidecars) for src, metadata_from in shots}

    def out_dir(path: Path) -> Path:
        if base:
            return out_root / path.relative_to(base).parent
        root = found[path]  # inputs on different drives: each mirrored under its own folder's name
        return out_root / (root.name or root.anchor.strip(":\\/")) / path.relative_to(root).parent

    photos = _photo_jobs(shots, attached, probes, settings, overrides, et, app_dir, out_dir)
    copies = [CopyJob(src, out_dir(src) / src.name, reason) for src, reason in others
              if src not in attached.values()]

    names = _Names()
    planned_photos: list[PhotoJob] = []
    planned_copies: list[CopyJob] = []
    skipped: list[tuple[Path, str]] = []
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
            needed += job.src.stat().st_size
            continue
        dst = names.claim(job.dst, _finished_check(job, settings, et))
        if dst is None:
            skipped.append((job.src, ALREADY_PROCESSED))
            continue
        planned_photos.append(dataclasses.replace(job, dst=dst))
        needed += _estimated_bytes(job, settings)
    return Batch(tuple(planned_photos), tuple(planned_copies), tuple(skipped), out_root, needed,
                 disk_free(out_root))


def _out_root(settings: Settings, base: Path, roots: list[Path]) -> Path:
    if settings.out_root:
        out = settings.out_root.resolve()
    elif base.parent == base:
        raise PlanError("Choose an output folder: the input is a whole drive")
    else:
        out = base.parent / f"{base.name} (processed)"
    if any(out == root or out in root.parents for root in roots):
        raise PlanError("The output folder must not contain the photos being processed")
    return out


def _hidden(path: Path) -> bool:
    attributes = getattr(path.lstat(), "st_file_attributes", 0)  # Windows only
    return path.name.startswith(".") or bool(attributes & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM))


def _walk(items: list[Path], out_root: Path) -> dict[Path, Path]:
    """Every file under the inputs, mapped to the input folder it was found under; hidden files are left out."""
    found: dict[Path, Path] = {}
    for item in items:
        if item.is_file():
            found.setdefault(item, item.parent)
            continue
        for folder, dirs, names in os.walk(item):
            here = Path(folder)
            dirs[:] = sorted(d for d in dirs if here / d != out_root and not _hidden(here / d))
            for name in sorted(names):
                path = here / name
                if path.is_file() and not _hidden(path):
                    found.setdefault(path, item)
    return found


def _shots(probes: Mapping[Path, Probe], use_raw: bool) -> tuple[list[tuple[Path, tuple[Path, ...]]],
                                                                  list[tuple[Path, str]]]:
    """Photos as (pixel source, metadata sources), and the files to copy with the reason."""
    others: list[tuple[Path, str]] = []
    groups: dict[tuple[Path, str], tuple[list[Path], list[Path]]] = defaultdict(lambda: ([], []))
    for path, p in probes.items():
        if (p.mime or "").startswith("video/"):
            others.append((path, VIDEO))
        elif p.animated:
            others.append((path, ANIMATED))
        elif (kind := reader(path)) is None:
            others.append((path, f"not an image ({p.file_type})" if p.file_type else "not an image"))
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
    return shots, others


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


def _photo_jobs(shots: list[tuple[Path, tuple[Path, ...]]], attached: Mapping[Path, Path | None],
                probes: Mapping[Path, Probe], settings: Settings, overrides: Overrides, et: ExifTool,
                app_dir: Path, out_dir: Callable[[Path], Path]) -> list[PhotoJob]:
    keyed = any(fo.photo for fo in overrides.values())
    rows = []
    for src, metadata_from in shots:
        tags: dict[str, object] = {}
        sidecar = attached[src]
        for path in (*metadata_from, *([sidecar] if sidecar else [])):
            tags.update(probes[path].tags)
        merged = Probe.from_tags(src, tags)
        # A shot's overrides are keyed by its processed file, which stays the same whichever half gives the pixels.
        digest = content_hash(metadata_from[-1]) if keyed else None
        typed = resolve_override(overrides["date"], src, digest)
        date = typed_date(typed[0]) if typed else capture_date(merged)
        rows.append((src, metadata_from, sidecar, merged, digest, date))

    geo = Geolocator(et, geo_dir(), app_dir / "places" / "offline.json")
    online = OnlineGeocoder(app_dir / "places" / "online.json") if settings.online_places else None
    places = resolve_places([(src, digest, merged, date) for src, _m, _s, merged, digest, date in rows],
                            overrides, geo, online, settings.home_country)

    jobs = []
    for src, metadata_from, sidecar, merged, digest, date in rows:
        owner, caption = (resolve_override(overrides[name], src, digest) for name in ("owner", "caption"))
        fields = stamp_fields(merged, date, places[src], owner[0] if owner else None, caption[0] if caption else None,
                              settings.date_format)
        lines = render_lines(settings.template, fields)
        found = origin(et, probes[src], settings_hash(settings, lines))
        suffix = (src.suffix if keeps_bytes(settings, probes[src], found, pixel_steps(settings, found, lines))
                  else ".png" if settings.mode is Mode.UNCHANGED and settings.lossless_png else ".jpg")
        jobs.append(PhotoJob(src=src, dst=out_dir(src) / (src.stem + suffix), probe=probes[src],
                             metadata_from=metadata_from,
                             sidecar=sidecar, date=date, place=places[src], stamp_lines=lines, origin=found))
    return jobs


def _finished_check(job: PhotoJob, settings: Settings, et: ExifTool) -> Callable[[Path], bool]:
    """Whether an existing output already holds this job's result: our tag with the same settings hash."""
    if job.origin is Origin.OURS_SAME:
        return lambda existing: same_bytes(job.src, existing)
    wanted = settings_hash(settings, job.stamp_lines)

    def check(existing: Path) -> bool:
        fp = read_fingerprint(et.read(existing, "XMP-ivet:all"))
        return fp is not None and fp.settings_hash == wanted

    return check


def _estimated_bytes(job: PhotoJob, settings: Settings) -> int:
    p = job.probe
    steps = pixel_steps(settings, job.origin, job.stamp_lines)
    if keeps_bytes(settings, p, job.origin, steps) or not p.pixels:
        return job.src.stat().st_size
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
