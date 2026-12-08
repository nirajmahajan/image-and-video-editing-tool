"""Builds the jpegli wrapper, fssimu2 and FriBiDi for this machine into app/_native/."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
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
# Pillow shapes Devanagari and other complex scripts only when it can load FriBiDi.
FRIBIDI_URL = "https://github.com/fribidi/fribidi/releases/download/v1.0.18/fribidi-1.0.18.tar.xz"
FRIBIDI_SHA256 = "1de5e8073d035388b71d0b2d452b1da1f8caeea8a7702997b401fe1b6250727f"
FRIBIDI_SOURCES = (
    "fribidi.c", "fribidi-arabic.c", "fribidi-bidi.c", "fribidi-bidi-types.c", "fribidi-char-sets.c",
    "fribidi-char-sets-cap-rtl.c", "fribidi-char-sets-cp1255.c", "fribidi-char-sets-cp1256.c",
    "fribidi-char-sets-iso8859-6.c", "fribidi-char-sets-iso8859-8.c", "fribidi-char-sets-utf8.c",
    "fribidi-deprecated.c", "fribidi-joining.c", "fribidi-joining-types.c", "fribidi-mirroring.c",
    "fribidi-brackets.c", "fribidi-run.c", "fribidi-shape.c",
)
FRIBIDI_CONFIG_H = """#define HAVE_MEMMOVE 1
#define HAVE_MEMSET 1
#define HAVE_STRDUP 1
#define HAVE_STDLIB_H 1
#define HAVE_STRING_H 1
#define HAVE_MEMORY_H 1
#define HAVE_STRINGIZE 1
"""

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


def unpack_release(url: str, sha256: str) -> Path:
    archive = BUILD / "downloads" / sha256
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        part = archive.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=300) as response, part.open("wb") as f:
            shutil.copyfileobj(response, f)
        if hashlib.sha256(part.read_bytes()).hexdigest() != sha256:
            part.unlink()
            sys.exit(f"{url}: SHA-256 mismatch")
        part.replace(archive)
    dest = BUILD / "src" / url.rsplit("/", 1)[1].removesuffix(".tar.xz")
    if not dest.exists():
        with tarfile.open(archive, "r:xz") as tar:
            tar.extractall(dest.parent, filter="data")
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


def build_fribidi() -> Path:
    src = unpack_release(FRIBIDI_URL, FRIBIDI_SHA256)
    out = BUILD / f"fribidi-{sys.platform}"
    out.mkdir(parents=True, exist_ok=True)
    version = src.name.split("-")[1]
    major, minor, micro = version.split(".")
    config = (src / "lib" / "fribidi-config.h.in").read_text()
    for key, value in {
        "configure_input": "generated by native/build.py", "PACKAGE": "fribidi", "PACKAGE_NAME": "GNU FriBidi",
        "PACKAGE_BUGREPORT": "https://github.com/fribidi/fribidi/issues/new", "FRIBIDI_VERSION": version,
        "FRIBIDI_MAJOR_VERSION": major, "FRIBIDI_MINOR_VERSION": minor, "FRIBIDI_MICRO_VERSION": micro,
        "FRIBIDI_INTERFACE_VERSION": "4", "SIZEOF_INT": "4",
        "FRIBIDI_MSVC_BUILD_PLACEHOLDER": "#undef FRIBIDI_BUILT_WITH_MSVC",
    }.items():
        config = config.replace(f"@{key}@", value)
    (out / "fribidi-config.h").write_text(config)
    (out / "config.h").write_text(FRIBIDI_CONFIG_H)
    if WINDOWS:
        name = "fribidi.dll"
        target = ["-target", "x86_64-windows-gnu", "-DFRIBIDI_BUILD", "-DFRIBIDI_ENTRY=__declspec(dllexport)"]
    else:
        name = "libfribidi.dylib"
        target = ["-target", "aarch64-macos", "-Wl,-install_name,@rpath/libfribidi.dylib"]
    run([sys.executable, "-m", "ziglang", "cc", "-shared", "-O2", "-fvisibility=hidden", "-DHAVE_CONFIG_H",
         *target, "-I", out, "-I", src / "lib", "-I", src,
         *(src / "lib" / f for f in FRIBIDI_SOURCES), "-o", out / name])
    if WINDOWS:
        reject_vc_runtime_imports(out / name)
    return out / name


def main() -> None:
    if sys.platform not in ("win32", "darwin"):
        sys.exit("only Windows and macOS are supported")
    libs = [build_jpegli(), *build_ssimu2(), build_fribidi()]
    OUT.mkdir(parents=True, exist_ok=True)
    for lib in libs:
        shutil.copy2(lib, OUT / lib.name)
        print(f"{lib.name}  {hashlib.sha256(lib.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    main()
