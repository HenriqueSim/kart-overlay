"""Draws the lap timer (bottom corner) and the new-best banner (top), and exports them."""
import math
import os
import shutil
import subprocess
import tempfile
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

from . import laps as L
from .overlay import DARK, FFMPEG, FORMATS, GREEN, NO_WINDOW, RED, WHITE, _paste, _text

CORNERS = ["Bottom left", "Bottom right"]
PURPLE, YELLOW, GREY = (176, 62, 255), (255, 205, 40), (165, 165, 178)
COLOR = {"first": WHITE, "best": GREEN, "fastest": PURPLE, "slower": WHITE}
GLOW = 1.6         # s, the LAST row lights up after crossing the line
BANNER = 5.0       # s on screen
TITLES = {"best": "NEW BEST LAP", "fastest": "FASTEST LAP"}
WORKERS = 4


class Timer:
    """Everything the picture depends on: passages of the line and the judged laps."""

    def __init__(self, passages, laps, others=(), banner=True):
        self.passages = sorted(passages)
        self.laps = L.judge(laps, others)
        self.gap = max((L.delta(x["gap"]) for x in self.laps if x["gap"] is not None), key=len, default="+0.000")
        self.banners = []
        if banner:
            for at, lap in zip(self.passages[1:], self.laps):
                if lap["rank"] in TITLES:
                    self.banners.append((at, lap))

    def state(self, t):
        """(laps completed, running clock or None after the finish, seconds since the line)"""
        k = bisect_right(self.passages, t + 1e-6)
        if not k:
            return 0, 0.0, 99.0
        done = min(k - 1, len(self.laps))
        age = max(0.0, t - self.passages[k - 1])
        return done, (age if k <= len(self.laps) else None), age if k > 1 else 99.0

    def banner_at(self, t):
        """(lap, seconds on screen) or None"""
        for at, lap in reversed(self.banners):
            if at - 1e-6 <= t < at + BANNER:
                return lap, max(0.0, t - at)
        return None


def _mix(a, b, k):
    return tuple(round(x + (y - x) * k) for x, y in zip(a, b))


@lru_cache(maxsize=2048)
def _number(text, font, h, f1):
    """Text whose digits are all equally wide, so a running clock does not shake."""
    lean = round(h * 0.20) if f1 else 0
    cell = max(_text(d, font, h, f1).width for d in "0123456789") - lean
    gap = max(1, round(h * 0.06))
    x, parts = 0, []
    for c in text:
        m = _text(c, font, h, f1)
        own = m.width - lean
        wide = cell if c.isdigit() else own
        parts.append((m, x + (wide - own) // 2))
        x += wide + gap
    out = Image.new("L", (max(1, x - gap + lean), h + 2), 0)
    for m, at in parts:
        layer = Image.new("L", out.size, 0)
        layer.paste(m, (at, 0))
        out = ImageChops.lighter(out, layer)
    return out


@lru_cache(maxsize=32)
def _slab(w, h, skew, x0=0, x1=None):
    """Antialiased parallelogram, or a vertical stripe of it from x0 to x1."""
    s, x1 = 4, w - skew if x1 is None else x1
    m = Image.new("L", (w * s, h * s), 0)
    ImageDraw.Draw(m).polygon([((x0 + skew) * s, 0), ((x1 + skew) * s, 0), (x1 * s, h * s), (x0 * s, h * s)], fill=255)
    return m.resize((w, h), Image.Resampling.LANCZOS)


def unit_for(style, size):
    return max(24, round(size[1] * 0.10 * style.scale))


@lru_cache(maxsize=16)
def _layout(font, f1, u, gap):
    rows = [round(u * x) for x in (0.36, 0.66, 0.40, 0.42)]
    h, skew, bar = sum(rows), round(u * .20), round(u * .08)
    x = skew + bar + round(u * .12)
    label = max(_text(t, font, round(u * .15), f1).width for t in ("LAST", "BEST"))
    time_x = x + label + round(u * .13)
    gap_x = time_x + _number("0:00.000", font, round(u * .22), f1).width + round(u * .12)
    w = gap_x + _number(gap, font, round(u * .17), f1).width + round(u * .12) + skew // 2
    return rows, w, h, skew, bar, x, time_x, gap_x


@lru_cache(maxsize=64)
def _still(font, f1, u, gap, done, total, last, glow):
    """The panel without the running clock. `last` is a judged lap as a tuple, or None."""
    rows, w, h, skew, bar, x, time_x, gap_x = _layout(font, f1, u, gap)
    img = Image.new("RGBA", (w, h), DARK + (255,))
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, w, rows[0]), fill=(44, 44, 58, 255))
    y2, y3 = rows[0] + rows[1], rows[0] + rows[1] + rows[2]
    color = COLOR[last[3]] if last else WHITE
    if glow:
        draw.rectangle((0, y2, w, y3), fill=_mix(DARK, color if last[3] != "slower" else YELLOW, 0.55 * glow) + (255,))

    def put(mask, left, top, height, c):
        _paste(img, mask, (left, top + (height - mask.height) // 2), c)
    put(_text(f"LAP {min(done + 1, total)}/{total}", font, round(u * .17), f1), x, 0, rows[0], WHITE)
    put(_text("LAST", font, round(u * .15), f1), x, y2, rows[2], _mix(GREY, WHITE, glow))
    put(_text("BEST", font, round(u * .15), f1), x, y3, rows[3], GREY)
    blank = "-:--.---"
    big = round(u * .22)
    put(_number(L.show(last[0]) if last else blank, font, big, f1), time_x, y2, rows[2],
        _mix(color, WHITE, glow) if last else GREY)
    if last and last[3] == "slower":
        put(_number(L.delta(last[2]), font, round(u * .17), f1), gap_x, y2, rows[2], _mix(YELLOW, WHITE, glow))
    put(_number(L.show(last[1]) if last else blank, font, big, f1), time_x, y3, rows[3], WHITE if last else GREY)
    _paste(img, _slab(w, h, skew, 0, bar), (0, 0), RED)
    img.putalpha(_slab(w, h, skew))
    return img


def panel(style, timer, t, u):
    done, clock, age = timer.state(t)
    lap = timer.laps[done - 1] if done else None
    last = (lap["time"], lap["best"], lap["gap"], lap["rank"]) if lap else None
    glow = round(min(1, age / .12) * (1 - age / GLOW), 2) if last and age < GLOW else 0
    img = _still(style.font, style.f1_look, u, timer.gap, done, len(timer.laps), last, glow).copy()
    rows, _, _, _, _, x, *_ = _layout(style.font, style.f1_look, u, timer.gap)
    h = round(u * .40)
    mask = _text("FINISH", style.font, h, style.f1_look) if clock is None else _number(
        L.show(clock, 1), style.font, h, style.f1_look)
    _paste(img, mask, (x, rows[0] + (rows[1] - mask.height) // 2), WHITE)
    return img


def banner(style, lap, age, u):
    time = _number(L.show(lap["time"]), style.font, round(u * .22), style.f1_look)
    return notice(style, TITLES[lap["rank"]], COLOR[lap["rank"]], time, age, u)


def notice(style, title, color, time, age, u):
    """A banner at `age` seconds: slides in from above, fades out. `time` is the drawn text."""
    f1, font = style.f1_look, style.font
    h, skew, room = round(u * .46), round(u * .10), round(u * .30)
    title = _text(title, font, round(u * .18), f1)
    pad = round(u * .18)
    split = skew + pad + title.width + pad
    w = split + pad + time.width + pad + skew
    img = Image.new("RGBA", (w, h), DARK + (255,))
    _paste(img, _slab(w, h, skew, 0, split - skew), (0, 0), color)
    _paste(img, title, (skew + pad, (h - title.height) // 2), WHITE)
    _paste(img, time, (split + pad // 2, (h - time.height) // 2), WHITE)
    come = 1 - (1 - min(1, age / .35)) ** 3
    shown = come * min(1.0, max(0.0, (BANNER - age) / .4))
    img.putalpha(_slab(w, h, skew).point(lambda v: round(v * shown)))
    out = Image.new("RGBA", (w, h + room), (0, 0, 0, 0))
    out.paste(img, (0, round(room * come)))
    return out


def spots(style, size, panel_size, banner_size=None):
    """Top-left pixels of the panel and the banner inside a frame of `size`."""
    margin = round(size[1] * .05)
    x = margin if "left" in style.corner else size[0] - margin - panel_size[0]
    at = (max(0, x), max(0, size[1] - margin - panel_size[1]))
    top = None
    if banner_size:
        top = (max(0, (size[0] - banner_size[0]) // 2), max(0, round(size[1] * .02)))
    return at, top


def draw_on(img, style, timer, t):
    """Paste the overlay of moment t on a preview picture."""
    u = unit_for(style, img.size)
    p, on = panel(style, timer, t, u), timer.banner_at(t)
    b = banner(style, *on, u) if on else None
    at, top = spots(style, img.size, p.size, b.size if b else None)
    img.paste(p, at, p)
    if b:
        img.paste(b, top, b)


def export(path, style, timer, duration, rate, size, fmt=None, progress=None, cancelled=None):
    """Write a transparent MOV as long as the race video.

    Only the two small pictures go to ffmpeg, which places them in the full frame.
    The video is cut in short pieces that are encoded side by side and then joined.
    """
    path = Path(path)
    codec = FORMATS[fmt or next(iter(FORMATS))]
    u = unit_for(style, size)
    num, den = rate
    fps = num / den
    total = max(1, round(duration * fps))
    cuts = set(range(0, total, round(fps * 10))) | {total}
    for at, _ in timer.banners:
        cuts |= {min(total, max(0, math.ceil(at * fps))), min(total, max(0, math.ceil((at + BANNER) * fps)))}
    cuts = sorted(cuts)
    pieces = list(zip(cuts, cuts[1:]))
    tmp = Path(tempfile.mkdtemp(prefix="kartlap_"))
    finished = []
    stop = []

    def encode(job):
        i, (a, b) = job
        if stop or (cancelled and cancelled()):
            return None
        on = timer.banner_at(a / fps)
        ps = panel(style, timer, a / fps, u).size
        bs = banner(style, on[0], 1.0, u).size if on else (0, 0)
        (px, py), top = spots(style, size, ps, bs if on else None)
        w, h = max(ps[0], bs[0]), ps[1] + bs[1]
        clear = "color=black@0"
        if on:
            half = size[1] // 2 & ~1
            graph = (f"split[a][b];[a]crop={bs[0]}:{bs[1]}:0:0,pad={size[0]}:{half}:{top[0]}:{top[1]}:{clear}[t];"
                     f"[b]crop={ps[0]}:{ps[1]}:0:{bs[1]},pad={size[0]}:{size[1] - half}:{px}:{py - half}:{clear}[u];"
                     "[t][u]vstack")
        else:
            graph = f"pad={size[0]}:{size[1]}:{px}:{py}:{clear}"
        if "prores_ks" in codec:
            graph += ",scale=out_color_matrix=bt709:out_range=tv"
        name, log = tmp / f"c{i:05d}.mov", tmp / f"c{i:05d}.txt"
        cmd = [FFMPEG, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}",
               "-r", f"{num}/{den}", "-i", "-", "-filter_complex", graph, *codec, "-g", "100000",
               "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
               "-video_track_timescale", str(num), str(name)]
        with open(log, "w") as err:
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=err, creationflags=NO_WINDOW)
            try:
                for j in range(a, b):
                    if stop or (cancelled and cancelled()):
                        p.kill()
                        break
                    img = panel(style, timer, j / fps, u)
                    if on:
                        both = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                        both.paste(banner(style, *timer.banner_at(j / fps), u), (0, 0))
                        both.paste(img, (0, bs[1]))
                        img = both
                    p.stdin.write(img.tobytes())
                p.stdin.close()
            except OSError:
                pass
            code = p.wait()
        if stop or (cancelled and cancelled()):
            return None
        if code:
            stop.append(1)
            raise RuntimeError("ffmpeg failed: " + log.read_text()[-500:])
        finished.append(b - a)
        if progress:
            progress(0.97 * sum(finished) / total)
        return name

    try:
        with ThreadPoolExecutor(WORKERS) as pool:
            names = list(pool.map(encode, enumerate(pieces)))
        if None in names:
            return None
        listing = tmp / "list.txt"
        listing.write_text("".join(f"file '{n.name}'\n" for n in names))
        part = path.with_name(path.stem + ".partial.mov")
        r = subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
                            "-c", "copy", "-video_track_timescale", str(num), "-movflags", "+faststart", str(part)],
                           capture_output=True, text=True, creationflags=NO_WINDOW)
        if r.returncode:
            part.unlink(missing_ok=True)
            raise RuntimeError("ffmpeg failed: " + r.stderr[-500:])
        os.replace(part, path)
        if progress:
            progress(1.0)
        return path
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
