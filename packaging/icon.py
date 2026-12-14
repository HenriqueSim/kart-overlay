"""Draws the app icon. Run once after changing it: python packaging/icon.py"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from kartpos.overlay import _text      # noqa: E402
from kartpos.system import DEFAULT_FONT  # noqa: E402

N = 1024
img = Image.new("RGBA", (N, N), (0, 0, 0, 0))
shape = Image.new("L", (N, N), 0)
ImageDraw.Draw(shape).rounded_rectangle((64, 64, N - 64, N - 64), 200, fill=255)
face = Image.new("RGBA", (N, N), (20, 20, 28, 255))
ImageDraw.Draw(face).polygon([(64, 64), (330, 64), (150, N - 64), (64, N - 64)], fill=(225, 6, 0, 255))
text = _text("P1", str(DEFAULT_FONT), 400, True)
face.paste((255, 255, 255, 255), ((N - text.width) // 2 + 70, (N - text.height) // 2), text)
img.paste(face, (0, 0), shape)
here = Path(__file__).parent
img.resize((256, 256), Image.Resampling.LANCZOS).save(here / "icon.png")
img.save(here / "icon.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
img.save(here / "icon.icns")
