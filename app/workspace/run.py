"""What a finished or stopped batch did, in the numbers its summary shows."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.jobs.pipeline import KEPT, RAW_PREVIEW_USED, FileResult


@dataclass(frozen=True)
class RunSummary:
    results: tuple[FileResult, ...]  # in finishing order
    total: int  # files the batch held
    out_root: Path
    report: Path | None  # None when it could not be saved
    seconds: float
    stopped: bool
    error: str | None = None  # why the batch ended early, when it broke rather than finished

    @property
    def processed(self) -> tuple[FileResult, ...]:
        return tuple(r for r in self.results if r.status == "done" and r.mode not in ("copied", KEPT))

    @property
    def unchanged(self) -> tuple[FileResult, ...]:
        """Photos kept as they were, and other files copied."""
        return tuple(r for r in self.results if r.status == "passed" or (r.status == "done" and r.mode == "copied"))

    @property
    def failed(self) -> tuple[FileResult, ...]:
        return tuple(r for r in self.results if r.status == "failed")

    @property
    def noted(self) -> tuple[FileResult, ...]:
        """Photos that finished with notes in the report."""
        return tuple(r for r in self.results if r.status != "failed" and r.mode != "copied" and r.warnings)

    @property
    def raw_previews(self) -> frozenset[Path]:
        """Raw photos made from the camera's small preview, because their raw data could not be read."""
        return frozenset(r.src for r in self.results if RAW_PREVIEW_USED in r.warnings)

    @property
    def space(self) -> tuple[int, int]:
        """Bytes in and out over the photos written or kept; copies of other files are left out."""
        photos = [r for r in self.results if r.mode != "copied" and r.status in ("done", "passed")]
        return sum(r.bytes_in or 0 for r in photos), sum(r.bytes_out or 0 for r in photos)
