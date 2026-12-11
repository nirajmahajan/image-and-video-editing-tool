"""Copies all metadata onto a newly encoded JPEG, adjusts what the new pixels changed, and checks the result."""

from __future__ import annotations

import json
import math
import re
import tempfile
from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from app.core.exiftool import ExifTool, ExifToolError, tag_source
from app.core.probe import container_items
from app.tools import exiftool_tag_rules

# The encoder embeds the profile; embedded images are the source's, not the output's.
NOT_COPIED_IMAGES = ("ThumbnailImage", "PreviewImage", "JpgFromRaw", "OtherImage")
COPY = ("-all:all", "-unsafe", "-MakerNotes", "--ICC_Profile:all", *(f"--{t}" for t in NOT_COPIED_IMAGES))
# Rationals rewritten through ExifTool's conversions (APEX shutter speed) move in the fifth digit.
_REL_TOL = 1e-4
# Family 0 and 1 groups in every key, so the check knows which standard each tag belongs to.
VERIFY_READ = ("-j", "-G0:1", "-a", "-n", "-charset", "iptc=UTF8")
# Groups that describe images the output no longer has (previews, the thumbnail) or ExifTool's own XMP bookkeeping.
EXPECTED_LOSS_GROUPS = frozenset({"PreviewIFD", "IFD1", "XMP-x", "XMP-xmpNote"})
# What new pixels change: (group, tag) pairs, set when the source had them.
SIZE_TAGS = {
    "width": ("ExifIFD:ExifImageWidth", "XMP-exif:PixelXDimension", "XMP-tiff:ImageWidth"),
    "height": ("ExifIFD:ExifImageHeight", "XMP-exif:PixelYDimension", "XMP-tiff:ImageLength"),
}
ORIENTATION_TAGS = ("IFD0:Orientation", "XMP-tiff:Orientation")
_GPS_NAME = re.compile(r"GPS", re.IGNORECASE)


@dataclass(frozen=True)
class Written:
    warnings: list[str]
    thumbnail_kept: bool
    losses: list[str]


@dataclass(frozen=True)
class TagRules:
    """Which source tags the output must carry, from ExifTool's own tag tables (built by tools/fetch.py).

    `exif`: (IFD, tag) pairs a JPEG holds and `-all:all` copies; raw and DNG structure tags are not among them.
    `maker_notes`: (group, tag) pairs ExifTool writes back; raw-container data filed under MakerNotes is not.
    XMP is copied as a whole packet and IPTC is all content, so every tag of theirs is checked.
    Other families belong to the source's container (HEIF boxes, PNG chunks), which a JPEG has no place for.
    """

    exif: frozenset[tuple[str, str]]
    maker_notes: frozenset[tuple[str, str]]

    def checked(self, family: str, group: str, name: str) -> bool:
        if group in EXPECTED_LOSS_GROUPS or name in NOT_COPIED_IMAGES:
            return False
        match family:
            case "XMP" | "IPTC":
                return True
            case "EXIF":
                return (group, name) in self.exif
            case "MakerNotes":
                return (group, name) in self.maker_notes
        return False


@cache
def tag_rules() -> TagRules:
    data = json.loads(exiftool_tag_rules().read_text(encoding="utf-8"))
    return TagRules(frozenset(map(tuple, data["exif"])), frozenset(map(tuple, data["maker_notes"])))


@dataclass(frozen=True)
class _Item:
    fields: dict[str, Any]
    data: bytes  # the item's bytes followed by its padding


@dataclass(frozen=True)
class _Trailer:
    """Media appended after the primary JPEG: the primary's own padding, then each item, as the XMP lists them."""

    directory: list[dict[str, Any]]
    primary_padding: bytes
    items: list[_Item]


def write_metadata(et: ExifTool, src: Path, dst: Path, *, size: tuple[int, int], thumbnail: bytes,
                   sidecar: Path | None, processed_twin: Path | None, extra: Mapping[str, str],
                   remove_gps: bool) -> Written:
    """Copies from `src`, then `processed_twin` (it wins), then the sidecar's XMP; then applies our changes.

    `dst` is the freshly encoded JPEG; it is rewritten in place. `extra` maps `Group:Tag` to a value to write.
    """
    with ExitStack() as stack:
        src, processed_twin, sidecar = (p and stack.enter_context(tag_source(p))
                                        for p in (src, processed_twin, sidecar))
        scratch = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="ivet-", ignore_cleanup_errors=True)))
        return _write(et, src, dst, scratch, size=size, thumbnail=thumbnail, sidecar=sidecar,
                      processed_twin=processed_twin, extra=extra, remove_gps=remove_gps)


def _write(et: ExifTool, src: Path, dst: Path, scratch: Path, *, size: tuple[int, int], thumbnail: bytes,
           sidecar: Path | None, processed_twin: Path | None, extra: Mapping[str, str], remove_gps: bool) -> Written:
    sources = [src, *([processed_twin] if processed_twin else [])]
    before = [read_all(et, p) for p in sources]
    sidecar_tags = read_all(et, sidecar) if sidecar else {}
    merged: dict[str, Any] = {}
    for tags in [*before, {k: v for k, v in sidecar_tags.items() if k.startswith("XMP:")}]:
        merged.update(tags)

    trailer = next((t for t in map(lambda p: _trailer(et, p), reversed(sources)) if t), None)
    kept = [it for it in trailer.items if str(it.fields.get("Semantic")) != "GainMap"] if trailer else []
    if remove_gps:
        kept = [_without_gps(et, it, dst) for it in kept]

    warnings: list[str] = []
    xmp_source = next((p for p, tags in reversed(list(zip(sources, before, strict=True)))
                       if any(k.startswith("XMP:") for k in tags)), None)
    if xmp_source:
        # The whole packet first: it keeps namespaces ExifTool cannot copy tag by tag. Tag edits need a second pass.
        # A packet over 64 KB cannot go in one segment; the tag copy below splits it into extended XMP instead.
        try:
            warnings += et.edit("-overwrite_original", "-tagsFromFile", str(xmp_source), "-XMP", str(dst))
        except ExifToolError as e:
            if "too large" not in str(e):
                raise

    args: list[str] = ["-overwrite_original", "-n", "-charset", "iptc=UTF8"]
    # A rebuilt directory replaces the copied one; copying it as well would append to the list.
    keep_out = ["--XMP-GContainer:all"] if trailer and trailer.directory else []
    for source in sources:
        args += ["-tagsFromFile", str(source), *COPY, *keep_out]
    if sidecar:
        args += ["-tagsFromFile", str(sidecar), "-XMP:all", *keep_out]
    args += _adjustments(merged, size)
    if any(k.startswith("IPTC:") for k in merged) or any(k.startswith("IPTC:") for k in extra):
        args.append("-IPTC:CodedCharacterSet=UTF8")
    args += [f"-{tag}={value}" for tag, value in extra.items()]
    if remove_gps:
        args += ["-GPS:all=", "-XMP-exif:GPS*="]
    args.append("-XMP-hdrgm:all=")
    if trailer:
        args += _directory_args(trailer.directory, kept)

    thumb = scratch / "thumbnail.jpg"
    thumb.write_bytes(thumbnail)
    args += [f"-ThumbnailImage<={thumb}", str(dst)]
    try:
        warnings += et.edit(*args)
    except ExifToolError as e:
        if not xmp_source or "XMP format error" not in str(e):
            raise
        et.edit("-overwrite_original", "-XMP:all=", str(dst))  # the packet is damaged: take what can be read of it
        warnings += et.edit(*args)
    thumbnail_kept = _exif_segments(dst.read_bytes()) == 1
    if not thumbnail_kept:  # EXIF stays in one segment wherever it fits
        et.edit("-overwrite_original", "-ThumbnailImage=", str(dst))

    if kept:
        with dst.open("ab") as f:
            f.write(trailer.primary_padding + b"".join(it.data for it in kept))

    expected = {k: v for k, v in merged.items() if not _intended(k, extra, remove_gps, trailer is not None)}
    after = read_all(et, dst)
    if remove_gps and any(_is_gps(k) for k in after):
        raise ExifToolError("The GPS position could not be removed")
    losses = unexpected_losses(expected, after, tag_rules())
    return Written(list(dict.fromkeys(warnings)), thumbnail_kept, losses)


def update_kept(et: ExifTool, path: Path, *, sidecar: Path | None, extra: Mapping[str, str],
                remove_gps: bool) -> list[str]:
    """Changes to a file whose bytes are otherwise kept: the sidecar's XMP, approved tags and GPS removal."""
    if not (sidecar or extra or remove_gps):
        return []
    args = ["-overwrite_original", "-n", "-charset", "iptc=UTF8"]
    with ExitStack() as stack:
        if sidecar:
            args += ["-tagsFromFile", str(stack.enter_context(tag_source(sidecar))), "-XMP:all"]
        if any(k.startswith("IPTC:") for k in extra):
            args.append("-IPTC:CodedCharacterSet=UTF8")
        args += [f"-{tag}={value}" for tag, value in extra.items()]
        if remove_gps:
            args += ["-GPS:all=", "-XMP-exif:GPS*="]
            et.run(*args, str(path))  # a warning about the GPS fields fails: they must be known to be gone
            return et.last_minor_warnings
        return et.edit(*args, str(path))


def read_all(et: ExifTool, path: Path) -> dict[str, Any]:
    """Every tag as `Family0:Family1:Tag`; a tag found twice in one group keeps all its values in a tuple."""
    out = et.query(*VERIFY_READ, str(Path(path).absolute()))
    if not out.strip():
        return {}
    tags = json.loads(out, object_pairs_hook=_keep_duplicates)[0]
    tags.pop("SourceFile", None)
    return tags


def _keep_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    d: dict[str, Any] = {}
    for k, v in pairs:
        if k in d:
            d[k] = (*d[k], v) if isinstance(d[k], tuple) else (d[k], v)
        else:
            d[k] = v
    return d


def _split_key(key: str) -> tuple[str, str, str]:
    family, group, name = (key.split(":", 2) + ["", ""])[:3]
    return family, group, name


def unexpected_losses(expected: Mapping[str, Any], actual: Mapping[str, Any], rules: TagRules) -> list[str]:
    """`Group:Tag lost` or `Group:Tag changed` for each checked tag the output does not carry as the source had it."""
    problems = []
    for key, value in expected.items():
        family, group, name = _split_key(key)
        if not rules.checked(family, group, name):
            continue
        if key not in actual:
            problems.append(f"{group}:{name} lost")
        elif not _same(value, actual[key]):
            problems.append(f"{group}:{name} changed")
    return problems


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, tuple) or isinstance(b, tuple):
        a, b = (a if isinstance(a, tuple) else (a,)), (b if isinstance(b, tuple) else (b,))
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(sorted(a, key=repr), sorted(b, key=repr),
                                                                     strict=True))
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    x, y = _numbers(a), _numbers(b)
    if x is not None and y is not None:
        return len(x) == len(y) and all(math.isclose(p, q, rel_tol=_REL_TOL, abs_tol=1e-9)
                                        for p, q in zip(x, y, strict=True))
    return a == b


def _numbers(value: Any) -> list[float] | None:
    """The value as numbers; ExifTool prints long numbers and number lists as strings."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return [float(value)]
    if isinstance(value, str):
        try:
            return [float(v) for v in value.split()] or None
        except ValueError:
            return None
    return None


def _adjustments(merged: Mapping[str, Any], size: tuple[int, int]) -> list[str]:
    present = {k.split(":", 1)[1] for k in merged}
    args = ["-IFD0:Orientation=1"]
    args += [f"-{t}=1" for t in ORIENTATION_TAGS[1:] if t in present]
    for value, tags in ((size[0], SIZE_TAGS["width"]), (size[1], SIZE_TAGS["height"])):
        args += [f"-{t}={value}" for t in tags if t == tags[0] or t in present]
    return args


def _intended(key: str, extra: Mapping[str, str], remove_gps: bool, container: bool) -> bool:
    family, group, name = _split_key(key)
    tag = f"{group}:{name}"
    return (
        tag in extra
        or tag in ORIENTATION_TAGS
        or any(tag in tags for tags in SIZE_TAGS.values())
        or group == "XMP-hdrgm"
        or (container and group == "XMP-GContainer")
        or (remove_gps and _is_gps(key))
    )


def _is_gps(key: str) -> bool:
    family, group, name = _split_key(key)
    return group == "GPS" or (family == "XMP" and bool(_GPS_NAME.match(name)))


def _trailer(et: ExifTool, path: Path) -> _Trailer | None:
    tags = et.read(path, "XMP-GContainer:all", "XMP-GCamera:MicroVideo", "XMP-GCamera:MicroVideoOffset")
    directory = container_items(tags)
    offset = int(tags.get("XMP-GCamera:MicroVideoOffset") or 0) if tags.get("XMP-GCamera:MicroVideo") == 1 else 0
    if len(directory) < 2 and not offset:
        return None
    data = path.read_bytes()
    if len(directory) < 2:
        return _Trailer([], b"", [_Item({"Semantic": "MicroVideo"}, data[-offset:])]) if offset < len(data) else None
    spans = [int(it.get("Length") or 0) + int(it.get("Padding") or 0) for it in directory[1:]]
    start = len(data) - sum(spans)
    padding = int(directory[0].get("Padding") or 0)
    if start - padding <= 0:
        return None
    items = []
    for it, span in zip(directory[1:], spans, strict=True):
        items.append(_Item(it, data[start:start + span]))
        start += span
    first = len(data) - sum(spans)
    return _Trailer(directory, data[first - padding:first], items)


def _directory_args(directory: list[dict[str, Any]], kept: Sequence[_Item]) -> list[str]:
    if not directory:  # the older MicroVideo layout records the video's length as its offset from the end
        return [f"-XMP-GCamera:MicroVideoOffset={len(kept[0].data)}"] if kept else []
    if not kept:
        return ["-XMP-GContainer:all="]
    rebuilt = [directory[0]] + [{**it.fields, "Length": len(it.data) - int(it.fields.get("Padding") or 0)}
                                for it in kept]
    items = ",".join("{Item=" + _struct(d) + "}" for d in rebuilt)
    return ["-XMP-GContainer:all=", f"-XMP-GContainer:ContainerDirectory=[{items}]"]


def _struct(fields: Mapping[str, Any]) -> str:
    def esc(v: Any) -> str:
        return re.sub(r"([,=|{}\[\]])", r"|\1", str(v))

    return "{" + ",".join(f"{k}={esc(v)}" for k, v in fields.items()) + "}"


def _without_gps(et: ExifTool, item: _Item, near: Path) -> _Item:
    padding = int(item.fields.get("Padding") or 0)
    media, pad = item.data[:len(item.data) - padding], item.data[len(item.data) - padding:]
    tmp = near.with_name(near.name + ".item")
    tmp.write_bytes(media)
    try:
        et.run("-overwrite_original", "-GPS*=", "-UserData:GPSCoordinates=", "-Keys:GPSCoordinates=",
               "-ItemList:GPSCoordinates=", str(tmp))
        return _Item(item.fields, tmp.read_bytes() + pad)
    finally:
        tmp.unlink(missing_ok=True)


def _exif_segments(jpeg: bytes) -> int:
    """APP1 Exif segments before the image data; ExifTool splits EXIF into several when it passes 64 KB."""
    i, count = 2, 0
    while i + 4 <= len(jpeg) and jpeg[i] == 0xFF and jpeg[i + 1] not in (0xDA, 0xD9):
        n = int.from_bytes(jpeg[i + 2:i + 4], "big")
        if jpeg[i + 1] == 0xE1 and jpeg[i + 4:i + 10] == b"Exif\0\0":
            count += 1
        i += 2 + n
    return count
