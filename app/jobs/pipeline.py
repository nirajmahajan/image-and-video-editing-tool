"""One photo from its source to a finished output: decode, resize, draw, encode, metadata, file times."""

from __future__ import annotations

import errno
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app import __version__
from app.core.dates import exif_date_tags
from app.core.decode import DecodeError, decode
from app.core.encode import encode, thumbnail_jpeg
from app.core.exiftool import ExifTool, ExifToolError, ExifToolStopped
from app.core.files import copy_file, file_size, file_times, part_path, publish, set_file_times
from app.core.fingerprint import Fingerprint, Origin, image_hash, old_tool_frame
from app.core.layout import compose, resize
from app.core.metadata import update_kept, write_metadata
from app.core.places import PlaceSource, place_tags
from app.core.settings import FrameStyle, Mode, Settings, settings_hash
from app.jobs.plan import ALREADY_STAMPED, MB, PhotoJob, free_space, keepable, keeps_bytes, pixel_steps

Status = Literal["done", "passed", "skipped", "failed"]
KEPT = "original kept"  # the mode reported when the output is the source file itself
GUARD_SAVING = 0.10  # Auto keeps an untouched JPEG unless re-encoding saves at least this share
_ROOM_FOR_EXIFTOOL = 32 * MB
RAW_PREVIEW_USED = "raw preview used: the raw data could not be read"
STAMPED_BEFORE = {
    Origin.OURS_OTHER: "already stamped by this app: not stamped or framed again",
    Origin.OURS_UNTAGGED: "already stamped by this app: not stamped or framed again",
    Origin.OLD_TOOL: "already stamped by the old tool: not stamped or framed again",
}
GAIN_MAP_DROPPED = "HDR gain map dropped: the pixels changed"
BELOW_PASS_MARK = "below the pass mark even at the finest quality step"
UNDATED = "file dates left unchanged: the capture date is out of range"
SOURCE_GONE = "the file is no longer there"
DISK_FULL = "the disk is full"


@dataclass(frozen=True)
class FileResult:
    """What happened to one file of the batch: a processed photo, a copy (mode "copied") or a skip."""

    src: Path
    dst: Path | None
    status: Status
    mode: str
    distance: float | None
    bytes_in: int | None
    bytes_out: int | None
    date_source: str | None
    place_source: str | None
    warnings: tuple[str, ...]


def process_photo(job: PhotoJob, settings: Settings, et: ExifTool) -> FileResult:
    """Writes `job.dst` through `job.dst.part`; the source is only read. A failure leaves no partial file."""
    warnings: list[str] = []

    def result(status: Status, mode: str, distance: float | None = None, dst: Path | None = None) -> FileResult:
        out = dst if status == "failed" else job.dst
        return FileResult(job.src, out, status, mode, distance, file_size(job.src),
                           out.stat().st_size if out else None, job.date.source if job.date else None,
                           job.place.source.value if job.place else None, tuple(dict.fromkeys(warnings)))

    if not job.src.is_file():
        warnings.append(SOURCE_GONE)
        return result("failed", "")
    part = part_path(job.dst)
    exiftool_part = part.with_name(f"{part.name}_exiftool_tmp")  # ExifTool refuses to start when one is left over
    try:
        exiftool_part.unlink(missing_ok=True)
        if job.origin is Origin.OURS_SAME:
            copy_file(job.src, job.dst)
            return result("passed", KEPT)
        try:
            outcome = _process(job, settings, et, part, warnings)
        except ExifToolStopped:
            warnings.clear()
            exiftool_part.unlink(missing_ok=True)
            outcome = _process(job, settings, et, part, warnings)
        return result("done", *outcome)
    except DecodeError as e:
        warnings.append(e.reason)
        return result("failed", "", dst=_copy_unreadable(job, settings, warnings))
    except Exception as e:  # one photo's failure is reported, and the batch goes on
        warnings.append(DISK_FULL if is_disk_full(e, job.dst) else f"{type(e).__name__}: {e}")
        return result("failed", "")
    finally:
        for leftover in (part, exiftool_part):
            leftover.unlink(missing_ok=True)


def is_disk_full(e: Exception, dst: Path) -> bool:
    """Whether a file could not be written for want of space; ExifTool does not say, so the disk is asked."""
    if isinstance(e, OSError):
        return e.errno in (errno.ENOSPC, errno.EDQUOT)
    return isinstance(e, ExifToolError) and free_space(dst) < _ROOM_FOR_EXIFTOOL


def _process(job: PhotoJob, settings: Settings, et: ExifTool, part: Path,
             warnings: list[str]) -> tuple[str, float | None]:
    """The mode and distance used; the output is published at `job.dst`."""
    steps = pixel_steps(settings, job.origin, job.stamp_lines)
    if keeps_bytes(settings, job.probe, job.origin, steps):
        _keep_source(job, settings, et, part, warnings)
        return KEPT, None

    decoded = decode(job.probe, settings.frame.colour, settings.always_develop)
    if decoded.raw_preview_used:
        warnings.append(RAW_PREVIEW_USED)
    found = job.origin
    if found is Origin.NEW and {"stamp", "frame"} & set(steps) and old_tool_frame(decoded.pixels):
        found = Origin.OLD_TOOL
        steps = pixel_steps(settings, found, job.stamp_lines)
    would_draw = bool(job.stamp_lines) or settings.frame.kind != "none"
    if settings.skip_already_stamped and found in ALREADY_STAMPED and would_draw:
        warnings.append(STAMPED_BEFORE[found])
    if keeps_bytes(settings, job.probe, found, steps):
        _keep_source(job, settings, et, part, warnings)
        return KEPT, None

    pixels, icc = decoded.pixels, decoded.icc
    del decoded  # a resized or drawn copy replaces these pixels; holding both would raise the peak
    if "resize" in steps:
        pixels = resize(pixels, settings.resize)
    if "stamp" in steps or "frame" in steps:
        lines = job.stamp_lines if "stamp" in steps else ()
        frame = settings.frame if "frame" in steps else FrameStyle(kind="none")
        pixels, icc = compose(pixels, icc, lines, settings.stamp, frame)
    encoded = encode(pixels, icc, settings.mode, pass_mark=settings.pass_mark, manual_step=settings.manual_step,
                     target_bytes=round(settings.target_mb * MB) if settings.target_mb else None,
                     lossless_png=settings.lossless_png)
    if (settings.mode is Mode.AUTO and not steps and job.probe.file_type == "JPEG" and keepable(settings, job.probe)
            and len(encoded.data) > (1 - GUARD_SAVING) * job.src.stat().st_size):
        _keep_source(job, settings, et, part, warnings)
        return KEPT, None
    if encoded.below_pass_mark:
        warnings.append(BELOW_PASS_MARK)
    if job.probe.gain_map:
        warnings.append(GAIN_MAP_DROPPED)

    job.dst.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(encoded.data)
    fingerprint = Fingerprint(__version__, settings_hash(settings, job.stamp_lines), (*steps, settings.mode.value),
                              image_hash(et, part))
    written = write_metadata(
        et, job.metadata_from[0], part, size=(pixels.shape[1], pixels.shape[0]), thumbnail=thumbnail_jpeg(pixels, icc),
        sidecar=job.sidecar, processed_twin=job.metadata_from[1] if len(job.metadata_from) > 1 else None,
        extra={**_approved_tags(job, settings), **fingerprint.tag_values()}, remove_gps=settings.remove_gps,
    )
    warnings += written.warnings
    warnings += [f"metadata: {loss}" for loss in written.losses]
    _date_file(job, part, warnings)
    publish(part, job.dst)
    return settings.mode.value, encoded.distance


def _keep_source(job: PhotoJob, settings: Settings, et: ExifTool, part: Path, warnings: list[str]) -> None:
    """The source file itself becomes the output: same image data, plus the sidecar, approved tags, our tag and
    GPS removal. Our tag is what lets a re-run recognise it as finished."""
    job.dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(job.src, part)
    fingerprint = Fingerprint(__version__, settings_hash(settings, job.stamp_lines), (settings.mode.value,),
                              image_hash(et, part))
    extra = {**_approved_tags(job, settings), **(fingerprint.tag_values() if fingerprint.image_hash else {})}
    try:
        warnings += update_kept(et, part, sidecar=job.sidecar, extra=extra, remove_gps=settings.remove_gps)
    except ExifToolError as e:
        if settings.remove_gps:
            raise  # never publish a file that still carries the GPS the user asked to remove
        warnings.append(f"metadata not added: {e}")
    if not _date_file(job, part, warnings):
        _set_times(part, *file_times(job.src), warnings)
    publish(part, job.dst)


def _approved_tags(job: PhotoJob, settings: Settings) -> dict[str, str]:
    """A typed date and a place the file did not already hold, written so other programs see them too."""
    tags: dict[str, str] = {}
    if job.date and job.date.source == "typed":
        tags |= exif_date_tags(job.date)
    if job.place and settings.write_back_place and job.place.source is not PlaceSource.FILE:
        tags |= place_tags(job.place)
    return tags


def _date_file(job: PhotoJob, path: Path, warnings: list[str]) -> bool:
    """Sets the file's created and modified times to the capture date; False when there is none to set."""
    if not job.date:
        return False
    try:
        ns = round(job.date.value.timestamp() * 1e9)
    except (OverflowError, OSError, ValueError):  # dates the platform's clock functions cannot express
        warnings.append(UNDATED)
        return False
    _set_times(path, ns, ns, warnings)
    return True


def _set_times(path: Path, created_ns: int, modified_ns: int, warnings: list[str]) -> None:
    try:
        set_file_times(path, created_ns, modified_ns)
    except (OverflowError, OSError, ValueError):  # dates the disk cannot hold: memory cards start at 1980
        warnings.append(UNDATED)


def _copy_unreadable(job: PhotoJob, settings: Settings, warnings: list[str]) -> Path | None:
    """A photo that cannot be decoded is copied unchanged, so the output folder is complete. It keeps the name planned
    for it, with its own suffix: its own name may be the one planned for another photo."""
    dst = job.dst.with_name(job.dst.stem + job.src.suffix)
    if not settings.copy_other_files:
        return None
    if settings.remove_gps:
        warnings.append("not copied: a GPS position in it could not be removed")
        return None
    if dst.exists():
        warnings.append(f"not copied: {dst.name} already exists in the output folder")
        return None
    try:
        copy_file(job.src, dst)
    except OSError as e:
        warnings.append(f"not copied: {e.strerror or e}")
        return None
    return dst
