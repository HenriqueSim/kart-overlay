"""Kart Live Recorder - saves the circuit's live timing, for races without the PDFs."""
import json
import queue
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk

from kartpos import live
from kartpos.system import DATA, MAC, ui

BG, PANEL, FG, MUTED = "#14141c", "#1f1f2b", "#f2f2f5", "#9a9aab"
GREEN, RED, AMBER = "#00c85a", "#ff5a4f", "#ffb020"
SETTINGS = DATA / "recorder.json"


def _settings():
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Kart Live Recorder")
        self.configure(bg=BG, padx=24, pady=20)
        self.resizable(False, False)
        self.recorder, self.news = None, queue.Queue()
        self._style()
        self._build()
        self.list_saved()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(200, self._poll)

    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=FG, fieldbackground=PANEL, bordercolor="#33334a",
                    lightcolor=PANEL, darkcolor=PANEL, font=ui(11))
        s.configure("TButton", background="#2d2d3f", padding=(12, 6))
        s.map("TButton", background=[("active", "#3c3c55"), ("disabled", PANEL)], foreground=[("disabled", "#66667a")])
        s.configure("Go.TButton", background="#e10600", font=ui(12, True), padding=(12, 9))
        s.map("Go.TButton", background=[("active", "#ff2a22"), ("disabled", PANEL)])
        s.configure("Muted.TLabel", foreground=MUTED, font=ui(10))
        s.configure("TEntry", padding=5, insertcolor=FG)
        s.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG, rowheight=24, font=ui(10))
        s.configure("Treeview.Heading", background="#2d2d3f", foreground=FG, font=ui(10))
        s.map("Treeview", background=[("selected", "#3d3d5c")], foreground=[])
        s.configure("TCheckbutton", background=BG, foreground=FG)
        s.map("TCheckbutton", background=[("active", BG)])

    def _build(self):
        ttk.Label(self, text="Record the live timing", font=ui(15, True)).pack(anchor="w")
        ttk.Label(self, style="Muted.TLabel", wraplength=640, justify="left", text=(
            "For races without the lap times PDF. Start it at home in the morning and leave this computer on: every "
            "session is saved, with everybody's lap times. Later, choose the recording of your race in the other two "
            "apps, where you would choose the PDF.")).pack(anchor="w", pady=(4, 14))
        row = ttk.Frame(self)
        row.pack(fill="x")
        ttk.Label(row, text="Live timing page").pack(side="left")
        self.v_page = tk.StringVar(value=_settings().get("page", live.DEFAULT_PAGE))
        self.e_page = ttk.Entry(row, textvariable=self.v_page, width=46, font=ui(11))
        self.e_page.pack(side="left", padx=10, fill="x", expand=True)
        self.b_find = ttk.Button(row, text="Find and test...", command=self.find)
        self.b_find.pack(side="left")
        ttk.Label(self, style="Muted.TLabel", wraplength=640, justify="left", text=(
            "Apex Timing and MYLAPS Speedhive pages. Another circuit? Type its name or website and press "
            "Find and test: it checks at home that its timing can be recorded.")).pack(anchor="w", pady=(4, 0))
        self.v_awake = tk.BooleanVar(value=True)
        ttk.Checkbutton(self, text="Do not let this computer sleep while recording", variable=self.v_awake
                        ).pack(anchor="w", pady=(10, 0))
        self.b_go = ttk.Button(self, text="Start recording", style="Go.TButton", command=self.toggle)
        self.b_go.pack(fill="x", pady=(14, 0))
        self.l_state = tk.Label(self, text="Not recording.", bg=BG, fg=MUTED, font=ui(12), anchor="w",
                                wraplength=640, justify="left")
        self.l_state.pack(fill="x", pady=(10, 14))
        ttk.Label(self, text="Saved sessions", font=ui(12, True)).pack(anchor="w")
        box = ttk.Frame(self)
        box.pack(fill="both", pady=(6, 0))
        self.t_saved = ttk.Treeview(box, columns=("day", "time", "what", "karts", "laps"), show="headings", height=9)
        for c, text, w in (("day", "Day", 100), ("time", "Time", 110), ("what", "Session", 220),
                           ("karts", "Karts", 70), ("laps", "Laps", 70)):
            self.t_saved.heading(c, text=text, anchor="w")
            self.t_saved.column(c, width=w, anchor="w")
        scroll = ttk.Scrollbar(box, command=self.t_saved.yview)
        self.t_saved.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.t_saved.pack(side="left", fill="both", expand=True)
        row = ttk.Frame(self)
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(row, text="Open the folder", command=self.open_folder).pack(side="left")
        ttk.Label(row, style="Muted.TLabel", text="Recordings of sessions where nobody drove are not kept."
                  ).pack(side="left", padx=12)

    # ---------- actions ----------
    def toggle(self):
        if self.recorder:
            self.b_go.configure(state="disabled")
            self.l_state.configure(text="Stopping...", fg=MUTED)
            self.update()
            self.recorder.stop()
            self.recorder = None
            self.b_go.configure(text="Start recording", state="normal")
            self.l_state.configure(text="Not recording. What was recorded is in the list below.", fg=MUTED)
            self.e_page.configure(state="normal")
            self.b_find.configure(state="normal")
            self.list_saved()
            return
        text = self.v_page.get().strip()
        if text and "." not in text.split("/")[0] and "://" not in text:
            self.find()                         # a circuit's name, not an address: look it up first
            return
        try:
            page = live.page_address(text)
        except ValueError as e:
            messagebox.showerror("Live timing", str(e))
            return
        self.v_page.set(page)
        try:
            SETTINGS.parent.mkdir(parents=True, exist_ok=True)
            SETTINGS.write_text(json.dumps({"page": page}), encoding="utf-8")
        except OSError:
            pass
        self.recorder = live.Recorder(page, lambda text, saved: self.news.put((text, saved)), awake=self.v_awake.get())
        self.recorder.start()
        self.b_go.configure(text="Stop recording")
        self.e_page.configure(state="disabled")
        self.b_find.configure(state="disabled")
        self.l_state.configure(text="Connecting...", fg=FG)

    def find(self):
        Finder(self, self.v_page.get())

    def list_saved(self):
        self.t_saved.delete(*self.t_saved.get_children())
        for path, start, title, summary, end in live.recordings():
            a, b = datetime.fromtimestamp(start), datetime.fromtimestamp(end)
            self.t_saved.insert("", "end", values=(a.strftime("%a %d %b"), f"{a:%H:%M} - {b:%H:%M}", title,
                                                   summary["karts"], summary["laps"]))

    def open_folder(self):
        import os
        import subprocess
        live.FOLDER.mkdir(parents=True, exist_ok=True)
        if MAC:
            subprocess.Popen(["open", str(live.FOLDER)])
        else:
            os.startfile(live.FOLDER)

    def _poll(self):
        latest = None
        while not self.news.empty():
            latest = self.news.get()
        if latest and self.recorder:
            text, saved = latest
            bad = text.startswith("No connection")
            self.l_state.configure(text=f"{datetime.now():%H:%M}  {text}", fg=RED if bad else GREEN)
            if len(saved) != getattr(self, "_shown", 0):
                self._shown = len(saved)
                self.list_saved()
        self.after(500, self._poll)

    def _close(self):
        if self.recorder:
            if not messagebox.askyesno("Live timing", "Stop recording and close?"):
                return
            self.recorder.stop()
        self.destroy()


def explain(result):
    """What a page test found, in words, and the colour to show it in."""
    if not result["connected"]:
        return f"Could not connect. {result['error'] or 'The page did not answer.'}", RED
    seen = result["seen"]
    words = [f"Connected. On the page now: {seen[0]}, {seen[1]} karts." if seen else
             "Connected. No session is on the page now."]
    moving = [s for s in result["sessions"] if s["passages"]]
    if not moving:
        words.append("Nobody crossed the line during the test, so lap times could not be checked. "
                     "Test again while karts are on track.")
        return " ".join(words), AMBER
    s = max(moving, key=lambda s: s["passages"])
    words.append(f"During the test: {s['passages']} passages of the line, {s['laps']} with a lap time, "
                 f"{s['clock']} with the race clock.")
    if s["laps"] and s["clock"] >= 0.9 * s["passages"]:
        return " ".join(words + ["It works: lap times, and positions in races."]), GREEN
    if s["laps"]:
        return " ".join(words + ["It works for lap times. Positions cannot be worked out: "
                                 "this page does not give the race clock."]), AMBER
    return " ".join(words + ["The times did not arrive, so this page cannot be used."]), RED


class Finder(tk.Toplevel):
    """Finds the live timing of a circuit and listens to it for a while, to see that it can be recorded."""
    SECONDS = 90

    def __init__(self, app, text):
        super().__init__(app)
        self.app, self.news, self.stopping = app, queue.Queue(), threading.Event()
        self.rows, self.ends = {}, {}
        self.title("Find and test a live timing page")
        self.configure(bg=BG, padx=22, pady=18)
        self.transient(app)
        ttk.Label(self, text="Find and test a live timing page", font=ui(14, True)).pack(anchor="w")
        ttk.Label(self, style="Muted.TLabel", wraplength=600, justify="left", text=(
            "Type the circuit's name, its website, or the address of its live timing page. The test listens to it "
            f"for {self.SECONDS} seconds and shows what arrives, so you can check a circuit at home before race day. "
            "It tells the most while karts are on track.")).pack(anchor="w", pady=(4, 12))
        row = ttk.Frame(self)
        row.pack(fill="x")
        self.v_text = tk.StringVar(value=text.strip())
        entry = ttk.Entry(row, textvariable=self.v_text, width=44, font=ui(11))
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda e: self.go())
        self.b_go = ttk.Button(row, text="Find and test", style="Go.TButton", command=self.go)
        self.b_go.pack(side="left", padx=(10, 0))
        self.l_state = tk.Label(self, text="", bg=BG, fg=MUTED, font=ui(11), anchor="w", wraplength=600,
                                justify="left")
        self.l_state.pack(fill="x", pady=(12, 4))
        self.f_found = ttk.Frame(self)
        self.f_found.pack(fill="x")
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(200, self._poll)
        entry.focus_set()

    def go(self):
        self.stopping.set()                     # a test still running is not wanted any more
        self.stopping = threading.Event()
        for w in self.f_found.winfo_children():
            w.destroy()
        self.rows, self.ends = {}, {}
        self.l_state.configure(text="Looking for the live timing...", fg=FG)
        self.b_go.configure(state="disabled")
        text, stopping, news = self.v_text.get(), self.stopping, self.news

        def work():
            try:
                found = live.find(text)[:3]
            except ValueError as e:
                news.put(("error", str(e)))
                return
            news.put(("found", found))
            for i, (_, page, _) in enumerate(found):
                threading.Thread(target=lambda i=i, page=page: news.put(
                    ("result", i, live.trial(page, self.SECONDS, stopping=stopping))), daemon=True).start()
        threading.Thread(target=work, daemon=True).start()

    def _row(self, i, system, page, label):
        box = tk.Frame(self.f_found, bg=PANEL, padx=14, pady=10)
        box.pack(fill="x", pady=(8, 0))
        top = tk.Frame(box, bg=PANEL)
        top.pack(fill="x")
        tk.Label(top, text=label, bg=PANEL, fg=FG, font=ui(11, True), anchor="w").pack(side="left")
        ttk.Button(top, text="Use this page", command=lambda: self.use(page)).pack(side="right")
        tk.Label(box, text=page, bg=PANEL, fg=MUTED, font=ui(9), anchor="w").pack(fill="x")
        result = tk.Label(box, text="Listening...", bg=PANEL, fg=MUTED, font=ui(10), anchor="w", wraplength=560,
                          justify="left")
        result.pack(fill="x", pady=(6, 0))
        self.rows[i], self.ends[i] = result, time.time() + self.SECONDS

    def use(self, page):
        self.app.v_page.set(page)
        self._close()

    def _poll(self):
        if not self.winfo_exists():
            return
        while not self.news.empty():
            news = self.news.get()
            if news[0] == "error":
                self.l_state.configure(text=news[1], fg=RED)
                self.b_go.configure(state="normal")
            elif news[0] == "found":
                many = len(news[1]) > 1
                self.l_state.configure(fg=FG, text=f"Found {len(news[1])} live timing pages. Listening to them..."
                                       if many else "Found it. Listening...")
                for i, found in enumerate(news[1]):
                    self._row(i, *found)
            elif news[0] == "result" and news[1] in self.rows:
                text, colour = explain(news[2])
                self.rows[news[1]].configure(text=text, fg=colour)
                self.ends.pop(news[1], None)
                if not self.ends:
                    self.l_state.configure(text="Done. Press Use this page to record it.", fg=FG)
                    self.b_go.configure(state="normal")
        for i, end in self.ends.items():
            self.rows[i].configure(text=f"Listening... {max(0, round(end - time.time()))} s left")
        self.after(300, self._poll)

    def _close(self):
        self.stopping.set()
        self.destroy()


def main(args):
    app = App()
    if args:
        app.v_page.set(args[0])
    app.mainloop()


if __name__ == "__main__":
    main(sys.argv[1:])
