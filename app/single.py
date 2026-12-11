"""One window at a time: the app, started again, brings the window already open to the front.

A second window would write the same output files as the first, and starting it would install a waiting update, which
closes the first in the middle of its work.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Sequence
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from app.tools import APP_NAME, app_data_dir

_CONNECT_MS = 1000
_ANSWER_MS = 20_000  # an old PC takes a while to open the first window, which answers only then
_ANSWER = b"ok\n"


class Other(Enum):
    NONE = "no window is open"
    SHOWN = "the open window came to the front"
    BUSY = "a window is open but did not answer"


def _name() -> str:
    """One per user: each has their own app folder."""
    return f"{APP_NAME}-{hashlib.sha256(str(app_data_dir()).encode()).hexdigest()[:12]}"


def hand_over(paths: Sequence[str]) -> Other:
    """Asks a window already open to come to the front and take `paths`."""
    socket = QLocalSocket()
    socket.connectToServer(_name())
    if not socket.waitForConnected(_CONNECT_MS):
        return Other.NONE
    if sys.platform == "win32":  # only the app the user just started may put a window in front
        import ctypes

        ctypes.windll.user32.AllowSetForegroundWindow(-1)
    socket.write(json.dumps([str(Path(p).absolute()) for p in paths]).encode() + b"\n")
    socket.flush()
    answered = socket.waitForReadyRead(_ANSWER_MS) and bytes(socket.readAll().data()) == _ANSWER
    return Other.SHOWN if answered else Other.BUSY


class OpenWindow(QObject):
    """Answers the app when it is started again."""

    asked = Signal(list)  # list[Path]

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._connected)
        if not self._server.listen(_name()):
            QLocalServer.removeServer(_name())  # left by a window that crashed
            self._server.listen(_name())

    def close(self) -> None:
        self._server.close()

    def _connected(self) -> None:
        while (socket := self._server.nextPendingConnection()) is not None:
            socket.disconnected.connect(socket.deleteLater)  # once the other side has its answer, and leaves
            paths = self._read(socket)
            if paths is not None:
                self.asked.emit(paths)

    @staticmethod
    def _read(socket: QLocalSocket) -> list[Path] | None:
        while not socket.canReadLine():  # the other side writes as soon as it is connected
            if not socket.waitForReadyRead(_CONNECT_MS):
                return None
        try:
            paths = [Path(p) for p in json.loads(bytes(socket.readLine().data()))]
        except (ValueError, TypeError):
            return None
        socket.write(_ANSWER)
        socket.flush()
        return [p for p in paths if p.exists()]
