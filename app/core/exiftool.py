"""A persistent ExifTool process (-stay_open) shared by every call in one worker."""

from __future__ import annotations

import itertools
import json
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any

from app.core.files import when_free
from app.tools import exiftool_cmd, exiftool_config

READ_ARGS = ("-j", "-G1", "-a", "-n", "-struct", "-charset", "iptc=UTF8")
_ANSWER_S = 600  # the longest wait for an answer; the largest files take seconds
_SUMMARY = re.compile(r"\d+ (image files|files|directories) ")
_MINOR = "warning: [minor]"
_WARNING = "warning: "
_NOTHING_TO_COPY = "Warning: No writable tags set from "
_NOT_OPENED = "Error opening file"  # a warning to ExifTool, but none of that file's tags were copied
_FILE_NAMED = re.compile(r" - (/|[A-Za-z]:|\\\\).*$")  # the path ending a message
_RENAME_FAILED = "Error renaming temporary file"
_NAME_CODE = re.compile(r"%[-+]?\d*[.:]?\d*[lu]?[dDfFeEtgso]")
_CSTR_ESCAPES = str.maketrans({"\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t"})


class ExifToolError(Exception):
    pass


class ExifToolStopped(ExifToolError):
    """The ExifTool process ended in the middle of a command; the next command starts another."""


class _FileBusy(ExifToolError, PermissionError):
    """The file ExifTool wrote could not take its place: another program has the original open."""


class ExifToolMissing(Exception):
    """ExifTool itself will not start: nothing the app does with photos can work."""


def _arg_line(arg: str) -> str:
    if arg != arg.strip() or arg.startswith("#") or any(c in arg for c in "\\\n\r\t"):
        return "#[CSTR]" + arg.translate(_CSTR_ESCAPES)
    return arg


@contextmanager
def tag_source(path: Path) -> Iterator[Path]:
    """`path`, or a link to it or copy of it under a plain name: ExifTool reads `%20f` and the like in the name of a
    file it copies tags from as a formatting code, and has no way to write one literally."""
    if not _NAME_CODE.search(str(path)):
        yield path
        return
    with tempfile.TemporaryDirectory(prefix="ivet-", ignore_cleanup_errors=True) as folder:
        plain = Path(folder) / f"source{path.suffix}"
        try:
            plain.symlink_to(path.absolute())
        except OSError:  # Windows gives links only to administrators
            shutil.copyfile(path, plain)
        yield plain


def _pump(stream: IO[bytes], lines: queue.Queue[bytes]) -> None:
    for line in iter(stream.readline, b""):
        lines.put(line)
    lines.put(b"")


class ExifTool:
    def __init__(self, config: Path | None = None) -> None:
        self._config = config or exiftool_config()
        self._proc: subprocess.Popen[bytes] | None = None
        self._counter = itertools.count(1)
        self._lock = threading.Lock()
        self.last_minor_warnings: list[str] = []

    def __enter__(self) -> ExifTool:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc else None

    def start(self) -> None:
        if self._proc:
            return
        config = ["-config", str(self._config)] if self._config else []
        try:
            self._proc = subprocess.Popen(
                [*exiftool_cmd(), *config, "-stay_open", "True", "-@", "-"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
        except OSError as e:  # taken away by an antivirus
            raise ExifToolMissing(f"A part of this app, ExifTool, can't be started ({e.strerror or e}). "
                                  "Install the app again.") from e
        self._out: queue.Queue[bytes] = queue.Queue()
        self._err: queue.Queue[bytes] = queue.Queue()
        for stream, lines in ((self._proc.stdout, self._out), (self._proc.stderr, self._err)):
            threading.Thread(target=_pump, args=(stream, lines), daemon=True).start()

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if not proc:
            return
        try:
            assert proc.stdin
            proc.stdin.write(b"-stay_open\nFalse\n")
            proc.stdin.close()
            proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
            proc.wait()

    def _collect(self, lines: queue.Queue[bytes], marker: bytes) -> bytes:
        chunks = []
        while True:
            try:
                line = lines.get(timeout=_ANSWER_S)
            except queue.Empty as e:
                if self._proc:
                    self._proc.kill()
                self.close()
                raise ExifToolError("ExifTool took too long") from e
            if not line:
                self.close()
                raise ExifToolStopped("ExifTool stopped unexpectedly")
            if line.rstrip(b"\r\n") == marker:
                return b"".join(chunks)
            chunks.append(line)

    def run_bytes(self, *args: str) -> bytes:
        """Runs one command; raises on any error or non-minor warning."""
        out, messages = self._execute(args)
        self.last_minor_warnings = [m for m in messages if m.lower().startswith(_MINOR)]
        if problems := [m for m in messages if not m.lower().startswith(_MINOR)]:
            raise ExifToolError("; ".join(problems))
        return out

    def edit(self, *args: str) -> list[str]:
        """Writes to a file and returns ExifTool's warnings, as damaged metadata gives; raises on errors."""
        return [_FILE_NAMED.sub("", m) for m in when_free(lambda: self._tolerant(args)[1])]

    def query(self, *args: str) -> str:
        """What ExifTool reads from files, whatever warnings their damaged metadata gives; raises on errors."""
        return self._tolerant(args)[0].decode("utf-8", "replace")

    def _tolerant(self, args: tuple[str, ...]) -> tuple[bytes, list[str]]:
        out, messages = self._execute(args)
        if problems := [m for m in messages if not m.lower().startswith(_WARNING) or _NOT_OPENED in m]:
            raise (_FileBusy if any(_RENAME_FAILED in m for m in problems) else ExifToolError)("; ".join(problems))
        return out, messages

    def _execute(self, args: tuple[str, ...]) -> tuple[bytes, list[str]]:
        with self._lock:
            self.start()
            assert self._proc and self._proc.stdin
            n = next(self._counter)
            marker = f"{{ready{n}}}"
            lines = ["-charset", "filename=UTF8", *args, "-echo4", marker, f"-execute{n}"]
            payload = "".join(_arg_line(a) + "\n" for a in lines).encode("utf-8")
            try:
                self._proc.stdin.write(payload)
                self._proc.stdin.flush()
            except OSError as e:
                self.close()
                raise ExifToolStopped(f"ExifTool stopped unexpectedly: {e}") from e
            out = self._collect(self._out, marker.encode())
            err = self._collect(self._err, marker.encode()).decode("utf-8", "replace")
        messages = [m.strip() for m in err.splitlines()
                    if m.strip() and not _SUMMARY.match(m.strip()) and not m.startswith(_NOTHING_TO_COPY)]
        return out, messages

    def run(self, *args: str) -> str:
        return self.run_bytes(*args).decode("utf-8", "replace")

    def read_many(self, paths: list[Path], *tags: str) -> list[dict[str, Any]]:
        """Grouped tags (`Group:Tag` keys) of each file, in the order given."""
        if not paths:
            return []
        out = self.query(*READ_ARGS, *(f"-{t}" for t in tags), *(str(Path(p).absolute()) for p in paths))
        by_source = {Path(d["SourceFile"]): d for d in json.loads(out)} if out.strip() else {}
        return [by_source.get(Path(p).absolute(), {}) for p in paths]

    def read(self, path: Path, *tags: str) -> dict[str, Any]:
        return self.read_many([path], *tags)[0]
