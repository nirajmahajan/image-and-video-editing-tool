"""Installs, updates and uninstalls the Windows package the way Dad's PC will, and checks the app after each step.

Run on a Windows runner after `tools/package.py build`, with `vpk` on the PATH.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.tools import app_data_dir  # noqa: E402
from tools.package import NAME, NATIVE_QT, PACK_TITLE, pack  # noqa: E402

FIRST, SECOND = "0.0.1", "0.0.2"
WORK = Path(__file__).resolve().parent.parent / "build" / "installer-test"
INSTALL = Path(os.environ["LOCALAPPDATA"]) / NAME
EXE = INSTALL / "current" / f"{NAME}.exe"
SHORTCUTS = (Path(os.environ["USERPROFILE"]) / "Desktop" / f"{PACK_TITLE}.lnk",
             Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / f"{PACK_TITLE}.lnk")


def step(text: str) -> None:
    print(f"== {text}", flush=True)


def wait_for(what: str, ready, seconds: float = 120) -> None:
    deadline = time.monotonic() + seconds
    while not ready():
        if time.monotonic() > deadline:
            sys.exit(f"Timed out waiting for {what}")
        time.sleep(1)


def selftest(name: str, **env: str) -> dict:
    """The installed app's selftest. A start that applies an update exits at once; Velopack then restarts the app with
    the same arguments, so the report comes from the restarted app."""
    out = WORK / f"{name}.json"
    out.unlink(missing_ok=True)
    subprocess.run([str(EXE), "--selftest", str(out)], env={**os.environ, **NATIVE_QT, **env}, timeout=600)
    wait_for(out.name, out.exists, seconds=600)
    wait_for("the app to quit", lambda: not any(p.info["name"] == f"{NAME}.exe"
                                                for p in psutil.process_iter(["name"])))
    report = json.loads(out.read_text(encoding="utf-8"))
    print(json.dumps(report, indent=1), flush=True)
    if report["errors"]:
        sys.exit(f"{name}: the selftest found errors")
    return report


def main() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    releases = WORK / "releases"
    # Places set by hand and preferences live in the app's data folder, which an update or uninstall must leave alone.
    kept = app_data_dir() / "installer-test-marker"
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text("kept", encoding="utf-8")

    step(f"pack {FIRST} and install it silently")
    pack(FIRST, releases)
    setup = releases / f"{NAME}-win-Setup.exe"
    subprocess.run([str(setup), "--silent"], check=True, timeout=600)
    wait_for("the installed app", EXE.exists)
    missing = [str(s) for s in SHORTCUTS if not s.exists()]
    if missing:
        sys.exit(f"Missing shortcuts: {missing}")
    report = selftest("installed")
    assert report["installed_version"] == FIRST, report["installed_version"]

    step(f"pack {SECOND}; the installed app downloads it")
    pack(SECOND, releases)
    report = selftest("downloading", IVET_UPDATE_SOURCE=str(releases))
    assert report["installed_version"] == FIRST and report["update"] == SECOND, report

    step("the next start applies it")
    report = selftest("updated")
    assert report["installed_version"] == SECOND, report["installed_version"]

    step("started again while open, it goes to the window already there")
    env = {**os.environ, **NATIVE_QT, "IVET_UPDATE_SOURCE": str(releases)}
    first = subprocess.Popen([str(EXE)], env=env)
    time.sleep(15)
    again = subprocess.run([str(EXE)], env=env, timeout=120).returncode
    assert again == 0 and first.poll() is None, (again, first.poll())
    first.kill()
    wait_for("the app to quit", lambda: not any(p.info["name"] == f"{NAME}.exe"
                                                for p in psutil.process_iter(["name"])))

    step("uninstall")
    subprocess.run([str(INSTALL / "Update.exe"), "--uninstall", "--silent"], check=True, timeout=600)
    wait_for("the uninstall", lambda: not EXE.exists())
    left = [str(s) for s in SHORTCUTS if s.exists()]
    if left:
        sys.exit(f"Shortcuts left after uninstall: {left}")
    if not kept.exists():
        sys.exit(f"The update or uninstall removed the app's data folder {kept.parent}")
    kept.unlink()
    step("installed, updated and uninstalled")


if __name__ == "__main__":
    main()
