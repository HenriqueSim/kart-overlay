"""Lap times: reading the timing PDF, judging each lap, and the saved lap projects."""
import json
import re
from pathlib import Path

from . import project

FOLDER = project.FOLDER / "laps"
_TIME = r"(?:\d+:)?\d{1,2}\.\d{3}"
_DRIVER = re.compile(r"^\s*(\d+) - (\S.*?)\s*$")


def parse(text):
    """'1:06.087' or '58.2' in seconds. ValueError when it is not a lap time."""
    m = re.fullmatch(r"(?:(\d+):)?(\d{1,2})(?:[.,](\d{1,3}))?", text.strip())
    if not m or (m[1] and int(m[2]) > 59):
        raise ValueError(f"'{text}' is not a lap time such as 1:06.087")
    seconds = int(m[1] or 0) * 60 + int(m[2]) + int((m[3] or "0").ljust(3, "0")) / 1000
    if seconds <= 0:
        raise ValueError("A lap time must be more than zero")
    return round(seconds, 3)


def show(seconds, decimals=3):
    """1:06.087. Fewer decimals are cut, not rounded, like a running clock."""
    ms = max(0, round(seconds * 1000))
    whole, rest = divmod(ms, 1000)
    return f"{whole // 60}:{whole % 60:02d}.{f'{rest:03d}'[:decimals]}"


def delta(seconds):
    return f"{'-' if seconds < 0 else '+'}{abs(seconds):.3f}" if abs(seconds) < 60 else "+" + show(abs(seconds))


def _text_of(path):
    import pypdfium2
    try:
        pdf = pypdfium2.PdfDocument(str(path))
        text = "\n".join(page.get_textpage().get_text_bounded() for page in pdf)
        pdf.close()
    except pypdfium2.PdfiumError as e:
        raise ValueError("This file cannot be read as a PDF.") from e
    return [re.sub("[\ufffd\ufffe\uffff]", "?", x).strip() for x in text.splitlines()]


def read_pdf(path):
    """[{'kart', 'name', 'laps'}] for every driver in an Apex Timing or MYLAPS Orbits lap time sheet, or a live recording."""
    from . import live
    if Path(path).suffix.lower() == live.SUFFIX:
        found = live.read(path).drivers()
        if not found:
            raise ValueError("Nobody completed a lap in this recording.")
        return found
    drivers = {}
    driver = None
    for line in _text_of(path):
        head = _DRIVER.match(line)
        if head:
            driver = drivers.setdefault((head[1], head[2]), {"kart": head[1], "name": head[2], "laps": []})
        elif driver is not None:
            driver["laps"] += [parse(t) for t in re.findall(rf"(?<![\d:.]){_TIME}(?![\d.:])", line)]
    found = [d for d in drivers.values() if d["laps"]] or _read_columns(path)
    if not found:
        raise ValueError("No lap times were found in this PDF. It may be a scan, or laid out differently "
                         "from the Apex Timing and MYLAPS sheets. You can type your times in the Edit times tab.")
    return found


def _words(path):
    """Per page, the words with where they are: (x, y, text). A space only splits when it has a width."""
    import pypdfium2
    pdf = pypdfium2.PdfDocument(str(path)); pages = []
    for page in pdf:
        tp, H = page.get_textpage(), page.get_size()[1]; chars = []
        for i in range(tp.count_chars()):
            c = tp.get_text_range(i, 1)
            if c in "\r\n":
                continue
            l, b, r, t = tp.get_charbox(i, loose=True)
            if c.isspace() and r - l < .5:
                continue                                   # a zero-width space: a kerning gap, not a space
            chars.append([l, H - b, r, c])                 # by the baseline: letters of one line share it
        chars.sort(key=lambda c: (round(c[1]), c[0]))
        out, cur = [], None
        for l, y, r, c in chars:
            if c.isspace():
                cur = None
            elif cur and abs(cur[1] - y) < 2 and l - cur[3] < 2.5:
                cur[2] += c; cur[3] = r
            else:
                cur = [l, y, c, r]; out.append(cur)
        pages.append([(x, y, s) for x, y, s, _ in out])
    pdf.close(); return pages

def _read_columns(path):
    """Sheets that list each kart as '(kart) name', then 'lap time [gap]' rows below, in columns (MYLAPS Orbits)."""
    blocks = []                                           # (page, column x, y, kind, value)
    for n, ws in enumerate(_words(path)):
        lines = {}
        for x, y, s in ws:
            lines.setdefault(round(y), []).append((x, s))
        for y, line in lines.items():
            line.sort()
            i = 0
            while i < len(line):
                x, s = line[i]
                head = re.fullmatch(r"\((\d+)\)", s)
                if head:
                    j = i + 1
                    while j < len(line) and line[j][0] - line[j - 1][0] < 40 and not re.fullmatch(r"\d+|[+-]?" + _TIME, line[j][1]):
                        j += 1
                    blocks.append((n, x, y, "head", (head[1], " ".join(w for _, w in line[i + 1:j]))))
                    i = j; continue
                if re.fullmatch(r"\d{1,3}", s) and i + 1 < len(line) and re.fullmatch(_TIME, line[i + 1][1]) \
                        and line[i + 1][0] - x < 80:
                    blocks.append((n, x, y, "lap", (int(s), parse(line[i + 1][1]))))
                    i += 2; continue
                i += 1
    # columns: lap numbers and headings that start within 30 points of each other
    xs = sorted(b[1] for b in blocks); starts = []
    for x in xs:
        if not starts or x - starts[-1][-1] > 30: starts.append([x])
        else: starts[-1].append(x)
    col = lambda x: max(k for k, s in enumerate(starts) if s[0] - 1 <= x)
    drivers, cur = [], None
    for n, x, y, kind, v in sorted(blocks, key=lambda b: (b[0], col(b[1]), b[2])):
        if kind == "head":
            cur = {"kart": v[0], "name": v[1], "laps": []}; drivers.append(cur)
        elif cur is not None and v[0] == len(cur["laps"]) + 1:
            cur["laps"].append(v[1])
    return [d for d in drivers if d["laps"]]


_ROW = re.compile(rf"^(\d+) (\S+) (.+?) (\d+)(?: ({_TIME})| (\d+) Laps?)?"
                  rf" {_TIME} {_TIME} {_TIME} ({_TIME}) \d+\.\d+$")
_PENALTY = re.compile(rf"^\d+:\d\d (.+?) ({_TIME})(?: |$)")


def read_results(path):
    """The Apex Timing results sheet, or None when the PDF is something else.

    rows: rank, kart, name, laps, best, penalty (s) and gap: official seconds behind the
    winner, penalties included; None for drivers who were lapped or retired.
    other: penalties that are not a number of seconds, as they are written.
    """
    if Path(path).suffix.lower() != ".pdf":
        return None
    rows, other, gap, penalties = [], [], 0.0, False
    for line in _text_of(path):
        m = _ROW.match(line)
        if m:
            if rows and not m[5]:
                gap = None                          # "1 Lap": nobody after this has a known gap
            elif rows and gap is not None:
                gap = round(gap + parse(m[5]), 3)
            rows.append({"rank": int(m[1]), "kart": m[2], "name": m[3], "laps": int(m[4]), "gap": gap,
                         "best": parse(m[7]), "penalty": 0.0})
        elif line == "Penalties":
            penalties = True
        elif penalties and re.match(r"\d+:\d\d ", line):
            p = _PENALTY.match(line)
            who = [r for r in rows if p and r["name"] == p[1]]
            if who:
                who[0]["penalty"] = round(who[0]["penalty"] + parse(p[2]), 3)
            else:
                other.append(line)
    return {"pdf": str(path), "rows": rows, "other": other} if rows else None


def same_race(drivers, results):
    """Whether the lap times and the results are from one race: every best lap must agree."""
    best = {(r["kart"], r["name"]): r["best"] for r in results["rows"]}
    both = [(min(d["laps"]), best[d["kart"], d["name"]]) for d in drivers if (d["kart"], d["name"]) in best]
    return len(both) > len(drivers) / 2 and sum(abs(a - b) < .002 for a, b in both) > .9 * len(both)


def starts(laps):
    """Seconds from the first passage of the line to each passage: one more than the laps."""
    out = [0.0]
    for t in laps:
        out.append(round(out[-1] + t, 3))
    return out


def judge(laps, others=()):
    """What to show after each lap: time, best so far, gap to the best, and its rank.

    rank: 'first' | 'fastest' (of everybody so far) | 'best' (my own) | 'slower'
    """
    out, best = [], None
    for i, t in enumerate(laps):
        field = min((x for o in others for x in o[:i + 1]), default=None)
        if best is None:
            rank, gap = "first", None
        elif t < best:
            rank, gap = "best", t - best
        else:
            rank, gap = "slower", t - best
        # only against real rivals: without the grid in the PDF nobody can say
        if field is not None and t < field and rank != "slower":
            rank = "fastest"
        best = t if best is None else min(best, t)
        out.append({"time": t, "best": best, "gap": gap, "rank": rank})
    return out


def known_driver(drivers):
    """Number of the driver chosen last time, when they are in this sheet too."""
    try:
        name = json.loads((FOLDER / "driver.txt").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        name = None
    found = [i for i, d in enumerate(drivers) if d["name"] == name]
    if not found and name:
        # live timing shortens names: HENRIQUE SIMOES is HENRIQUE S. there
        words = name.split()
        found = [i for i, d in enumerate(drivers) if (d["name"].split() or [""])[0] == words[0]
                 and len(d["name"].split()) > 1 and d["name"].split()[-1][0] == words[-1][0]]
    return 0 if len(drivers) == 1 else found[0] if len(found) == 1 else None


def remember_driver(name):
    try:
        FOLDER.mkdir(parents=True, exist_ok=True)
        (FOLDER / "driver.txt").write_text(json.dumps(name), encoding="utf-8")
    except OSError:
        pass                                        # only a convenience


# ---------- projects ----------
def file_for(video):
    video = Path(video)
    return FOLDER / f"{video.stem}_{video.stat().st_size}.json"


def read(file):
    try:
        data = json.loads(Path(file).read_text(encoding="utf-8"))
        data["video"], data["laps"], data["passages"]
        return data
    except (ValueError, KeyError, TypeError) as e:
        raise ValueError("This is not a lap timer project.") from e


def load(file):
    try:
        return read(file)
    except (OSError, ValueError):
        return {}


def save(file, data):
    file = Path(file)
    file.parent.mkdir(parents=True, exist_ok=True)
    part = file.with_name(file.name + ".tmp")
    part.write_text(json.dumps(data, indent=1), encoding="utf-8")
    part.replace(file)


def current(video):
    """The project last used with this video."""
    auto = file_for(video)
    try:
        named = Path((auto.with_suffix(".last")).read_text(encoding="utf-8"))
        return named if named.is_file() else auto
    except OSError:
        return auto


def use(video, file):
    """Remember `file` as the project to bring back for this video."""
    last = file_for(video).with_suffix(".last")
    if Path(file).resolve() == file_for(video).resolve():
        last.unlink(missing_ok=True)
    else:
        last.parent.mkdir(parents=True, exist_ok=True)
        last.write_text(str(file), encoding="utf-8")
