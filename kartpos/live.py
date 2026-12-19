"""Recording the circuit's live timing and reading it back as lap times and positions.

Two systems are understood: Apex Timing and MYLAPS Speedhive.

Apex Timing: the live timing page gets everything over one websocket.  Each message holds lines like
    init|r|              a session begins: r race, p practice (ranked by best lap)
    title2||Race 27      the session's name
    grid||<tbody>...     the whole table: one row per kart, columns named in its first row
    r71c11|ti|1:16.886   one cell of row r71 changed: class, then the new value
    r71|#|4              row r71 is now 4th
    r71|*|80804|26044    row r71 just crossed the line (the numbers only animate the page)

Speedhive: the page asks lt-api.speedhive.com for the running session's table: for each kart its laps,
last lap, total time and position.  The recorder asks every 2 seconds and keeps only what changed.
A kart crossed the line when its total time changed.  Its first passage shows a total time with 0 laps,
as Apex Timing's first passage has no lap time: the laps are counted from there.

A recording keeps every message with the moment it arrived, one session per file.
"""
import asyncio
import html
import json
import re
import threading
import time
import unicodedata
import urllib.parse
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
SPEEDHIVE_API = "https://lt-api.speedhive.com/api/"
_EVENT = re.compile(r"\b([A-Z]{8}-\d{6,})")
_SH_FIELDS = ("id", "no", "nam", "ls", "lsTm", "tTm", "btTm", "pos")
# other timing systems, as their names show up in a website, to say which one it is
_OTHERS = {"sms-timing": "SMS-Timing", "clubspeed": "Club Speed", "racefacer": "RaceFacer",
           "alphatiming": "Alpha Timing", "tsl-timing": "TSL Timing", "race-monitor": "Race Monitor",
           "racemonitor": "Race Monitor", "timing71": "Timing71", "natsoft": "Natsoft", "kartchrono": "KartChrono",
           "mylaps.com": "MYLAPS"}


# ---------- where the data comes from ----------
def _secure():
    """Who to trust on https and wss: the computer's own list, and certifi's for apps that cannot reach it (Mac)."""
    import ssl
    context = ssl.create_default_context()
    try:
        import certifi
        context.load_verify_locations(certifi.where())
    except (ImportError, OSError):
        pass
    return context


_SECURE = None


def _context():
    global _SECURE
    _SECURE = _SECURE or _secure()
    return _SECURE


def _fetch(url, origin=None, timeout=15):
    headers = {"User-Agent": "Mozilla/5.0"}
    if origin:
        headers["Origin"] = origin
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout, context=_context()) as answer:
        return answer.read().decode("utf-8", "replace")


def _speedhive(path):
    text = _fetch(SPEEDHIVE_API + path, origin="https://speedhive.mylaps.com")
    return json.loads(text) if text.strip() else None


def system_of(page):
    return "speedhive" if "speedhive" in page else "apex"


def page_address(text):
    """'kip-palmela' or the address of a live timing page -> the page's address.

    Apex Timing pages end in /.  Speedhive: the event's page, https://speedhive.mylaps.com/livetiming/<event>.
    """
    text = text.strip()
    if not text:
        raise ValueError("Type the address of the circuit's live timing page.")
    if "speedhive" in text.lower():
        event = _EVENT.search(text)
        if not event:
            raise ValueError("This Speedhive address has no event in it. Open the circuit's event on "
                             "speedhive.mylaps.com/livetiming and copy the address from there.")
        return f"https://speedhive.mylaps.com/livetiming/{event[1]}"
    if "://" not in text:
        first = text.split("/")[0]
        text = "https://" + text if "." in first else f"https://live.apex-timing.com/{text.strip('/')}/"
    if text.rsplit("/", 1)[-1].endswith((".html", ".htm", ".php")):
        text = text.rsplit("/", 1)[0]
    return text if text.endswith("/") else text + "/"


def feed_address(page):
    """The websocket an Apex Timing page listens to, read from the page's own settings."""
    try:
        config = _fetch(page + "javascript/config.js")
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
    return _folder_name(parts[-1] if len(parts) > 1 else parts[0])


def _folder_name(text):
    return re.sub(r"[^\w.-]+", "_", text.strip()).strip("_") or "live"


def _day(event):
    """'18-12-2026 00:00:00.000' -> a value that sorts by date."""
    d = re.match(r"(\d+)-(\d+)-(\d+)", event.get("dt") or "")
    return (int(d[3]), int(d[2]), int(d[1])) if d else (0, 0, 0)


def speedhive_event(page):
    """The Speedhive event to follow for this address.

    Circuits often make a new event every month or race day, so this is the organiser's live event at
    the same track when there is one, else their newest event there, else the event in the address.
    """
    first = _speedhive(f"events/{_EVENT.search(page)[1]}?sessions=false")
    if not first or "id" not in first:
        raise ValueError(f"Speedhive does not know this event:\n{page}")
    track = (first.get("t") or {}).get("n")
    try:
        lists = _speedhive(f"events?userName={urllib.parse.quote(first.get('u', ''))}&paidOnly=false") or {}
    except (OSError, ValueError):
        lists = {}
    for kind in ("LiveEvents", "FinishedEvents"):
        same = [e for e in lists.get(kind) or [] if (e.get("t") or {}).get("n") == track]
        if same:
            newest = max(same, key=_day)
            return newest if _day(newest) >= _day(first) else first
    return first


def _plain(text):
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def _describe(page):
    """(system, page, label) for a page that answers. ValueError when it does not."""
    if system_of(page) == "speedhive":
        event = speedhive_event(page)
        place = ", ".join(x for x in ((event.get("l") or {}).get("ct"), (event.get("l") or {}).get("c")) if x)
        track = (event.get("t") or {}).get("n") or event.get("n", "")
        return ("MYLAPS Speedhive", page, f"MYLAPS Speedhive: {track}" + (f" ({place})" if place else ""))
    feed_address(page)
    return ("Apex Timing", page, f"Apex Timing: {name_of(page)}")


def find(text):
    """Live timing pages for what was typed: a circuit's name, its website, or a live timing address.

    [(system, page, label)], best first.  ValueError saying what was found when there is nothing usable.
    """
    text = text.strip()
    if not text:
        raise ValueError("Type a circuit's name, its website, or the address of its live timing page.")
    low = text.lower()
    if "speedhive" in low or "apex-timing.com" in low:
        return [_describe(page_address(text))]
    if "://" in text or re.match(r"[\w-]+(\.[\w-]+)+(/|$)", text):
        return _from_website(text if "://" in text else "https://" + text)
    return _by_name(text)


def _links(html_text):
    """Apex Timing and Speedhive pages that a web page shows or links to."""
    pages = [f"https://live.apex-timing.com/{s}/" for s in re.findall(r"live\.apex-timing\.com/([\w.-]+)", html_text)]
    pages += [f"https://speedhive.mylaps.com/livetiming/{e}"
              for e in re.findall(r"speedhive\.mylaps\.com/livetiming/([A-Z]{8}-\d{6,})", html_text)]
    return list(dict.fromkeys(pages))


def _from_website(url):
    try:
        page = _fetch(url)
    except OSError as e:
        raise ValueError(f"This website could not be opened:\n{url}\n\n{e}") from e
    pages = _links(page)
    if not pages:                   # the timing may be one click away: follow links that say so
        nearby = re.findall(r'<a[^>]+href="([^"#]+)"[^>]*>(.*?)</a>', page, re.S | re.I)
        wanted = [urllib.parse.urljoin(url, h) for h, label in nearby
                  if re.search(r"live|timing|tempo|crono|result|classifica", h + _value(label), re.I)]
        for link in list(dict.fromkeys(wanted))[:6]:
            try:
                more = _fetch(link)
            except OSError:
                continue
            pages += _links(more)
            page += more
    found = []
    for p in dict.fromkeys(pages):
        try:
            found.append(_describe(page_address(p)))
        except (OSError, ValueError):
            continue
    if not found:                   # Speedhive events run by an account of the website's own domain
        domain = (urllib.parse.urlparse(url).hostname or "").removeprefix("www.").lower()
        for e in _speedhive_events(lambda e: domain and (e.get("u") or "").lower().endswith("@" + domain)):
            found.append(_describe(f"https://speedhive.mylaps.com/livetiming/{e['id']}"))
    if found:
        return found
    others = sorted({name for key, name in _OTHERS.items() if key in page.lower()})
    if others:
        raise ValueError(f"This website uses {' and '.join(others)}, which the recorder cannot read yet. "
                         "Only Apex Timing and MYLAPS Speedhive pages can be recorded.")
    raise ValueError("No Apex Timing or Speedhive live timing was found on this website. Open the circuit's "
                     "live timing in your browser and copy the address of that page here.")


def _speedhive_events(wanted):
    """Speedhive's recent events that `wanted` accepts: the newest of each organiser and track, at most 4."""
    try:
        lists = _speedhive("events?userName=&paidOnly=false") or {}
    except (OSError, ValueError):
        return []
    places = {}
    for kind in ("LiveEvents", "FinishedEvents", "RecentEvents"):
        for e in lists.get(kind) or []:
            if isinstance(e, dict) and "id" in e and wanted(e):
                key = (e.get("u"), (e.get("t") or {}).get("n"))
                if key not in places or _day(e) > _day(places[key]):
                    places[key] = e
    return sorted(places.values(), key=_day, reverse=True)[:4]


def _by_name(text):
    words = _plain(text).split()
    found = []
    slug = "-".join(words)
    try:
        found.append(_describe(page_address(slug)))
    except (OSError, ValueError):
        pass
    def named(e):
        where = " ".join([(e.get("t") or {}).get("n", ""), e.get("n", ""), (e.get("l") or {}).get("ct", "")])
        return all(w in _plain(where) for w in words)
    for e in _speedhive_events(named):
        found.append(_describe(f"https://speedhive.mylaps.com/livetiming/{e['id']}"))
    if not found:
        raise ValueError(f"No live timing was found for '{text}'. Try the circuit's website, or the address of "
                         "its live timing page. Speedhive only lists circuits that were live in the last days.")
    return found


# ---------- recording ----------
class Recorder:
    """Records every session until stopped, reconnecting when the connection drops.

    `report(text, saved)` is called from the recorder's own thread with a status line and the
    recordings made so far.  `feed` replaces the address read from the page (for tests).
    """

    def __init__(self, page, report, folder=None, feed=None, awake=False, every=2.0):
        self.page, self.report, self.feed, self.awake, self.every = page, report, feed, awake, every
        self.folder, self.place = (Path(folder) if folder else None), name_of(page)
        self.stopping = threading.Event()
        self.saved, self.file, self.session, self.crossings = [], None, None, 0
        self.connected, self.seen, self.error = False, None, None    # for the page test
        self.sh_id, self.sh_karts, self.pending = None, {}, []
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
            asyncio.run(self._loop() if system_of(self.page) == "apex" else self._loop_speedhive())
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
                secure = {"ssl": _context()} if feed.startswith("wss:") else {}
                async with websockets.connect(feed, origin="https://live.apex-timing.com", open_timeout=20, **secure,
                                              ping_interval=20, max_size=2 ** 24) as ws:
                    wait, self.connected = 5, True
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
                wait = await self._lost(e, wait)

    async def _lost(self, error, wait):
        self.error = f"{type(error).__name__}: {error}"
        self._note(f"connection lost: {error}")
        self._say(f"No connection to the live timing ({type(error).__name__}). Trying again in {wait} s.")
        await self._pause(wait)
        return min(60, wait * 2)

    async def _pause(self, seconds):
        for _ in range(int(seconds * 10)):
            if self.stopping.is_set():
                break
            await asyncio.sleep(0.1)

    async def _loop_speedhive(self):
        wait, event, looked, online = 5, None, 0.0, False
        while not self.stopping.is_set():
            try:
                if event is None or (not self.file and time.time() - looked > 300):
                    event = await asyncio.to_thread(speedhive_event, self.page)    # a new event may have begun
                    looked = time.time()
                    self.place = _folder_name((event.get("t") or {}).get("n") or event.get("n") or "speedhive")
                data = await asyncio.to_thread(_speedhive, f"events/{event['id']}/active")
                if not online:
                    online, wait, self.connected = True, 5, True
                    self._note("connected")
                    self._say(f"Connected to Speedhive ({(event.get('t') or {}).get('n') or event.get('n')}). "
                              "Waiting for a session." if not self.file else f"Connected again. Recording {self.session}.")
                self._take_speedhive(time.time(), data, event)
                await self._pause(self.every)
            except Exception as e:
                if self.stopping.is_set():
                    break
                online = False
                wait = await self._lost(e, wait)

    def _take_speedhive(self, at, data, event):
        rows = (data or {}).get("l") or []
        if not rows or not data.get("id"):
            return
        karts = {str(k.get("id")): {f: k.get(f) for f in _SH_FIELDS} for k in rows}
        title = " ".join(x for x in (data.get("gNam"), data.get("rnNam")) if x) or "Session"
        self.seen = (title, len(karts))
        if data["id"] != self.sh_id:            # a new session; the last one stays on show until then
            self._close()
            self.sh_id, self.sh_karts, self.session = data["id"], karts, title
            info = {"id": data["id"], "title": title, "kind": "r" if data.get("rnTp") == 0 else "p",
                    "track": (event.get("t") or {}).get("n", ""), "event": event.get("n", "")}
            self.pending = [{"t": round(at, 3), "sh": {"session": info, "karts": list(karts.values())}}]
            return
        changed = [k for i, k in karts.items() if self.sh_karts.get(i) != k]
        if not changed:
            return
        passed = sum(1 for i, k in karts.items() if k.get("tTm") and k.get("tTm") != (self.sh_karts.get(i) or {}).get("tTm"))
        self.sh_karts = karts
        entry = {"t": round(at, 3), "sh": {"karts": changed}}
        if not self.file:
            if not passed:                      # no file before somebody crosses the line
                self.pending = self.pending[:1] + self.pending[1:][-300:] + [entry]
                return
            self._open(at)
            for e in self.pending:
                self.file.write(json.dumps(e) + "\n")
            self.pending = []
        self.file.write(json.dumps(entry) + "\n")
        self.file.flush()
        if passed:
            self.crossings += passed
            self._say(f"Recording {self.session}: {self.crossings} passages of the line so far.")

    def _take(self, at, message):
        lines = message.split("\n")
        start = next((x.split("|") for x in lines if x.startswith("init|")), None)
        title = next((x.split("|", 2)[2] for x in lines if x.startswith("title2|")), None)
        title = title or next((x.split("|", 2)[2] for x in lines if x.startswith("title1|")), None)
        if start and (start[1] == "n" or (title or "") != (self.session or "")):
            self._close()               # a new session, or none: a reconnect repeats the running one
            self.seen = None
            if start[1] != "n":
                self.session = title or "Session"
                self._open(at)
        grid = next((x for x in lines if x.startswith("grid|")), None)
        if grid:
            self.seen = (self.session or title or "Session", max(0, len(_ROW.findall(grid)) - 1))
        if self.file:
            self.file.write(json.dumps({"t": round(at, 3), "m": message}) + "\n")
            self.file.flush()
            passed = sum(1 for x in lines if "|*|" in x)
            if passed:
                self.crossings += passed
                self._say(f"Recording {self.session}: {self.crossings} passages of the line so far.")

    def _open(self, at):
        self.folder = self.folder or FOLDER / self.place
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
        self.pending = []
        if not self.file:
            return
        self.file.close()
        path = Path(self.file.name)
        if self.crossings:
            self.saved.append(path)
        else:
            path.unlink(missing_ok=True)        # nobody drove: nothing to keep
        self.file, self.session = None, None


def trial(page, seconds=90, report=None, stopping=None):
    """Listens to a live timing page for a while, as a test, keeping nothing.

    {'connected', 'error', 'seen': (session shown, karts) or None,
     'sessions': [{'title', 'race', 'karts', 'passages', 'laps', 'clock'}]}: what crossed the line,
    how many of those passages came with a lap time, and how many with the race clock.
    """
    import shutil
    import tempfile
    folder = Path(tempfile.mkdtemp(prefix="kartlive-test-"))
    recorder = Recorder(page, lambda text, saved: report and report(text), folder=folder)
    recorder.start()
    end = time.time() + seconds
    while time.time() < end and not (stopping and stopping.is_set()):
        time.sleep(0.2)
    recorder.stop()
    out = {"connected": recorder.connected, "error": recorder.error, "seen": recorder.seen, "sessions": []}
    for path in sorted(folder.glob(f"*{SUFFIX}")):
        s = read(path)
        karts = [k for k in s.karts.values() if k.crossings]
        passes = [c for k in karts for c in k.crossings if c[1] or c[2] is None or c[2] > 1]  # not the grid
        out["sessions"].append({"title": s.title, "race": s.race, "karts": len(karts), "passages": len(passes),
                                "laps": sum(1 for c in passes if c[1]),
                                "clock": sum(1 for c in passes if c[2] is not None)})
    shutil.rmtree(folder, ignore_errors=True)
    return out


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
    begun: int = None               # Speedhive: laps it had done at its first recorded passage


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
    sh_id: str = ""                                 # Speedhive: the session being read
    alias: dict = field(default_factory=dict)       # Apex: row -> the row this kart had before the table came again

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
        if kart.begun is not None:
            return self.race and kart.begun > 0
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
        # Apex's first passage has no race clock: order it by the place the timing gave there, before all laps
        first = min(k.crossings[0][0] for k in karts) - self.started
        clock = [[c[2] if c[2] is not None else
                  (first + 0.001 * (c[3] or 99) if n == 0 else c[0] - self.started)
                  for n, c in enumerate(k.crossings)] for k in karts]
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


def _clock(text):
    """A race clock such as '15:55.392' or '1:02:03.456' in seconds; None when it is not one."""
    try:
        parts = [float(x) for x in text.strip().split(":")]
    except ValueError:
        return None
    if not parts or len(parts) > 3 or any(p < 0 for p in parts):
        return None
    return round(sum(p * 60 ** i for i, p in enumerate(reversed(parts))), 3)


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
        elif "sh" in entry:
            _apply_speedhive(session, at, entry["sh"])
    if session.race:
        _missing_starts(session)
    return session


def _missing_starts(session):
    """Puts back the passage at the start of a race when the recording began just after it.

    The kart's first recorded passage then ends lap 1: race clock minus lap time is when it was at the line.
    """
    for kart in session.karts.values():
        laps = [c[1] for c in kart.crossings if c[1]]
        if not laps:
            continue
        at, last, total, _ = kart.crossings[0]
        if last and total is not None and 0 <= total - last < 0.6 * min(laps):
            kart.crossings.insert(0, (at - last, None, round(total - last, 3), None))
            kart.begun = 0 if kart.begun is not None else None


def _apply_speedhive(session, at, data):
    info, first = data.get("session"), False
    if info:
        first = info.get("id") != session.sh_id
        session.sh_id = info.get("id", "")
        session.title, session.kind = info.get("title", ""), info.get("kind", "p")
        session.track = info.get("track", "")
    for d in data.get("karts") or []:
        row = f"s{d.get('id')}"
        new = row not in session.karts
        kart = session.karts.setdefault(row, Kart(row))
        before = kart.cells.get("tTm")
        kart.cells.update(d)
        kart.kart, kart.name = str(d.get("no") or ""), d.get("nam") or kart.name
        pos = str(d.get("pos") or "")
        kart.position = int(pos) if pos.isdigit() else kart.position
        last, total = _time(d.get("lsTm") or ""), _clock(d.get("tTm") or "")
        if total is not None and d.get("tTm") != before and not (new and first):
            if not kart.crossings:
                kart.begun = d.get("ls") or 0
            kart.crossings.append((at, last, total, kart.position))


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
            _cell(session, session.alias.get(row, row), col, _value(value))
        elif re.fullmatch(r"r\d+", key):
            key = session.alias.get(key, key)
            kart = session.karts.setdefault(key, Kart(key))
            if kind == "#":
                kart.position = int(value or 0)
            elif kind == "*":
                passed.append(kart)
    for kart in passed:
        cells = kart.cells
        last = _time(cells.get(session.columns.get("last"), ""))
        total = _clock(cells.get(session.columns.get("total"), ""))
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
    cells = [(row, col, _value(value)) for row, col, _, value in _CELL.findall(table)]
    # the table can come again mid-race with new row numbers, and the drivers' names typed in at last
    # ("KART 41" -> a name): a kart keeps its passages under its old row, found by number and name, else number
    shown = {}
    for row, col, value in cells:
        shown.setdefault(row, {})[col] = value
    driven = [(r, k) for r, k in session.karts.items() if k.crossings]
    had = {(k.kart, k.name): r for r, k in driven}
    numbers = [k.kart for _, k in driven]
    by_number = {k.kart: r for r, k in driven if k.kart and numbers.count(k.kart) == 1}
    session.alias = {}
    for row, values in shown.items():
        number = values.get(session.columns.get("kart"), "")
        old = had.get((number, values.get(session.columns.get("name"), ""))) or by_number.get(number)
        if old and old != row:
            session.alias[row] = old
            stray = session.karts.pop(row, None)     # passages made while its number was not shown yet
            if stray:
                known = {c[2] for c in session.karts[old].crossings}
                session.karts[old].crossings = sorted(session.karts[old].crossings + [
                    c for c in stray.crossings if c[2] is None or c[2] not in known])
    for row, pos in _ROW.findall(table):
        if row != "r0":
            session.karts.setdefault(session.alias.get(row, row), Kart(row)).position = int(pos)
    for row, col, value in cells:
        _cell(session, session.alias.get(row, row), col, value)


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
