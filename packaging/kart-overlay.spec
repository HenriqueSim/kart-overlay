# PyInstaller recipe: python -m PyInstaller packaging/kart-overlay.spec --noconfirm
import os
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
MAC = sys.platform == "darwin"
VERSION = os.environ.get("APP_VERSION", "0.0")
(ROOT / "build").mkdir(exist_ok=True)
(ROOT / "build" / "version.txt").write_text(f"Version {VERSION}")

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "models" / "yolox_s.onnx"), "models"), (str(ROOT / "packaging" / "icon.png"), "packaging"),
           (str(ROOT / "build" / "version.txt"), "."), (str(ROOT / "THIRD-PARTY.md"), ".")],
    hiddenimports=["app", "editor", "laptimer", "recorder", "selftest"],
    excludes=["sympy", "mpmath", "matplotlib", "PyQt5", "PySide6", "IPython"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="Kart Overlay", console=False, upx=False,
          icon=str(ROOT / "packaging" / ("icon.icns" if MAC else "icon.ico")))
files = COLLECT(exe, a.binaries, a.datas, upx=False, name="Kart Overlay")
if MAC:
    app = BUNDLE(files, name="Kart Overlay.app", icon=str(ROOT / "packaging" / "icon.icns"),
                 bundle_identifier="com.github.kartoverlay", version=VERSION,
                 info_plist={"NSHighResolutionCapable": True, "LSMinimumSystemVersion": "14.0",
                             "CFBundleShortVersionString": VERSION})
