"""`ivet process INPUT...`: the whole engine from a terminal, with progress lines and a summary."""

from __future__ import annotations

import argparse
import multiprocessing
import signal
import sys
import threading
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from app.core.encode import GRID
from app.core.exiftool import ExifTool, ExifToolMissing
from app.core.places import Overrides, content_hash, empty_overrides
from app.core.settings import DATE_FORMATS, DEFAULT_OWNER, FrameStyle, Mode, Resize, Settings, StampStyle
from app.jobs.pipeline import FileResult
from app.jobs.plan import MB, PlanError, plan_batch
from app.jobs.report import write_report
from app.jobs.scheduler import BatchStopped, Progress, run_batch
from app.tools import app_data_dir

EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 2


def _resize(text: str) -> Resize:
    if text == "none":
        return "none"
    kind, _, value = text.partition(":")
    if kind not in ("long", "pct") or not value.isdigit() or int(value) <= 0:
        raise argparse.ArgumentTypeError("use long:PIXELS, pct:PERCENT or none")
    return ("long" if kind == "long" else "pct"), int(value)


def _mode(text: str) -> tuple[Mode, int | None, float | None]:
    """The mode with its manual step (0 is the finest of the grid) or its target size in MB."""
    kind, _, value = text.partition(":")
    try:
        if kind in ("auto", "unchanged") and not value:
            return Mode(kind), None, None
        if kind == "manual" and 0 <= int(value) < len(GRID):
            return Mode.MANUAL, int(value), None
        if kind == "target" and float(value) > 0:
            return Mode.TARGET, None, float(value)
    except ValueError:
        pass
    raise argparse.ArgumentTypeError(f"use auto, unchanged, manual:0..{len(GRID) - 1} or target:MB")


def _place_for(text: str) -> tuple[Path, str]:
    path, sep, place = text.partition("=")
    if not sep or not path or not place.strip():
        raise argparse.ArgumentTypeError("use PATH=TEXT")
    return Path(path), place.strip()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ivet", description="Stamp, frame and shrink photos, keeping metadata.")
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("process", help="process photos and folders into an output folder")
    p.add_argument("inputs", nargs="+", type=Path, metavar="INPUT", help="photos or folders (searched recursively)")
    p.add_argument("--out", type=Path, help='output folder; default "<input> (processed)" beside the input')
    p.add_argument("--owner", help=f'owner line; default "{DEFAULT_OWNER}", "" for none')
    p.add_argument("--place", help="one place for every photo instead of the automatic one")
    p.add_argument("--place-for", type=_place_for, action="append", default=[], metavar="PATH=TEXT",
                   help="a place for one photo or every photo under a folder (repeatable)")
    p.add_argument("--date-format", choices=DATE_FORMATS, default=DATE_FORMATS[0])
    p.add_argument("--corner", choices=("tl", "tr", "bl", "br"), default="br", help="stamp corner")
    p.add_argument("--frame", choices=("none", "classic", "mat", "band"), default="classic")
    p.add_argument("--resize", type=_resize, default="none", metavar="long:N|pct:N|none")
    p.add_argument("--mode", type=_mode, default=(Mode.AUTO, None, None),
                   metavar="auto|unchanged|manual:STEP|target:MB")
    p.add_argument("--online-places", action="store_true", help="name places with OpenStreetMap (sends GPS)")
    p.add_argument("--no-write-back", action="store_true", help="do not write the chosen place into the metadata")
    p.add_argument("--remove-gps", action="store_true", help="remove GPS coordinates from the outputs")
    p.add_argument("--use-raw", action="store_true", help="for raw + JPEG shots, take the pixels from the raw")
    return parser


def _settings(args: argparse.Namespace) -> Settings:
    mode, step, target = args.mode
    return Settings(date_format=args.date_format, stamp=StampStyle(corner=args.corner),
                    frame=FrameStyle(kind=args.frame), resize=args.resize, mode=mode, manual_step=step,
                    target_mb=target, use_raw=args.use_raw, write_back_place=not args.no_write_back,
                    remove_gps=args.remove_gps, online_places=args.online_places, out_root=args.out)


def _overrides(args: argparse.Namespace) -> Overrides:
    o = empty_overrides()
    owner = DEFAULT_OWNER if args.owner is None else args.owner.strip()
    o["owner"].session = owner or None
    if args.place:
        o["place"].session = args.place.strip()
    for path, text in args.place_for:
        target = path.resolve()
        if target.is_dir():
            o["place"].folder[target] = text
        elif target.is_file():
            o["place"].photo[content_hash(target)] = text
        else:
            raise PlanError(f"--place-for: not found: {path}")
    return o


def _megabytes(n: int) -> str:
    return f"{n / MB:,.1f} MB"


def _duration(seconds: float) -> str:
    minutes, s = divmod(round(seconds), 60)
    return f"{minutes} min {s:02} s" if minutes else f"{s} s"


def _print_progress(p: Progress, last: list[int]) -> None:
    if p.done == last[0]:
        return
    last[0] = p.done
    eta = f", about {_duration(p.eta_s)} left" if p.eta_s is not None else ""
    print(f"[{p.done}/{p.total}]{eta}", file=sys.stderr, flush=True)


def _summary(results: Sequence[FileResult], skipped: int, total: int, report: Path | None, cancelled: bool) -> None:
    kinds = Counter("copied" if r.mode == "copied" and r.status == "done" else r.status for r in results)
    print(f"Processed {kinds['done']}, passed through {kinds['passed']}, copied {kinds['copied']}, "
          f"skipped {skipped}, failed {kinds['failed']}.")
    photos = [r for r in results if r.status == "done" and r.mode != "copied" and r.bytes_out is not None]
    if photos:
        print(f"Photos: {_megabytes(sum(r.bytes_in or 0 for r in photos))} → "
              f"{_megabytes(sum(r.bytes_out or 0 for r in photos))}")
    for r in results:
        if r.status == "failed":
            print(f"Failed: {r.src}: {'; '.join(r.warnings)}")
    warned = sum(1 for r in results if r.status != "failed" and r.mode != "copied" and r.warnings)
    if warned:
        print(f"{warned} files have notes in the report.")
    if cancelled:
        print(f"Stopped after {len(results)} of {total} files. Run the same command again to continue.")
    if report:
        print(f"Report: {report}")


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
    except SystemExit as e:  # argparse has printed the usage or the error
        return e.code if isinstance(e.code, int) else EXIT_USAGE
    settings = _settings(args)
    cancel = threading.Event()

    def stop(*_: Any) -> None:
        if cancel.is_set():
            raise KeyboardInterrupt
        cancel.set()
        print("Stopping after the photos in progress (Ctrl+C again to quit at once)…", file=sys.stderr, flush=True)

    previous = signal.signal(signal.SIGINT, stop)
    try:
        with ExifTool() as et:
            batch = plan_batch(args.inputs, settings, _overrides(args), et, app_data_dir())
        print(f"{len(batch.photos)} photos to process, {len(batch.copies)} other files to copy, "
              f"{len(batch.skipped)} skipped. Output: {batch.out_root}", flush=True)
        if batch.short_of_space:
            print(f"Warning: the output drive has {_megabytes(batch.bytes_free)} free and this batch may need up to "
                  f"{_megabytes(batch.bytes_needed)}.", file=sys.stderr, flush=True)
        last = [-1]
        results: list[FileResult] = []
        try:
            run_batch(batch, settings, lambda p: _print_progress(p, last), cancel, on_result=results.append)
        except BatchStopped as e:
            print(f"ivet: {e}", file=sys.stderr)
    except (PlanError, ExifToolMissing) as e:
        print(f"ivet: {e}", file=sys.stderr)
        return EXIT_USAGE
    finally:
        signal.signal(signal.SIGINT, previous)
    try:
        report = write_report(results, batch.skipped, batch.out_root)
    except OSError as e:
        print(f"ivet: the report could not be written: {e}", file=sys.stderr)
        report = None
    _summary(results, len(batch.skipped), len(batch.photos) + len(batch.copies), report, cancel.is_set())
    return EXIT_FAILED if any(r.status == "failed" for r in results) else EXIT_OK


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
