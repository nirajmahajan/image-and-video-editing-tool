"""Recognises the app's own outputs (tagged, or untagged but with our quantisation tables) and the old tool's."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from pathlib import Path
from typing import BinaryIO

import numpy as np

from app.core.encode import GRID
from app.core.exiftool import ExifTool
from app.core.native import jpegli_encode
from app.core.probe import Probe

_TAGS = ("AppVersion", "SettingsHash", "Steps", "ImageHash")
QuantTables = tuple[tuple[int, tuple[int, ...]], ...]


class Origin(StrEnum):
    NEW = "new"
    OURS_SAME = "ours, same settings"
    OURS_OTHER = "ours, other settings"
    OURS_UNTAGGED = "ours, tag removed"
    OLD_TOOL = "old tool"


@dataclass(frozen=True)
class Fingerprint:
    app_version: str
    settings_hash: str
    steps: tuple[str, ...]
    image_hash: str

    def tag_values(self) -> dict[str, str]:
        """`XMP-ivet` tags for `write_metadata(extra=...)`."""
        values = (self.app_version, self.settings_hash, ",".join(self.steps), self.image_hash)
        return {f"XMP-ivet:{t}": v for t, v in zip(_TAGS, values, strict=True)}


def read_fingerprint(tags: Mapping[str, object]) -> Fingerprint | None:
    values = [tags.get(f"XMP-ivet:{t}") for t in _TAGS]
    if not all(isinstance(v, str | int | float) and str(v) for v in values):
        return None
    version, settings, steps, image = map(str, values)
    return Fingerprint(version, settings, tuple(s for s in steps.split(",") if s), image)


def image_hash(et: ExifTool, path: Path) -> str:
    """SHA-256 of the image data alone, which metadata edits by any program leave unchanged; "" when ExifTool cannot
    tell the image data apart."""
    return et.query("-s3", "-api", "ImageHashType=SHA256", "-ImageDataHash", str(path)).strip()


def origin(et: ExifTool, p: Probe, current_hash: str) -> Origin:
    """Our tag decides; without it, a JPEG quantised with one of our grid steps' tables is ours too.

    A tagged file whose pixels were changed elsewhere still carries our stamp and frame, so it counts as ours.
    """
    fp = read_fingerprint(p.tags)
    if fp:
        same = fp.settings_hash == current_hash and fp.image_hash == image_hash(et, p.path)
        return Origin.OURS_SAME if same else Origin.OURS_OTHER
    if p.file_type == "JPEG" and grid_step(p.path) is not None:
        return Origin.OURS_UNTAGGED
    return Origin.NEW


def grid_step(path: Path) -> int | None:
    """The grid step whose quantisation tables the JPEG uses, if any."""
    return _grid_tables().get(quant_tables(path))


@cache
def _grid_tables() -> dict[QuantTables, int]:
    """Each step's tables for colour and grey input; they do not depend on the image (checked by a test)."""
    found: dict[QuantTables, int] = {}
    for i, distance in enumerate(GRID):
        for pixels in (np.full((16, 16, 3), 128, np.uint8), np.full((16, 16), 128, np.uint8)):
            found[_tables(jpegli_encode(pixels, distance, None))] = i
    return found


def quant_tables(path: Path) -> QuantTables:
    with path.open("rb") as f:
        return _tables(_header(f))


def _header(f: BinaryIO) -> bytes:
    """The bytes before the first scan, read segment by segment so large files are not loaded."""
    out = bytearray(f.read(2))
    if out != b"\xff\xd8":
        return bytes(out)
    while True:
        marker = f.read(4)
        if len(marker) < 4 or marker[0] != 0xFF or marker[1] in (0xDA, 0xD9):
            return bytes(out)
        out += marker + f.read(int.from_bytes(marker[2:4], "big") - 2)


def _tables(jpeg: bytes) -> QuantTables:
    tables: dict[int, tuple[int, ...]] = {}
    i = 2
    while i + 4 <= len(jpeg) and jpeg[i] == 0xFF and jpeg[i + 1] not in (0xDA, 0xD9):
        n = int.from_bytes(jpeg[i + 2:i + 4], "big")
        if jpeg[i + 1] == 0xDB:
            body, j = jpeg[i + 4:i + 2 + n], 0
            while j < len(body):
                precision, table_id = body[j] >> 4, body[j] & 15
                size = 128 if precision else 64
                raw = body[j + 1:j + 1 + size]
                values = (np.frombuffer(raw, ">u2") if precision else np.frombuffer(raw, np.uint8)).tolist()
                tables[table_id] = tuple(values)
                j += 1 + size
        i += 2 + n
    return tuple(sorted(tables.items()))


def old_tool_frame(pixels: np.ndarray) -> bool:
    """The old tool's Classic frame: a white band of `min(w, h) // 300 + 2` px outside a black band as wide.

    The bands were added around the photo, so the width is solved from the framed size.
    """
    h, w = pixels.shape[:2]
    for x in range(2, min(w, h) // 300 + 3):
        if (min(w, h) - 4 * x) // 300 + 2 != x or min(w, h) <= 4 * x:
            continue
        inner = pixels[x:-x, x:-x]
        if (np.percentile(_border_gray(pixels, x), 5) >= 200
                and np.percentile(_border_gray(inner, x), 95) <= 60):
            return True
    return False


def _border_gray(pixels: np.ndarray, x: int) -> np.ndarray:
    """The 8-bit gray levels of the outer `x` px on each side; only these strips are converted."""
    strips = []
    for strip in (pixels[:x], pixels[-x:], pixels[:, :x], pixels[:, -x:]):
        eight = strip if strip.dtype == np.uint8 else (strip >> 8).astype(np.uint8)
        strips.append((eight.mean(axis=2) if eight.ndim == 3 else eight.astype(np.float64)).ravel())
    return np.concatenate(strips)
