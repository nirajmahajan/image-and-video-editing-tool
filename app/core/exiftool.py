"""A persistent ExifTool process (-stay_open) shared by every call in one worker."""

from __future__ import annotations

import itertools
import json
import queue
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import IO, Any

from app.tools import exiftool_cmd, exiftool_config

READ_ARGS = ("-j", "-G1", "-a", "-n", "-struct", "-charset", "iptc=UTF8")
_SUMMARY = re.compile(r"\d+ (image files|files|directories) ")
_MINOR = "warning: [minor]"
_NOTHING_TO_COPY = "Warning: No writable tags set from "
_CSTR_ESCAPES = str.maketrans({"\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t"})


class ExifToolError(Exception):
    pass


def _arg_line(arg: str) -> str:
    if arg != arg.strip() or arg.startswith("#") or any(c in arg for c in "\\\n\r\t"):
        return "#[CSTR]" + arg.translate(_CSTR_ESCAPES)
    return arg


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
        self._proc = subprocess.Popen(
            [*exiftool_cmd(), *config, "-stay_open", "True", "-@", "-"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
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
            line = lines.get()
            if not line:
                self.close()
                raise ExifToolError("ExifTool stopped unexpectedly")
            if line.rstrip(b"\r\n") == marker:
                return b"".join(chunks)
            chunks.append(line)

    def run_bytes(self, *args: str) -> bytes:
        """Runs one command; raises on any error or non-minor warning."""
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
                raise ExifToolError(f"ExifTool stopped unexpectedly: {e}") from e
            out = self._collect(self._out, marker.encode())
            err = self._collect(self._err, marker.encode()).decode("utf-8", "replace")
        messages = [m.strip() for m in err.splitlines()
                    if m.strip() and not _SUMMARY.match(m.strip()) and not m.startswith(_NOTHING_TO_COPY)]
        self.last_minor_warnings = [m for m in messages if m.lower().startswith(_MINOR)]
        problems = [m for m in messages if not m.lower().startswith(_MINOR)]
        if problems:
            raise ExifToolError("; ".join(problems))
        return out

    def run(self, *args: str) -> str:
        return self.run_bytes(*args).decode("utf-8", "replace")

    def read_many(self, paths: list[Path], *tags: str) -> list[dict[str, Any]]:
        """Grouped tags (`Group:Tag` keys) of each file, in the order given."""
        if not paths:
            return []
        out = self.run(*READ_ARGS, *(f"-{t}" for t in tags), *(str(Path(p).absolute()) for p in paths))
        by_source = {Path(d["SourceFile"]): d for d in json.loads(out)} if out.strip() else {}
        return [by_source.get(Path(p).absolute(), {}) for p in paths]

    def read(self, path: Path, *tags: str) -> dict[str, Any]:
        return self.read_many([path], *tags)[0]
