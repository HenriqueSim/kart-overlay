"""Kart Live Recorder - saves the circuit's live timing, for races without the PDFs."""
import json
import queue
import sys
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk

from kartpos import live
from kartpos.system import DATA, MAC, ui

BG, PANEL, FG, MUTED = "#14141c", "#1f1f2b", "#f2f2f5", "#9a9aab"
GREEN, RED = "#00c85a", "#ff5a4f"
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
        ttk.Label(self, style="Muted.TLabel", text="Only Apex Timing pages, such as live.apex-timing.com/kip-palmela"
                  ).pack(anchor="w", pady=(4, 0))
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
            self.list_saved()
            return
        try:
            page = live.page_address(self.v_page.get())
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
        self.l_state.configure(text="Connecting...", fg=FG)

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


def main(args):
    app = App()
    if args:
        app.v_page.set(args[0])
    app.mainloop()


if __name__ == "__main__":
    main(sys.argv[1:])
