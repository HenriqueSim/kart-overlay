"""What differs between Windows, Mac, and running from the source code or as an installed app."""
import os
import subprocess
import sys
from pathlib import Path

NAME = "Kart Overlay"
MAC = sys.platform == "darwin"
PACKED = getattr(sys, "frozen", False)
CODE = Path(sys._MEIPASS) if PACKED else Path(__file__).resolve().parent.parent

# Work stays next to the source code; an installed app is replaced by every update, so there
# it goes to the user's own folder.
if not PACKED:
    DATA = CODE
elif MAC:
    DATA = Path.home() / "Library" / "Application Support" / NAME
else:
    DATA = Path(os.environ.get("APPDATA") or Path.home()) / NAME

if MAC:
    FONT_FOLDERS = [Path("/System/Library/Fonts/Supplemental"), Path("/Library/Fonts"), Path.home() / "Library/Fonts"]
    _LIKE_F1 = [(FONT_FOLDERS[0] / f"{n}.ttf", n) for n in ("DIN Alternate Bold", "Arial Bold")]
else:
    _windows = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    FONT_FOLDERS = [_windows, Path.home() / "AppData/Local/Microsoft/Windows/Fonts"]
    _LIKE_F1 = [(_windows / "bahnschrift.ttf", "Bahnschrift"), (_windows / "arialbd.ttf", "Arial Bold")]
DEFAULT_FONT, _default_name = next((f for f in _LIKE_F1 if f[0].is_file()), _LIKE_F1[0])


def fonts():
    """{name: file} for the font lists, the default first. DATA/fonts is for the user's own."""
    found = {f"{_default_name} (F1 style)": str(DEFAULT_FONT)}
    for folder in (DATA / "fonts", *FONT_FOLDERS):
        if folder.is_dir():
            for f in sorted(folder.iterdir()):
                if f.suffix.lower() in (".ttf", ".otf") and f != DEFAULT_FONT:
                    found.setdefault(f.stem, str(f))
    return found


def ui(size, bold=False, mono=False):
    """A window font. In pixels, so the windows have the same size on Windows and Mac."""
    px = -round(size * 4 / 3)
    if MAC:
        return ("Menlo" if mono else "Helvetica Neue", px, "bold" if bold else "normal")
    return ("Consolas" if mono else "Segoe UI Semibold" if bold else "Segoe UI", px)


def start(window, *args):
    """Open another window of this app as its own program."""
    program = [sys.executable] if PACKED else [sys.executable, str(CODE / "main.py")]
    return subprocess.Popen([*program, window, *map(str, args)], cwd=None if PACKED else CODE)


def fit_screen():
    """Windows enlarges everything on many laptops until our windows no longer fit. Opt out there."""
    if sys.platform != "win32":
        return
    import ctypes
    try:
        if ctypes.windll.user32.GetSystemMetrics(1) < 880:      # screen height after enlarging
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
