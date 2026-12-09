# PyInstaller build of the app, one folder; tools/package.py runs it with the icons it drew in IVET_ICON_DIR.
import os
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
sys.path.insert(0, str(ROOT))
from app import __version__  # noqa: E402
from tools.package import BUNDLE_ID, NAME, TITLE  # noqa: E402

icons = Path(os.environ["IVET_ICON_DIR"])
mac = sys.platform == "darwin"

a = Analysis(
    [str(ROOT / "packaging" / "start.py")],
    pathex=[str(ROOT)],
    binaries=[(str(p), "app/_native") for p in sorted((ROOT / "app" / "_native").iterdir()) if p.is_file()],
    datas=[
        (str(ROOT / "app" / "_vendor"), "app/_vendor"),
        (str(ROOT / "app" / "ui" / "assets"), "app/ui/assets"),
        (str(ROOT / "app" / "core" / "ivet.config"), "app/core"),
        (str(ROOT / "LICENSE"), "."),
    ],
    excludes=["tkinter"],
)
# Each vendored tool runs from its own folder and loads its libraries there. PyInstaller would also copy the libraries
# its programs link to into the app's top folder: on Windows a second, unused 80 MB of ffmpeg and Perl.
vendor = (ROOT / "app" / "_vendor").resolve()
a.binaries = [b for b in a.binaries if len(Path(b[0]).parts) > 1 or not Path(b[1]).resolve().is_relative_to(vendor)]
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    console=False,
    upx=False,
    icon=str(icons / ("app.icns" if mac else "app.ico")),
)
folder = COLLECT(exe, a.binaries, a.datas, name=NAME, upx=False)
if mac:
    app = BUNDLE(
        folder,
        name=f"{NAME}.app",
        icon=str(icons / "app.icns"),
        bundle_identifier=BUNDLE_ID,
        version=__version__,
        info_plist={
            "CFBundleDisplayName": TITLE,
            "CFBundleName": TITLE,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "13.0",
        },
    )
