"""Draws the moving example on the download page with the app's own code and invented names.

Run after changing the look: python packaging/demo.py
"""
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from kartpos import laps, overlay, timer_art, tower      # noqa: E402

SIZE, FPS, SECONDS = (1280, 720), 20, 13
NAMES = ["VERA VELOZ", "NUNO NITRO", "RITA RAPIDA", "CARLOS CURVA", "TITO TRAVAO", "YOU", "PIA PNEU",
         "MAX MOTOR", "LENA LENTA", "TOMAS TARTARUGA"]
ME, LAPS = 5, [67.214, 66.087, 66.5]
line = 8.0                                  # s, when the second lap ends
start = line - LAPS[0] - LAPS[1]
passages = [start + t for t in laps.starts(LAPS)]
order = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]
after = [0, 1, 2, 5, 3, 4, 6, 7, 8, 9]
sheet = {"drivers": [{"name": n} for n in NAMES], "driver": ME, "passages": passages, "chart": {"order": [order, order, after, after]}}
scene = tower.Scene([(0.0, 6), (2.0, 5), (5.0, 4)], sheet, True, False)
style = overlay.Style(total=len(NAMES), scale=1.5)
clock = overlay.Style(corner="Bottom left", scale=1.4)
timer = timer_art.Timer(passages, LAPS)
frames = []
for n in range(FPS * SECONDS):
    t = n / FPS
    img = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    timer_art.draw_on(img, clock, timer, t)
    badge = scene.picture(style, *scene.index_at(t), overlay.unit_for(style, SIZE), SIZE)
    img.paste(badge, overlay.place(style, SIZE, badge.size), badge)
    frames.append(img)
docs = ROOT / "docs"
frames[0].save(docs / "example.webp", save_all=True, append_images=frames[1:], duration=1000 // FPS, loop=0,
               quality=70, method=4, minimize_size=True)
frames[round(9.5 * FPS)].save(docs / "example-still.webp", quality=85)
frames[round(5.25 * FPS)].save(sys.argv[1]) if len(sys.argv) > 1 else None
