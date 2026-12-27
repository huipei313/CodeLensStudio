# PyInstaller description of the Windows program. Run it through build.ps1.
import re
import sys
from pathlib import Path

from PyInstaller.utils.win32 import versioninfo as v

ROOT = Path(SPECPATH).parent
sys.path.insert(0, SPECPATH)
from licenses import collect  # noqa: E402

VERSION = re.search(r'__version__ = "(.+)"', (ROOT / "backend/codelens/__init__.py").read_text("utf-8"))[1]
NAME = "CodeLensStudio"
numbers = tuple(int(part) for part in VERSION.split(".")) + (0,)

info = v.VSVersionInfo(
    ffi=v.FixedFileInfo(filevers=numbers, prodvers=numbers),
    kids=[
        v.StringFileInfo([
            v.StringTable("080404B0", [
                v.StringStruct("CompanyName", "CodeLens Studio"),
                v.StringStruct("FileDescription", "CodeLens Studio"),
                v.StringStruct("FileVersion", VERSION),
                v.StringStruct("InternalName", NAME),
                v.StringStruct("OriginalFilename", f"{NAME}.exe"),
                v.StringStruct("ProductName", "CodeLens Studio"),
                v.StringStruct("ProductVersion", VERSION),
            ]),
        ]),
        v.VarFileInfo([v.VarStruct("Translation", [0x0804, 1200])]),
    ],
)

build_meta = ROOT / "build/build.json"
datas = [
    (str(ROOT / "frontend/dist"), "frontend"),
    (str(ROOT / "backend/codelens/icon.ico"), "codelens"),
    (str(collect(ROOT, Path(workpath) / "licenses")), "licenses"),
]
if build_meta.is_file():
    datas.append((str(build_meta), "codelens"))

a = Analysis(
    [str(ROOT / "packaging/launch.py")],
    pathex=[str(ROOT / "backend")],
    datas=datas,
    hiddenimports=["codelens.text_search", "webview.platforms.winforms", "webview.platforms.edgechromium"],
    # Not used by the application, but found next to its dependencies or in the standard library.
    excludes=[
        "IPython", "PIL", "_pytest", "cefpython3", "curses", "gi", "lib2to3", "matplotlib", "numpy", "pandas",
        "pip", "pygments", "pymupdf.layout", "pymupdf4llm", "pytest", "qtpy", "rich", "ruff", "setuptools", "tkinter", "unittest",
        "webview.platforms.android", "webview.platforms.cef", "webview.platforms.cocoa", "webview.platforms.gtk",
        "webview.platforms.qt",
    ],
    noarchive=False,
)

# The table recognition models take 50 MB and need a runtime that is not included. pywebview insists on the
# folders of all three processor types, so those stay.
UNUSED = re.compile(r"mupdf-devel|pymupdf[\\/]layout|pywebview-android|WebBrowserInterop\.x86", re.I)
a.datas = [item for item in a.datas if not UNUSED.search(item[0])]
a.binaries = [item for item in a.binaries if not UNUSED.search(item[0])]

exe = EXE(
    PYZ(a.pure),
    a.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    icon=str(ROOT / "backend/codelens/icon.ico"),
    version=info,
    console=False,
    upx=False,
)
COLLECT(exe, a.binaries, a.datas, name=NAME, upx=False)
