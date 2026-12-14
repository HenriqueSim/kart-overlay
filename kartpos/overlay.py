"""Draws the position badge and exports it as a transparent video for DaVinci Resolve."""
import math
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageChops, ImageDraw, ImageFont

from .analyzer import Event
from .system import DEFAULT_FONT

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SIZES = {"4K (3840x2160)": (3840, 2160), "1080p (1920x1080)": (1920, 1080)}
FORMATS = {
    "Animation (lossless, small file)": ["-c:v", "qtrle", "-pix_fmt", "argb"],
    "ProRes 4444 (much larger file)": [
        "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le",
        "-alpha_bits", "8", "-qscale:v", "9", "-vendor", "apl0"],
}
CORNERS = ["Top left", "Top right", "Bottom left", "Bottom right"]
ROLL = 0.45    # s, number rolling to the new position
FLASH = 2.2    # s, green/red flash after a change

GREEN, RED, DARK, WHITE = (0, 200, 90), (225, 6, 0), (18, 18, 26), (255, 255, 255)


@dataclass
class Style:
    font: str = str(DEFAULT_FONT)
    f1_look: bool = True        # widen and slant the letters
    corner: str = "Top left"
    scale: float = 1.0
    total: int = 0              # 0 hides "/20"
    accent: tuple = RED


@lru_cache(maxsize=64)
def _font(path, px):
    font = ImageFont.truetype(path, px)
    try:                        # variable fonts: use the heaviest weight
        axes = font.get_variation_axes()
        values = []
        for a in axes:
            name = a["name"].decode() if isinstance(a["name"], bytes) else str(a["name"])
            values.append(a["maximum"] if name.lower() in ("weight", "width") else a["default"])
        font.set_variation_by_axes(values)
    except (OSError, NotImplementedError):
        pass
    return font


@lru_cache(maxsize=256)
def _text(text, path, height, f1_look):
    """White-on-nothing mask whose capital letters are `height` px tall."""
    probe = _font(path, 200).getbbox("H0")
    px = max(8, round(200 * height / max(1, probe[3] - probe[1])))
    font = _font(path, px)
    ref = font.getbbox("H0")
    x0, _, x1, _ = font.getbbox(text)
    mask = Image.new("L", (max(1, x1 - x0), height + 2), 0)
    ImageDraw.Draw(mask).text((-x0, -ref[1]), text, font=font, fill=255)
    if f1_look:
        stretch, slant = 1.22, 0.20
        w, h = mask.size
        out_w = math.ceil(w * stretch + h * slant)
        mask = mask.transform(
            (out_w, h), Image.Transform.AFFINE,
            (1 / stretch, slant / stretch, -h * slant / stretch, 0, 1, 0),
            Image.Resampling.BICUBIC)
    return mask


def _paste(img, mask, xy, color):
    img.paste(Image.new("RGBA", mask.size, color + (255,)), xy, mask)


def _arrow(size, up):
    s = 4
    m = Image.new("L", (size * s, size * s), 0)
    n = size * s
    pts = [(n / 2, n * .12), (n * .95, n * .88), (n * .05, n * .88)]
    if not up:
        pts = [(x, n - y) for x, y in pts]
    ImageDraw.Draw(m).polygon(pts, fill=255)
    return m.resize((size, size), Image.Resampling.LANCZOS)


def badge(style, position, previous=None, age=99.0, unit=200):
    """One badge image. `age` = seconds since the last change, `unit` = height in px."""
    h = unit
    digits = max(len(str(position)), len(str(previous or 0)), 2)
    num_h = round(h * 0.60)
    widest = max(_text(d * digits, style.font, num_h, style.f1_look).width for d in "0284")
    p_mask = _text("P", style.font, round(h * 0.27), style.f1_look)
    tot = _text(f"/{style.total}", style.font, round(h * 0.22), style.f1_look) if style.total else None
    bar, pad, skew = round(h * .09), round(h * .13), round(h * .16)
    num_x = skew + bar + pad + p_mask.width + round(h * .07)
    side_w = max(tot.width if tot else 0, round(h * .26))
    w = num_x + widest + round(h * .09) + side_w + pad + skew // 2

    changed = previous is not None and previous != position and age < FLASH
    gained = changed and position < previous
    fade = 0.0
    if changed:
        fade = min(1.0, age / 0.12) * min(1.0, (FLASH - age) / 0.5)
    tint = GREEN if gained else RED

    def mix(a, b, k):
        return tuple(round(x + (y - x) * k) for x, y in zip(a, b))

    s = 4                                       # antialiased slanted panel
    panel = Image.new("L", (w * s, h * s), 0)
    ImageDraw.Draw(panel).polygon(
        [(skew * s, 0), (w * s, 0), ((w - skew) * s, h * s), (0, h * s)], fill=255)
    panel = panel.resize((w, h), Image.Resampling.LANCZOS)
    accent = Image.new("L", (w * s, h * s), 0)
    ImageDraw.Draw(accent).polygon(
        [(skew * s, 0), ((skew + bar) * s, 0), (bar * s, h * s), (0, h * s)], fill=255)
    accent = accent.resize((w, h), Image.Resampling.LANCZOS)

    back = mix(DARK, tint, 0.80 * fade)
    body = Image.new("RGBA", (w, h), back + (255,))
    _paste(body, accent, (0, 0), mix(style.accent, WHITE, fade))
    _paste(body, p_mask, (skew + bar + pad, round(h * .20)), WHITE)

    top = (h - num_h) // 2
    number = Image.new("L", (w, h), 0)

    def put(value, dy):
        m = _text(str(value), style.font, num_h, style.f1_look)
        layer = Image.new("L", (w, h), 0)
        layer.paste(m, (num_x + (widest - m.width) // 2, top + round(dy)))
        return layer

    if changed and age < ROLL:
        k = 1 - (1 - age / ROLL) ** 3
        d = 1 if gained else -1
        number = ImageChops.lighter(put(previous, -d * k * h), put(position, d * (1 - k) * h))
    else:
        number = put(position, 0)
    _paste(body, number, (0, 0), WHITE)

    sx = num_x + widest + round(h * .09)
    if changed and fade > 0:
        a = round(h * .24)
        _paste(body, _arrow(a, gained).point(lambda v: round(v * fade)), (sx, round(h * .17)), WHITE)
    if tot:
        _paste(body, tot, (sx - round(h * .05), top + num_h - tot.height + 2),
               mix((170, 170, 182), WHITE, fade))
    body.putalpha(panel)
    return body


def unit_for(style, size):
    return max(24, round(size[1] * 0.10 * style.scale))


def place(style, size, badge_size):
    """Top-left pixel of the badge inside a frame of `size`."""
    if tuple(badge_size) == tuple(size):        # a picture of the whole frame
        return 0, 0
    margin = round(size[1] * 0.05)
    x = margin if "left" in style.corner else size[0] - margin - badge_size[0]
    y = margin if "Top" in style.corner else size[1] - margin - badge_size[1]
    return max(0, x), max(0, y)


def positions(start_position, events, total=0):
    """[(time, position)] after applying every enabled event in order."""
    out = [(0.0, start_position)]
    for e in sorted((e for e in events if e.enabled), key=lambda e: e.time):
        p = max(1, out[-1][1] - e.delta)
        if total:
            p = min(total, p)
        if p != out[-1][1]:
            out.append((e.time, p))
    return out


def fit_finish(start_position, finish, events, race_start=0.0, total=0, opening=100.0):
    """Make the count end at the real `finish` by correcting the opening laps.

    The pack right after the start is where counting goes wrong.  Undecided
    side-by-side moments are decided first, then the weakest automatic changes are
    dropped.  Anything the user set is kept.  Returns new events, or None when the
    opening laps alone cannot explain the difference.
    """
    events = _unfitted(events)

    def final():
        return positions(start_position, [e for e in events if e.time >= race_start], total)[-1][1]

    while final() != finish:
        before = final()
        need = 1 if before > finish else -1
        pool = [e for e in events if e.source == "auto"
                and race_start <= e.time <= race_start + opening and e.delta in (0, -need)]
        if not pool:
            return None
        _correct(pool, need)
    return events


def _unfitted(events):
    """Copies of the events as they were before an automatic correction."""
    return [replace(e, delta=e.original, source="auto") if e.source == "fitted" else replace(e)
            for e in events if not (e.source == "fitted" and e.side == "line")]


def _correct(pool, need):
    """Move one place in direction `need` by changing the least certain event of the pool."""
    e = min(pool, key=lambda e: (e.delta != 0, e.confidence, e.time))
    e.original, e.source = e.delta, "fitted"
    e.delta = need if e.delta == 0 else 0


def better_start(start_position, events, passages, places, race_start=0.0, total=0):
    """Another starting position that makes clearly more passages fit, or None.

    When the count is wrong by the same number everywhere, every overtake was right and
    only the start was not.
    """
    live = [e for e in events if e.time >= race_start]

    def fits(start):
        line = positions(start, live, total)
        return sum(p.judge(state_at(line, t)[0]) == "good" for t, p in zip(passages, places))
    best = max(range(max(1, start_position - 9), start_position + 10),
               key=lambda s: (fits(s), -abs(s - start_position)))
    return best if fits(best) >= fits(start_position) + len(places) / 2 else None


def fit_laps(start_position, events, passages, places, race_start=0.0, total=0, replace_mine=False):
    """Make the count agree with the timing sheet at every passage of the line.

    Laps where the count is possible, or just one place off, stay as they are.  In the
    others the least certain moments of that lap are changed first; what they cannot
    explain is added just before the line, so the number is right from there on.
    Anything the user set is kept, unless `replace_mine` allows to change it as well.
    """
    events = _unfitted(events)
    for k, (t, place) in enumerate(zip(passages, places)):
        since = max(race_start, passages[k - 1] if k else race_start)

        def now():
            return state_at(positions(start_position, [e for e in events if e.time >= race_start], total), t)[0]
        if t < race_start or place.judge(now()) != "bad":
            continue
        for n in range(99):
            away = now() - place.best
            if not away:
                break
            need = 1 if away > 0 else -1
            pool = [e for e in events if e.source == "auto" and since < e.time <= t and e.delta in (0, -need)]
            mine = [e for e in events if e.source == "manual" and since < e.time <= t and e.delta == -need]
            if replace_mine and mine:
                events.remove(mine[-1])
            elif pool:
                _correct(pool, need)
            else:
                events.append(Event(round(max(since, t - 0.1 - 0.6 * (abs(away) - 1)), 2), need, 1.0,
                                    "line", "fitted"))
    return sorted(events, key=lambda e: e.time)


def state_at(timeline, t):
    """(position, previous, age) at time t."""
    cur, prev, since = timeline[0][1], None, -99.0
    for when, p in timeline[1:]:
        if when > t:
            break
        prev, cur, since = cur, p, when
    return cur, prev, t - since


def export_rate(video_fps, full_rate=False):
    """(num, den) for the overlay: half of a 50/60 fps video unless full_rate."""
    fps = video_fps if full_rate or video_fps < 45 else video_fps / 2
    for num, den in ((24000, 1001), (24, 1), (25, 1), (30000, 1001), (30, 1),
                     (48, 1), (50, 1), (60000, 1001), (60, 1)):
        if abs(fps - num / den) < 0.012:
            return num, den
    return round(fps * 1000), 1000


def export(path, style, timeline, duration, rate, size, fmt=None,
           progress=None, cancelled=None, scene=None):
    """Write a MOV with transparency, the same length as the race video.

    `scene` (tower.Scene) adds the drivers around me and the penalties.

    A still badge is encoded once as a short block that starts on a keyframe, and
    the compressed block is repeated.  Only the short animations are really encoded,
    which makes a 16 minute 4K export take seconds instead of an hour.
    """
    path = Path(path)
    codec = FORMATS[fmt or next(iter(FORMATS))]
    unit = unit_for(style, size)
    if scene:
        timeline = scene.timeline
    num, den = rate
    fps = num / den
    total = max(1, round(duration * fps))

    def picture(i, age):
        if scene:
            return scene.picture(style, i, age, unit, size)
        return badge(style, timeline[i][1], timeline[i - 1][1] if i else None, age, unit)
    starts = [0] + [min(total, round(x[0] * fps)) for x in timeline[1:]] + [total]
    anim = math.ceil(FLASH * fps)
    block = max(1, round(fps * (10 if "qtrle" in codec else 1)))
    tmp = Path(tempfile.mkdtemp(prefix="kartpos_"))
    encoded = {}

    def encode(key, images):
        if key in encoded:
            return encoded[key]
        name = tmp / f"c{len(encoded):05d}.mov"
        images = iter(images)
        first = next(images)
        x, y = place(style, size, first.size)
        vf = f"pad={size[0]}:{size[1]}:{x}:{y}:color=black@0"
        if "prores_ks" in codec:
            vf += ",scale=out_color_matrix=bt709:out_range=tv"
        cmd = [FFMPEG, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba",
               "-s", f"{first.width}x{first.height}", "-r", f"{num}/{den}", "-i", "-",
               "-vf", vf, *codec, "-g", "100000",
               "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
               "-video_track_timescale", str(num), str(name)]
        log = tmp / "log.txt"
        with open(log, "w") as err:
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=err, creationflags=NO_WINDOW)
            try:
                p.stdin.write(first.tobytes())
                for im in images:
                    p.stdin.write(im.tobytes())
                p.stdin.close()
            except OSError:
                pass
            if p.wait():
                raise RuntimeError("ffmpeg failed: " + log.read_text()[-500:])
        encoded[key] = name
        return name

    try:
        playlist = []
        for i, (_, pos, *_) in enumerate(timeline):
            if cancelled and cancelled():
                return None
            if progress:
                progress(0.9 * i / len(timeline))
            n = starts[i + 1] - starts[i]
            if n <= 0:
                continue
            if i:
                prev = timeline[i - 1][1]
                k = min(n, math.ceil(scene.seconds(i) * fps) if scene else anim)
                playlist.append(encode(("a", i if scene else prev, pos, k), (
                    picture(i, j / fps) for j in range(k))))
                n -= k
            if n >= block:
                playlist += [encode(("s", i if scene else pos, block), [picture(i, 99.0)] * block)] * (n // block)
            if n % block:
                playlist.append(encode(("s", i if scene else pos, n % block), [picture(i, 99.0)] * (n % block)))
        listing = tmp / "list.txt"
        listing.write_text("".join(f"file '{p.name}'\n" for p in playlist))
        part = path.with_name(path.stem + ".partial.mov")
        r = subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0",
                            "-i", str(listing), "-c", "copy", "-video_track_timescale", str(num),
                            "-movflags", "+faststart", str(part)],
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
