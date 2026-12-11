import subprocess
import sys
from pathlib import Path

import pytest

from app import single
from app.single import OpenWindow, Other, hand_over
from tests.conftest import wait_until

REPO = str(Path(__file__).parent.parent)
START = """
import sys
sys.path.insert(0, sys.argv[1])
from app.single import hand_over
print(hand_over(sys.argv[2:]).name)
"""
CRASH = """
import os, sys
sys.path.insert(0, sys.argv[1])
from PySide6.QtCore import QCoreApplication
from app.single import OpenWindow
app = QCoreApplication([])
window = OpenWindow()
os._exit(1)
"""


@pytest.fixture(autouse=True)
def app_dir(qapp, monkeypatch, tmp_path):
    monkeypatch.setenv("IVET_APP_DIR", str(tmp_path / "app"))


@pytest.fixture
def open_window():
    made = OpenWindow()
    yield made
    made.close()


def start_again(*paths) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", START, REPO, *map(str, paths)], stdout=subprocess.PIPE, text=True)


def test_the_first_start_finds_no_window():
    assert hand_over([]) is Other.NONE


def test_a_second_start_goes_to_the_open_window(open_window, tmp_path):
    (tmp_path / "दिवाळी").mkdir()
    asked: list[list[Path]] = []
    open_window.asked.connect(asked.append)
    again = start_again(tmp_path / "दिवाळी", tmp_path / "gone")
    wait_until(lambda: again.poll() is not None)
    assert again.stdout.read().strip() == "SHOWN"
    assert asked == [[tmp_path / "दिवाळी"]]
    open_window.close()
    assert hand_over([]) is Other.NONE


def test_a_window_that_does_not_answer(open_window, monkeypatch):
    monkeypatch.setattr(single, "_ANSWER_MS", 200)
    assert hand_over([]) is Other.BUSY  # this thread waits, so the window here never gets to answer


def test_a_window_that_crashed_leaves_nothing_in_the_way():
    subprocess.run([sys.executable, "-c", CRASH, REPO], check=False)
    assert hand_over([]) is Other.NONE
    window = OpenWindow()
    again = start_again()
    wait_until(lambda: again.poll() is not None)
    assert again.stdout.read().strip() == "SHOWN"
    window.close()


def test_the_window_comes_forward_with_what_the_app_was_started_with(window, monkeypatch, tmp_path):
    opened = []
    monkeypatch.setattr(window, "open_paths", opened.append)
    window.showMinimized()
    window.come_forward([tmp_path])
    assert not window.isMinimized() and opened == [[tmp_path]]
    window.batches.running = True
    window.come_forward([tmp_path])  # nothing can be added while photos are being made
    window.batches.running = False
    assert len(opened) == 1
