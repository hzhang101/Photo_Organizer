# PyInstaller build specification. The source photo and backup folders are not included.
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, copy_metadata

webview_datas, webview_binaries, webview_hidden = collect_all("webview")
heif_datas, heif_binaries, heif_hidden = collect_all("pillow_heif")
third_party = ["pywebview", "pillow", "pillow-heif", "pythonnet", "clr_loader", "cffi", "pycparser", "bottle", "proxy_tools", "typing_extensions", "setuptools", "pyinstaller", "numpy", "onnxruntime", "flatbuffers", "protobuf"]
license_metadata = sum((copy_metadata(package) for package in third_party), [])
python_license = Path(sys.base_prefix) / "LICENSE.txt"
if not python_license.exists():
    raise FileNotFoundError(f"Python license not found: {python_license}")
analysis = Analysis(
    ["desktop_app.py"],
    pathex=[],
    binaries=webview_binaries + heif_binaries,
    datas=webview_datas + heif_datas + license_metadata + [
        (str(python_license), "licenses/Python"),
        ("models/clip-vit-b32-int8.onnx", "models"),
        ("models/aesthetic-v1-vit-b32.f32", "models"),
        ("models/LICENSE-clip.txt", "models"),
        ("models/LICENSE-aesthetic.txt", "models"),
        ("photo_organizer/review.html", "photo_organizer"),
    ],
    hiddenimports=webview_hidden + heif_hidden + ["webview.platforms.winforms", "webview.platforms.edgechromium"],
    excludes=["tkinter", "pytest", "unittest", "matplotlib"],
    noarchive=False,
)
archive = PYZ(analysis.pure)
executable = EXE(
    archive, analysis.scripts, [], exclude_binaries=True,
    name="PhotoOrganizer", console=False, icon="photo_organizer.ico",
)
bundle = COLLECT(executable, analysis.binaries, analysis.datas, name="PhotoOrganizer")
