"""Builds the jpegli wrapper and fssimu2 for this machine into app/_native/."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NATIVE = ROOT / "native"
OUT = ROOT / "app" / "_native"
BUILD = ROOT / "build"

JPEGLI_URL = "https://github.com/google/jpegli"
JPEGLI_SHA = "c7d342c25d3587ac0110c915989ad94f414b6c8d"
JPEGLI_SUBMODULES = ("third_party/highway", "third_party/libjpeg-turbo", "third_party/skcms")
FSSIMU2_URL = "https://github.com/gianni-rosato/fssimu2"
FSSIMU2_SHA = "9883fc89c5bd2c647abe788fa29e44247d9f69d3"

WINDOWS = sys.platform == "win32"


def run(cmd: list[str | Path], cwd: Path | None = None) -> None:
    print("+", " ".join(str(c) for c in cmd), flush=True)
    env = dict(os.environ, PATH=f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}")
    subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, check=True)


def venv_tool(name: str) -> str:
    local = Path(sys.executable).with_name(name + (".exe" if WINDOWS else ""))
    found = str(local) if local.exists() else shutil.which(name)
    if not found:
        sys.exit(f"{name} not found: run `uv sync` first")
    return found


def checkout(url: str, sha: str, submodules: tuple[str, ...] = ()) -> Path:
    dest = BUILD / "src" / url.rsplit("/", 1)[1]
    head = subprocess.run(
        ["git", "-C", str(dest), "rev-parse", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    if head != sha:
        shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir(parents=True)
        run(["git", "init", "-q"], cwd=dest)
        run(["git", "fetch", "-q", "--depth", "1", url, sha], cwd=dest)
        run(["git", "checkout", "-q", "FETCH_HEAD"], cwd=dest)
    if submodules:
        run(["git", "submodule", "update", "--init", "--depth", "1", *submodules], cwd=dest)
    return dest


def reject_vc_runtime_imports(dll: Path) -> None:
    dumpbin = shutil.which("dumpbin")
    if not dumpbin:
        sys.exit("dumpbin not found: run from a Visual Studio developer prompt")
    listing = subprocess.run(
        [dumpbin, "/nologo", "/dependents", str(dll)], capture_output=True, text=True, check=True
    ).stdout
    bad = [
        line.strip()
        for line in listing.splitlines()
        if line.strip().upper().startswith(("MSVCP", "VCRUNTIME"))
    ]
    if bad:
        sys.exit(f"{dll.name} needs the Visual C++ runtime: {', '.join(bad)}")


def build_jpegli() -> Path:
    src = checkout(JPEGLI_URL, JPEGLI_SHA, JPEGLI_SUBMODULES)
    cmake = venv_tool("cmake")
    build = BUILD / f"jpegli-{sys.platform}"
    if WINDOWS:
        run([cmake, "-S", NATIVE, "-B", build, "-A", "x64",
             "-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded", f"-DJPEGLI_SRC={src}"])
        run([cmake, "--build", build, "--config", "Release", "--target", "jpegliwrap"])
        lib = build / "Release" / "jpegliwrap.dll"
        reject_vc_runtime_imports(lib)
    else:
        run([cmake, "-S", NATIVE, "-B", build, "-G", "Ninja", "-DCMAKE_BUILD_TYPE=Release",
             f"-DCMAKE_MAKE_PROGRAM={venv_tool('ninja')}", f"-DJPEGLI_SRC={src}"])
        run([cmake, "--build", build, "--target", "jpegliwrap"])
        lib = build / "libjpegliwrap.dylib"
    return lib


def build_ssimu2() -> list[Path]:
    src = checkout(FSSIMU2_URL, FSSIMU2_SHA)
    out = BUILD / f"ssimu2-{sys.platform}"
    out.mkdir(parents=True, exist_ok=True)
    if WINDOWS:
        variants = [("ssimu2.dll", ["-target", "x86_64-windows-gnu", "-mcpu=x86_64"]),
                    ("ssimu2_v3.dll", ["-target", "x86_64-windows-gnu", "-mcpu=x86_64_v3"])]
    else:
        variants = [("libssimu2.dylib", ["-mcpu=baseline"])]
    libs = []
    for name, target in variants:
        run([sys.executable, "-m", "ziglang", "build-lib", "-dynamic", "-O", "ReleaseFast",
             *target, f"-femit-bin={out / name}", "src/c_abi.zig", "-lc"], cwd=src)
        if WINDOWS:
            reject_vc_runtime_imports(out / name)
        libs.append(out / name)
    return libs


def main() -> None:
    if sys.platform not in ("win32", "darwin"):
        sys.exit("only Windows and macOS are supported")
    libs = [build_jpegli(), *build_ssimu2()]
    OUT.mkdir(parents=True, exist_ok=True)
    for lib in libs:
        shutil.copy2(lib, OUT / lib.name)
        print(f"{lib.name}  {hashlib.sha256(lib.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    main()
