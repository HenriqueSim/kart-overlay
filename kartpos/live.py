"""Recording the circuit's live timing (Apex Timing) and reading it back as lap times and positions.

The live timing page gets everything over one websocket.  Each message holds lines like
    init|r|              a session begins: r race, p practice (ranked by best lap)
    title2||Race 27      the session's name
    grid||<tbody>...     the whole table: one row per kart, columns named in its first row
    r71c11|ti|1:16.886   one cell of row r71 changed: class, then the new value
    r71|#|4              row r71 is now 4th
    r71|*|80804|26044    row r71 just crossed the line (the numbers only animate the page)
A recording keeps every message with the moment it arrived, one session per file.
"""
import asyncio
import html
import json
import re
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .chart import Chart, Place
from .laps import parse
from .system import DATA

FOLDER = DATA / "recordings"
SUFFIX = ".kartlive"
DEFAULT_PAGE = "https://live.apex-timing.com/kip-palmela/"
_CELL = re.compile(r'data-id="(r\d+)(c\d+)"\s+class="([^"]*)"[^>]*>(.*?)</')
_HEAD = re.compile(r'<td data-id="(c\d+)" data-type="([^"]*)"[^>]*>([^<]*)')
_ROW = re.compile(r'<tr data-id="(r\d+)"[^>]*?data-pos="(\d+)"')


# ---------- where the data comes from ----------
def page_address(text):
    """'kip-palmela' or the address of a live timing page -> the page's address, ending in /."""
    text = text.strip()
    if not text:
        raise ValueError("Type the address of the circuit's live timing page.")
    if "://" not in text:
        first = text.split("/")[0]
        text = "https://" + text if "." in first else f"https://live.apex-timing.com/{text.strip('/')}/"
    if text.rsplit("/", 1)[-1].endswith((".html", ".htm", ".php")):
        text = text.rsplit("/", 1)[0]
    return text if text.endswith("/") else text + "/"


def feed_address(page):
    """The websocket a live timing page listens to, read from the page's own settings."""
    try:
        request = urllib.request.Request(page + "javascript/config.js", headers={"User-Agent": "Mozilla/5.0"})
        config = urllib.request.urlopen(request, timeout=15).read().decode("utf-8", "replace")
    except OSError as e:
        raise ValueError(f"The live timing page could not be reached:\n{page}\n\n{e}") from e
    port = re.search(r"configPort\s*=\s*(\d+)", config)
    host = re.search(r"configHost\s*=\s*'([^']+)'", config)
    if not port:
        raise ValueError(f"This does not look like an Apex Timing live timing page:\n{page}")
    return f"wss://{host[1] if host else 'live-data.apex-timing.com'}:{int(port[1]) + 3}/"


def name_of(page):
    """'kip-palmela' for its page: a folder name for the recordings."""
    parts = [p for p in re.split(r"[/:]+", page) if p and p not in ("https", "http")]
    return re.sub(r"[^\w.-]+", "_", parts[-1] if len(parts) > 1 else parts[0])


# ---------- recording ----------
class Recorder:
    """Records every session until stopped, reconnecting when the connection drops.

    `report(text, saved)` is called from the recorder's own thread with a status line and the
    recordings made so far.  `feed` replaces the address read from the page (for tests).
    """

    def __init__(self, page, report, folder=None, feed=None, awake=False):
        self.page, self.report, self.feed, self.awake = page, report, feed, awake
        self.folder = Path(folder or FOLDER / name_of(page))
        self.stopping = threading.Event()
        self.saved, self.file, self.session, self.crossings = [], None, None, 0
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.thread.join(20)

    def _say(self, text):
        self.report(text, list(self.saved))

    def _run(self):
        awake = _KeepAwake() if self.awake else None
        try:
            asyncio.run(self._loop())
        finally:
            self._close()
            if awake:
                awake.release()
            self._say("Stopped.")

    async def _loop(self):
        import websockets
        wait = 5
        while not self.stopping.is_set():
            try:
                feed = self.feed or await asyncio.to_thread(feed_address, self.page)
                async with websockets.connect(feed, origin="https://live.apex-timing.com", open_timeout=20,
                                              ping_interval=20, max_size=2 ** 24) as ws:
                    wait = 5
                    self._note("connected")
                    self._say("Connected. Waiting for a session." if not self.session else
                              f"Connected again. Recording {self.session}.")
                    while not self.stopping.is_set():
                        try:
                            message = await asyncio.wait_for(ws.recv(), 1)
                        except asyncio.TimeoutError:
                            continue
                        self._take(time.time(), message)
            except Exception as e:                      # the internet, the circuit's server, anything
                if self.stopping.is_set():
                    break
                self._note(f"connection lost: {e}")
                self._say(f"No connection to the live timing ({type(e).__name__}). Trying again in {wait} s.")
                for _ in range(wait * 10):
                    if self.stopping.is_set():
                        break
                    await asyncio.sleep(0.1)
                wait = min(60, wait * 2)

    def _take(self, at, message):
        lines = message.split("\n")
        start = next((x.split("|") for x in lines if x.startswith("init|")), None)
        title = next((x.split("|", 2)[2] for x in lines if x.startswith("title2|")), None)
        title = title or next((x.split("|", 2)[2] for x in lines if x.startswith("title1|")), None)
        if start and (start[1] == "n" or (title or "") != (self.session or "")):
            self._close()               # a new session, or none: a reconnect repeats the running one
            if start[1] != "n":
                self.session = title or "Session"
                self._open(at)
        if self.file:
            self.file.write(json.dumps({"t": round(at, 3), "m": message}) + "\n")
            self.file.flush()
            passed = sum(1 for x in lines if "|*|" in x)
            if passed:
                self.crossings += passed
                self._say(f"Recording {self.session}: {self.crossings} passages of the line so far.")

    def _open(self, at):
        self.folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.fromtimestamp(at).strftime("%Y-%m-%d %H-%M")
        name = re.sub(r'[\\/:*?"<>|]+', "_", self.session).strip() or "Session"
        # the recorder was restarted during this session: carry on in its file
        recent = [p for p in self.folder.glob(f"* {name}{SUFFIX}") if at - p.stat().st_mtime < 1800]
        if recent:
            self.file, self.crossings = open(recent[0], "a", encoding="utf-8"), 1
            self.file.write(json.dumps({"t": round(at, 3), "note": "connected"}) + "\n")
            self._say(f"Recording {self.session}, in the file started earlier.")
            return
        path, n = self.folder / f"{stamp} {name}{SUFFIX}", 2
        while path.exists():
            path, n = self.folder / f"{stamp} {name} ({n}){SUFFIX}", n + 1
        self.file, self.crossings = open(path, "w", encoding="utf-8"), 0
        self.file.write(json.dumps({"kartlive": 1, "page": self.page, "t": round(at, 3)}) + "\n")
        self._say(f"Recording {self.session}.")

    def _note(self, text):
        if self.file:
            self.file.write(json.dumps({"t": round(time.time(), 3), "note": text}) + "\n")
            self.file.flush()

    def _close(self):
        if not self.file:
            return
        self.file.close()
        path = Path(self.file.name)
        if self.crossings:
            self.saved.append(path)
        else:
            path.unlink(missing_ok=True)        # nobody drove: nothing to keep
        self.file, self.session = None, None


class _KeepAwake:
    """Stops the computer from going to sleep while recording; the screen may still turn off."""

    def __init__(self):
        import sys
        self.mac = None
        if sys.platform == "win32":
            import ctypes
            self.kernel = ctypes.windll.kernel32
            self.kernel.SetThreadExecutionState(0x80000000 | 0x00000001)      # CONTINUOUS | SYSTEM_REQUIRED
        elif sys.platform == "darwin":
            import os
            import subprocess
            self.mac = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])

    def release(self):
        if self.mac:
            self.mac.terminate()
        elif hasattr(self, "kernel"):
            self.kernel.SetThreadExecutionState(0x80000000)


# ---------- reading ----------
@dataclass
class Kart:
    row: str
    kart: str = ""
    name: str = ""
    position: int = 0
    cells: dict = field(default_factory=dict)
    crossings: list = field(default_factory=list)   # [(arrived, last lap, total time, position)]


@dataclass
class Session:
    path: Path
    title: str = ""
    kind: str = ""                  # r race, p practice
    track: str = ""
    started: float = 0.0
    ended: float = 0.0
    karts: dict = field(default_factory=dict)
    columns: dict = field(default_factory=dict)     # cell id -> what it holds: last, best, total, kart, name
    lost: list = field(default_factory=list)        # (from, to) without a connection

    @property
    def race(self):
        return self.kind == "r"

    def drivers(self):
        """Everybody who crossed the line, finishing order first; as from a lap times PDF."""
        out = []
        for k in self._ranked():
            laps = _laps(k)
            if laps:
                out.append({"kart": k.kart, "name": k.name, "laps": laps})
        return out

    def _ranked(self):
        karts = [k for k in self.karts.values() if k.crossings and k.name]
        return sorted(karts, key=lambda k: (k.position or 999, k.name))

    def missed_start(self, kart):
        """Whether the recording began after this kart's first passage of the line."""
        first = kart.crossings[0]
        return self.race and first[2] is not None and first[2] > 1.5 * min(
            (c[1] for c in kart.crossings if c[1]), default=1e9)

    def chart(self, me):
        """Positions at each of my passages, from the race clock: exact, lapped karts included.

        `me` is my number in drivers().  None when this session cannot tell positions.
        """
        karts = [k for k in self._ranked() if _laps(k)]
        mine = karts[me]
        if not self.race or self.missed_start(mine) or any(self.missed_start(k) for k in karts):
            return None
        clock = [[c[2] if c[2] is not None else c[0] - self.started for c in k.crossings] for k in karts]
        places, order = [], []
        for t in clock[me]:
            done = [sum(x <= t for x in times) for times in clock]
            rank = sorted(range(len(karts)), key=lambda i: (-done[i], clock[i][done[i] - 1] if done[i] else 1e9, i))
            spot = rank.index(me) + 1
            places.append(Place(spot, spot, spot, 0))
            order.append(rank)
        final = sorted(range(len(karts)), key=lambda i: (karts[i].position or 999, i))
        chart = Chart(places, order, {"rank": final.index(me) + 1, "order": final, "penalties": []})
        first, last = min(k.crossings[0][0] for k in karts), max(k.crossings[-1][0] for k in karts)
        chart.gaps = [(a, b) for a, b in self.lost if a < last and b > first]
        return chart

    def summary(self):
        mine = max((len(k.crossings) for k in self.karts.values()), default=0)
        return {"karts": sum(1 for k in self.karts.values() if k.crossings), "laps": max(0, mine - 1)}


def _laps(kart):
    """Lap times between this kart's passages, as the lap times PDF gives them."""
    out = [c[1] for c in kart.crossings[1:]]
    if out and all(x is not None for x in out):
        return out
    known = [x for x in out if x is not None]
    if not known:
        return []
    # a lap that arrived without its time: from the race clock, else the time it arrived
    for i, x in enumerate(out):
        if x is None:
            a, b = kart.crossings[i], kart.crossings[i + 1]
            out[i] = round(b[2] - a[2], 3) if a[2] is not None and b[2] is not None else round(b[0] - a[0], 3)
    return out


def _value(text):
    return html.unescape(re.sub(r"<[^>]*>", "", text)).strip()


def _time(text):
    try:
        return parse(text) if text else None
    except ValueError:
        return None


def read(path):
    """A recording as a Session. ValueError when it is not one."""
    path = Path(path)
    session = Session(path)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        head = json.loads(lines[0])
        assert head.get("kartlive")
    except (OSError, ValueError, IndexError, AssertionError, AttributeError) as e:
        raise ValueError("This is not a live timing recording.") from e
    session.started = session.ended = head.get("t", 0.0)
    offline = None
    for line in lines[1:]:
        try:
            entry = json.loads(line)
        except ValueError:
            continue                        # the last line of a recording that was cut off
        at, before = entry.get("t", session.ended), session.ended
        session.ended = max(session.ended, at)
        note = entry.get("note", "")
        if note.startswith("connection lost"):
            offline = offline or at
        elif note == "connected":           # only written after a break: nothing arrived in between
            session.lost.append((offline or before, at))
            offline = None
        if "m" in entry:
            _apply(session, at, entry["m"])
    return session


def _apply(session, at, message):
    passed = []
    for line in message.split("\n"):
        part = line.split("|", 2)
        key, kind, value = (part + ["", ""])[:3]
        if key == "init":
            session.kind = kind
        elif key in ("title1", "title2") and value:
            session.title = value if key == "title2" or not session.title else session.title
        elif key == "track":
            session.track = value
        elif key == "grid":
            _grid(session, value)
        elif re.fullmatch(r"r\d+c\d+", key):
            row, col = re.fullmatch(r"(r\d+)(c\d+)", key).groups()
            _cell(session, row, col, _value(value))
        elif re.fullmatch(r"r\d+", key):
            kart = session.karts.setdefault(key, Kart(key))
            if kind == "#":
                kart.position = int(value or 0)
            elif kind == "*":
                passed.append(kart)
    for kart in passed:
        cells = kart.cells
        last = _time(cells.get(session.columns.get("last"), ""))
        total = _time(cells.get(session.columns.get("total"), ""))
        kart.crossings.append((at, last, total, kart.position))


def _grid(session, table):
    head = re.search(r'<tr data-id="r0".*?</tr>', table, re.S)
    if head:
        names = {"llp": "last", "blp": "best", "no": "kart", "dr": "name", "tlp": "laps"}
        session.columns = {}
        for col, kind, text in _HEAD.findall(head.group(0)):
            what = names.get(kind) or ("total" if not kind and re.search(r"time|total|tempo", text, re.I) else None)
            if what and what not in session.columns:
                session.columns[what] = col
    for row, pos in _ROW.findall(table):
        if row != "r0":
            session.karts.setdefault(row, Kart(row)).position = int(pos)
    for row, col, _, value in _CELL.findall(table):
        _cell(session, row, col, _value(value))


def _cell(session, row, col, value):
    kart = session.karts.setdefault(row, Kart(row))
    kart.cells[col] = value
    if col == session.columns.get("kart"):
        kart.kart = value
    elif col == session.columns.get("name") and value:
        kart.name = value


def recordings(folder=None):
    """[(path, start, title, summary)] of every recording, newest first."""
    out = []
    for path in Path(folder or FOLDER).rglob(f"*{SUFFIX}"):
        try:
            s = read(path)
        except ValueError:
            continue
        out.append((path, s.started, s.title or path.stem, s.summary(), s.ended))
    return sorted(out, key=lambda x: -x[1])
