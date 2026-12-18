"""Kart Position Overlay - the simple window: video in, transparent animation out."""
import queue
import sys
import threading
import time
import tkinter as tk
from collections import Counter
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import cv2
from PIL import Image, ImageTk

from kartpos import chart, line, live, overlay, pick, project, tower
from kartpos import laps as L
from kartpos.analyzer import find_events, scan_video
from kartpos.system import start, ui

BG, PANEL, FG, MUTED = "#14141c", "#1f1f2b", "#f2f2f5", "#9a9aab"
GREEN, RED, AMBER = "#00c85a", "#ff5a4f", "#e0b000"
PROJECTS = [("Kart Position project", "*.json")]
VIDEOS = [("Video", "*.mp4 *.mov *.mkv *.avi *.m4v *.webm"), ("All files", "*.*")]


def clock(t):
    return f"{int(t // 60)} min {int(t % 60):02d} s"


def video_info(path):
    """(fps, seconds) of a video, or None when it cannot be read."""
    cap = cv2.VideoCapture(str(path))
    ok, _ = cap.read()
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    seconds = cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps
    cap.release()
    return (fps, seconds) if ok and seconds > 0 else None


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Kart Position Overlay")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.video = self.output = self.file = None
        self.fps = self.duration = 0.0
        self.data = {}
        self.jobs, self.cancel = queue.Queue(), threading.Event()
        self.busy = self.loading = False
        self.editor = None
        self._style()
        self._build()
        self.refresh()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(80, self._poll)

    # ---------- layout ----------
    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=FG, fieldbackground=PANEL, bordercolor="#33334a",
                    lightcolor=PANEL, darkcolor=PANEL, font=ui(11))
        s.configure("TButton", background="#2d2d3f", padding=(12, 6))
        s.map("TButton", background=[("active", "#3c3c55"), ("disabled", PANEL)],
              foreground=[("disabled", "#66667a")])
        s.configure("Go.TButton", background="#e10600", font=ui(12, True), padding=(12, 9))
        s.map("Go.TButton", background=[("active", "#ff2a22"), ("disabled", PANEL)])
        s.configure("Muted.TLabel", foreground=MUTED, font=ui(10))
        s.configure("TSpinbox", arrowcolor=FG, background="#2d2d3f", foreground=FG, arrowsize=14, padding=4)
        s.map("TSpinbox", fieldbackground=[("disabled", BG)], foreground=[("disabled", "#66667a")])
        s.configure("Horizontal.TProgressbar", troughcolor=PANEL, background="#e10600")
        s.configure("Vertical.TScrollbar", troughcolor=PANEL, background="#55557a")
        s.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG, rowheight=24,
                    font=ui(10))
        s.configure("Treeview.Heading", background="#2d2d3f", foreground=FG, font=ui(10))
        s.map("Treeview", background=[("selected", "#3d3d5c")], foreground=[])
        s.configure("TCombobox", arrowcolor=FG, background="#2d2d3f", foreground=FG)
        s.map("TCombobox", fieldbackground=[("readonly", PANEL), ("disabled", BG)], foreground=[("readonly", FG)])
        s.map("TCheckbutton", background=[("active", BG)], foreground=[("disabled", "#66667a")])
        self.option_add("*TCombobox*Listbox.background", PANEL)
        self.option_add("*TCombobox*Listbox.foreground", FG)

    def _build(self):
        self._build_laps()
        f = ttk.Frame(self, padding=20)
        f.pack(side="left", anchor="n")
        f.columnconfigure(1, weight=1, minsize=330)

        def label(row, text):
            ttk.Label(f, text=text).grid(row=row, column=0, sticky="w", pady=7, padx=(0, 16))

        label(0, "Project")
        self.l_project = ttk.Label(f, text="", style="Muted.TLabel", width=46)
        self.l_project.grid(row=0, column=1, sticky="w")
        row = ttk.Frame(f)
        row.grid(row=0, column=2, sticky="ew")
        self.b_open = ttk.Button(row, text="Open...", command=self.choose_project)
        self.b_open.pack(side="left")
        self.b_save = ttk.Button(row, text="Save as...", command=self.save_project)
        self.b_save.pack(side="left", padx=(6, 0))

        label(1, "Race video")
        self.l_video = ttk.Label(f, text="No video chosen", style="Muted.TLabel", width=46)
        self.l_video.grid(row=1, column=1, sticky="w")
        self.b_video = ttk.Button(f, text="Choose...", command=self.choose_video)
        self.b_video.grid(row=1, column=2, sticky="ew")

        label(2, "Starting position")
        self.v_start, self.v_finish = tk.StringVar(), tk.StringVar()
        self.s_start = ttk.Spinbox(f, from_=1, to=99, width=5, textvariable=self.v_start)
        self.s_start.grid(row=2, column=1, sticky="w")

        label(3, "Finishing position")
        row = ttk.Frame(f)
        row.grid(row=3, column=1, columnspan=2, sticky="w")
        self.s_finish = ttk.Spinbox(row, from_=1, to=99, width=5, textvariable=self.v_finish)
        self.s_finish.pack(side="left")
        ttk.Label(row, text="   from the official result, optional, used to check the count",
                  style="Muted.TLabel").pack(side="left")

        label(4, "Save animation to")
        self.l_output = ttk.Label(f, text="", style="Muted.TLabel", width=46)
        self.l_output.grid(row=4, column=1, sticky="w")
        self.b_output = ttk.Button(f, text="Change...", command=self.choose_output)
        self.b_output.grid(row=4, column=2, sticky="ew")

        self.b_find = ttk.Button(f, text="1. Find overtakes", style="Go.TButton", command=self.find)
        self.b_find.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(14, 10))

        card = tk.Frame(f, bg=PANEL, padx=16, pady=12)
        card.grid(row=6, column=0, columnspan=3, sticky="ew")
        self.badge_view = tk.Label(card, bg=PANEL)
        self.badge_view.pack(side="right")

        def text(size, color):
            w = tk.Label(card, bg=PANEL, fg=color, font=ui(size), anchor="w",
                         justify="left", wraplength=400)
            w.pack(fill="x")
            return w
        self.l_final, self.l_count, self.l_length = text(13, FG), text(10, MUTED), text(10, MUTED)
        self.l_check = text(11, AMBER)

        fix = ttk.Frame(f)
        fix.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        self.b_fit = ttk.Button(fix, text="Correct it in the opening laps", command=self.fit)
        self.b_fit.pack(side="left")
        self.b_edit = ttk.Button(fix, text="Check overtakes / change look...", command=lambda: self.open_editor())
        self.b_edit.pack(side="right")

        self.b_export = ttk.Button(f, text="2. Export animation", style="Go.TButton", command=self.export)
        self.b_export.grid(row=8, column=0, columnspan=3, sticky="ew", pady=(12, 12))

        foot = ttk.Frame(f)
        foot.grid(row=9, column=0, columnspan=3, sticky="ew")
        self.progress = ttk.Progressbar(foot, maximum=1.0)
        self.progress.pack(side="left", fill="x", expand=True)
        self.b_cancel = ttk.Button(foot, text="Cancel", command=self.cancel.set)
        self.b_cancel.pack(side="right", padx=(10, 0))
        self.l_status = ttk.Label(f, style="Muted.TLabel", wraplength=600, text="Choose your race video to begin.")
        self.l_status.grid(row=10, column=0, columnspan=3, sticky="w", pady=(6, 0))
        for v in (self.v_start, self.v_finish):
            v.trace_add("write", lambda *_: self._typed())

    def _build_laps(self):
        p = ttk.Frame(self, padding=(0, 20, 20, 20))
        p.pack(side="right", anchor="n", fill="y")
        ttk.Label(p, text="Check every lap", font=ui(13, True)).pack(anchor="w")
        ttk.Label(p, style="Muted.TLabel", wraplength=400, text="Optional. Choose the lap times PDF and the results PDF of "
                  "the race, or a recording of the live timing. Then the app knows your position each time you "
                  "crossed the line.").pack(anchor="w", pady=(2, 8))
        row = ttk.Frame(p)
        row.pack(fill="x")
        self.b_pdf = ttk.Button(row, text="Choose PDFs...", command=self.choose_pdf)
        self.b_pdf.pack(side="left")
        self.b_live = ttk.Button(row, text="Recording...", command=self.choose_recording)
        self.b_live.pack(side="left", padx=(6, 0))
        self.l_pdf = ttk.Label(row, style="Muted.TLabel", justify="left")
        self.l_pdf.pack(side="left", padx=10)
        self.c_driver = ttk.Combobox(p, state="disabled", height=20)
        self.c_driver.pack(fill="x", pady=8)
        self.c_driver.bind("<<ComboboxSelected>>", lambda _: self.pick_driver(self.c_driver.current()))
        self.b_laps = ttk.Button(p, text="Check every lap", command=self.check_laps)
        self.b_laps.pack(fill="x")
        self.l_laps = tk.Label(p, bg=BG, fg=MUTED, font=ui(11), wraplength=400, justify="left", anchor="w")
        self.l_laps.pack(fill="x", pady=8)
        box = ttk.Frame(p)
        box.pack(fill="both", expand=True)
        self.t_laps = ttk.Treeview(box, columns=("what", "at", "pdf", "mine"), show="headings", height=11)
        for c, text, w in (("what", "Passage", 110), ("at", "In video", 76), ("pdf", "Official", 124), ("mine", "Counted", 84)):
            self.t_laps.heading(c, text=text, anchor="w")
            self.t_laps.column(c, width=w, anchor="w")
        scroll = ttk.Scrollbar(box, command=self.t_laps.yview)
        self.t_laps.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.t_laps.pack(side="left", fill="both", expand=True)
        self.t_laps.tag_configure("good", foreground=GREEN)
        self.t_laps.tag_configure("close", foreground=AMBER)
        self.t_laps.tag_configure("bad", foreground=RED)
        self.t_laps.bind("<Double-1>", lambda _: self.open_lap())
        ttk.Label(p, style="Muted.TLabel", text="Double-click a lap to see it in the editor.").pack(anchor="w", pady=(4, 8))
        self.b_shift = ttk.Button(p, command=self.use_better_start)
        self.b_shift.pack(fill="x", pady=(0, 4))
        self.b_fit_laps = ttk.Button(p, text="Correct it lap by lap", command=self.fit_laps)
        self.b_fit_laps.pack(fill="x")
        self.v_names = tk.BooleanVar()
        self.c_names = ttk.Checkbutton(p, text="Show the names around me in the animation", variable=self.v_names,
                                       command=lambda: self._save(names=self.v_names.get()))
        self.c_names.pack(anchor="w", pady=(10, 0))
        self.v_penalty = tk.BooleanVar(value=True)
        self.c_penalty = ttk.Checkbutton(p, text="Show penalties that change my position after the finish",
                                         variable=self.v_penalty, command=self._penalty_toggled)
        self.c_penalty.pack(anchor="w", pady=(4, 0))

    # ---------- values ----------
    @staticmethod
    def _position(var):
        text = var.get().strip()
        return int(text) if text.isdigit() and 1 <= int(text) <= 99 else None

    def timeline(self):
        since = self.data.get("race_start", 0.0)
        events = [e for e in self.data.get("events", []) if e.time >= since]
        return overlay.positions(self._position(self.v_start), events, self.data.get("total", 0))

    def look(self):
        saved = {k: v for k, v in self.data.get("look", {}).items()
                 if k in ("font", "f1_look", "corner", "scale")}
        if not Path(saved.get("font", "")).is_file():
            saved.pop("font", None)
        return overlay.Style(total=self.data.get("total", 0), **saved)

    def ready(self):
        return bool(self.data.get("analyzed") and self._position(self.v_start))

    def _typed(self):
        if self.video and not self.loading:
            start, finish = self._position(self.v_start), self._position(self.v_finish)
            self._save(finish=finish, **({"start": start} if start else {}))
        self.refresh()

    def _save(self, **changes):
        self.data.update(changes)
        try:
            project.save(self.file, video=str(self.video), duration=self.duration, **changes)
        except OSError as e:
            self.l_status.configure(text=f"Could not save your settings: {e}")

    def refresh(self):
        idle = not self.busy and self.editor is None

        def enable(widget, on):
            widget.configure(state="normal" if on else "disabled")
        enable(self.b_video, idle)
        enable(self.b_open, idle)
        enable(self.b_save, idle and self.video)
        for w in (self.s_start, self.s_finish, self.b_output, self.b_find):
            enable(w, idle and self.video)
        enable(self.b_edit, idle and self.data.get("analyzed"))
        enable(self.b_export, idle and self.ready())
        enable(self.b_cancel, self.busy)
        self._refresh_laps(idle, enable)
        self.b_find.configure(text="1. Find overtakes again" if self.data.get("analyzed") else "1. Find overtakes")
        self.l_output.configure(text=self._short(self.output) if self.output else "")
        self.l_project.configure(text=self._short(self.file.stem) if self.file else "Open one, or choose a video below")

        mismatch, check, color, count = False, "", AMBER, ""
        self.badge_view.configure(image="")
        if not self.data.get("analyzed"):
            final = "The final position will appear here"
        elif not self._position(self.v_start):
            final = "Type your starting position"
        else:
            tl = self.timeline()
            start, end, real = tl[0][1], tl[-1][1], self._position(self.v_finish)
            official, rows = self.official(), self.lap_rows()
            if official and rows:
                scene = self.scene()
                end = scene.timeline[-1][1] if scene else rows[-1][2]
            final = f"Started P{start}, finished P{end}"
            steps = [b[1] - a[1] for a, b in zip(tl, tl[1:])]
            count = f"{sum(d < 0 for d in steps)} overtakes made, {sum(d > 0 for d in steps)} times overtaken"
            if official and rows:
                wrong = sum(r[3] == "bad" for r in rows)
                if wrong:
                    check, color = f"{wrong} passage(s) do not fit the results. See Check every lap.", RED
                else:
                    check, color = f"Every lap fits the official results, P{official['rank']}.", GREEN
                    if official["penalties"]:
                        check += f" You crossed the line P{rows[-1][2]}, penalties did the rest."
            elif real is None:
                check = "Is that where you finished? If not, type your finishing position above."
            elif real == end:
                check, color = "Matches your finishing position.", GREEN
            else:
                mismatch = True
                check = (f"You finished P{real}, so the count is {abs(end - real)} off. "
                         "It most likely went wrong in the pack after the start.")
                color = RED
            self.photo = ImageTk.PhotoImage(overlay.badge(self.look(), end, unit=64), master=self)
            self.badge_view.configure(image=self.photo)
        self.l_final.configure(text=final)
        self.l_count.configure(text=count)
        self.l_length.configure(text=f"Animation length: {clock(self.duration)}, same as the video" if self.video else "")
        self.l_check.configure(text=check, fg=color)
        enable(self.b_fit, idle and mismatch)

    def sheet(self):
        return self.data.get("sheet") or {}

    def checked(self):
        """The positions from the PDFs, or None when they are missing or out of date."""
        c = self.sheet().get("chart")
        return [chart.Place(*p) for p in c["places"]] if c and (c.get("official") or c["for"] == self._basis()) else None

    def _basis(self):
        """What an estimate depends on."""
        return [self._position(self.v_start), self._position(self.v_finish), bool(self.sheet().get("results"))]

    def official(self):
        return (self.sheet().get("chart") or {}).get("official")

    def scene(self):
        return tower.from_sheet(self.sheet(), self.timeline(), self.v_names.get(), self.v_penalty.get())

    def _penalty_toggled(self):
        self._save(penalty=self.v_penalty.get())
        self.refresh()

    def lap_rows(self):
        """[(passage time, Place, counted position, good / close / bad)]"""
        places = self.checked()
        if not places or not self.ready():
            return []
        tl = self.timeline()
        out = []
        for t, place in zip(self.sheet()["passages"], places):
            mine = overlay.state_at(tl, t)[0]
            out.append((t, place, mine, place.judge(mine)))
        return out

    def _refresh_laps(self, idle, enable):
        sheet, rows = self.sheet(), self.lap_rows()
        drivers = sheet.get("drivers", [])
        enable(self.b_pdf, idle and self.video)
        enable(self.b_live, idle and self.video)
        self.c_driver.configure(values=[f"{d['kart']} - {d['name']}" for d in drivers],
                                state="readonly" if idle and drivers else "disabled")
        self.c_driver.set("" if not drivers else "Choose your name")
        if drivers and sheet.get("driver") is not None:
            self.c_driver.current(sheet["driver"])
        results = sheet.get("results")
        self.l_pdf.configure(text="No PDF chosen" if not drivers else "Live timing:\n" + self._short(
            Path(sheet["pdf"]).stem, 30) if sheet.get("live") else "\n".join((
            "Lap times: " + self._short(Path(sheet.get("pdf", "")).name, 34),
            "Results: " + (self._short(Path(results["pdf"]).name, 34) if results else "missing, so only an estimate"))))
        enable(self.b_laps, idle and sheet.get("driver") is not None and self._position(self.v_start))
        bad = [i for i, r in enumerate(rows) if r[3] == "bad"]
        close = sum(r[3] == "close" for r in rows)
        official = self.official() if rows else None
        self.better = overlay.better_start(
            self._position(self.v_start), self.data["events"], sheet["passages"], [r[1] for r in rows],
            self.data.get("race_start", 0.0), self.data.get("total", 0)) if official and bad else None
        self.b_shift.configure(text=f"Start from P{self.better} instead of P{self._position(self.v_start)}"
                               if self.better else "The starting position fits" if official else "Starting position not checked")
        enable(self.b_shift, idle and self.better)
        enable(self.b_fit_laps, idle and bad and not self.better)
        enable(self.c_names, idle and sheet.get("chart"))
        enable(self.c_penalty, idle and official and official["penalties"])
        self.t_laps.delete(*self.t_laps.get_children())
        for i, (t, place, mine, verdict) in enumerate(rows):
            spread = "" if place.low == place.high else f"  ({place.low} to {place.high})"
            self.t_laps.insert("", "end", iid=str(i), tags=(verdict,), values=(
                self.lap_name(i, len(rows)), f"{int(t // 60)}:{t % 60:04.1f}" if t >= 0 else "before",
                f"P{place.best}{spread}", f"P{mine}" + {"good": "", "close": "  ?", "bad": "  ✗"}[verdict]))
        if not drivers:
            text, color = "", MUTED
        elif sheet.get("driver") is None:
            text, color = "Choose your name.", AMBER
        elif not self._position(self.v_start):
            text, color = "Type your starting position first.", AMBER
        elif not self.checked():
            text, color = ("Something changed. Press Check every lap again." if sheet.get("chart")
                           else "Ready to check."), AMBER
        elif not rows:
            text, color = "Find the overtakes first, then they are compared here.", AMBER
        elif self.better:
            text, color = (f"Your overtakes look right, but the starting position does not: from P{self.better} "
                           "the laps fit."), RED
        elif not bad and official:
            text, color = f"The count is right at all {len(rows)} passages.", GREEN
        elif not bad:
            text, color = (f"The count fits the timing at all {len(rows)} passages." if not close else
                           f"The count fits the timing. {close} passage(s) are one place off: worth a look."), GREEN
        else:
            text, color = (f"{len(bad)} of {len(rows)} passages do not fit the timing. It first goes wrong at: "
                           f"{self.lap_name(bad[0], len(rows)).lower()}."), RED
        self.l_laps.configure(text=text, fg=color)

    @staticmethod
    def lap_name(i, n):
        return "Start line" if not i else "Finish" if i == n - 1 else f"End of lap {i}"

    @staticmethod
    def _short(path, limit=50):
        text = str(path)
        return text if len(text) <= limit else text[:14] + "..." + text[-(limit - 17):]

    # ---------- choosing files ----------
    def choose_video(self):
        f = filedialog.askopenfilename(title="Choose your race video", filetypes=VIDEOS)
        if f:
            self.load(f)

    def load(self, path, file=None):
        """Show a video with its project: the given one, or the last one used with it."""
        info = video_info(path)
        if not info:
            messagebox.showerror("Video", f"This video cannot be read:\n{path}")
            return False
        self.video = Path(path)
        self.file = Path(file) if file else project.current(path)
        self.fps, self.duration = info
        self._reload()
        saved = self.data.get("output")
        self.output = (Path(saved) if saved and Path(saved).parent.is_dir()
                       else self.video.with_name(f"{self.video.stem}_position_4K.mov"))
        self.refresh()
        self.l_video.configure(text=self._short(self.video.name), foreground=FG)
        self.l_status.configure(text="Set your starting position, then press Find overtakes."
                                if not self.data.get("analyzed") else "Your earlier work on this race is loaded.")
        return True

    def open_path(self, path):
        (self.open_project if Path(path).suffix.lower() == ".json" else self.load)(path)

    def choose_project(self):
        folder = self.file.parent if self.file else project.FOLDER
        f = filedialog.askopenfilename(title="Open a project", filetypes=PROJECTS, initialdir=folder)
        if f:
            self.open_project(f)

    def open_project(self, path):
        path = Path(path)
        try:
            data = project.read(path)
        except (OSError, ValueError) as e:
            messagebox.showerror("Project", f"{path.name} cannot be opened.\n{e}")
            return
        video = Path(data["video"])
        if not video.is_file():
            video = path.with_name(video.name)      # moved together with the project
        if not video.is_file():
            messagebox.showinfo("Project", f"The race video {video.name} is not where it was. Please show where it is now.")
            f = filedialog.askopenfilename(title=f"Find {video.name}", filetypes=VIDEOS)
            if not f:
                return
            video = Path(f)
        info, length = video_info(video), data.get("duration")
        if info and length and abs(info[1] - length) > 0.5 and not messagebox.askyesno(
                "Project", f"{video.name} is {clock(info[1])} long, but this project was made for a video of "
                           f"{clock(length)}. The overtakes may be at the wrong moments. Open it anyway?"):
            return
        if self.load(video, path):
            self._save()                            # remembers where the video is now
            self._remember()
            self.l_status.configure(text=f"Opened {path.stem}. Changes are saved to it automatically.")

    def save_project(self):
        f = filedialog.asksaveasfilename(title="Save the project as", defaultextension=".json", filetypes=PROJECTS,
                                         initialdir=self.file.parent, initialfile=self.file.name)
        if not f:
            return
        data = {**self.data, "video": str(self.video), "duration": self.duration, "output": str(self.output)}
        data.pop("current", None)
        try:
            project.write(f, data)
        except OSError as e:
            messagebox.showerror("Project", f"The project could not be saved:\n{e}")
            return
        self.file, self.data = Path(f), data
        self._remember()
        self.refresh()
        self.l_status.configure(text=f"Saved as {self.file.stem}. From now on, changes are saved to it automatically.")

    def _remember(self):
        try:
            project.use(self.video, self.file)
        except OSError:
            pass                                    # only a convenience, the project itself is safe

    def _reload(self):
        self.data = project.load(self.file)
        self.loading = True
        self.v_start.set(self.data.get("start") or "")
        self.v_finish.set(self.data.get("finish") or "")
        self.v_names.set(bool(self.data.get("names")))
        self.v_penalty.set(self.data.get("penalty", True))
        if not self.data.get("sheet"):
            self._borrow_sheet()
        sheet = self.data.get("sheet")
        if sheet and not sheet.get("results"):
            sheet["results"] = self._results_beside(sheet)
        self.loading = False
        self.refresh()

    def choose_output(self):
        f = filedialog.asksaveasfilename(
            title="Save the animation as", defaultextension=".mov", filetypes=[("QuickTime", "*.mov")],
            initialdir=self.output.parent, initialfile=self.output.name, confirmoverwrite=False)
        if f:
            self.output = Path(f)
            self._save(output=str(self.output))
            self.refresh()

    # ---------- checking every lap ----------
    def _lap_timer(self):
        """What the Lap Timer app already knows about this video."""
        try:
            return L.load(L.current(self.video))
        except OSError:
            return {}

    def _borrow_sheet(self):
        d = self._lap_timer()
        if d.get("drivers") and d.get("driver") is not None:
            self.data["sheet"] = {"pdf": d.get("pdf", ""), "drivers": d["drivers"], "driver": d["driver"]}

    def choose_pdf(self):
        files = filedialog.askopenfilenames(title="Choose the lap times PDF and the results PDF (hold Ctrl to pick both)",
                                            filetypes=[("PDF", "*.pdf")])
        if files:
            self.load_pdfs(files)

    @staticmethod
    def _results_beside(sheet):
        """Results 1.pdf next to Lap time records 1.pdf, when it is from the same race."""
        path = Path(sheet.get("pdf") or "")
        other = path.with_name(path.name.replace("Lap time records", "Results")) if path.name else path
        if other == path or not other.is_file():
            return None
        try:
            results = L.read_results(other)
        except (OSError, ValueError):
            return None
        return results if results and L.same_race(sheet["drivers"], results) else None

    def choose_recording(self):
        f = pick.choose(self, self.video, self.duration)
        if f:
            self.load_pdfs([f])

    def load_pdfs(self, paths):
        """Lap times and results in any order; what a PDF is, is seen from its contents."""
        sheet, results = dict(self.sheet()), None
        recorded = [p for p in paths if Path(p).suffix.lower() == live.SUFFIX]
        if recorded:
            try:
                drivers = L.read_pdf(recorded[0])
            except (OSError, ValueError) as e:
                messagebox.showerror("Live timing", f"{Path(recorded[0]).name}\n{e}")
                return
            sheet = {"pdf": str(recorded[0]), "drivers": drivers, "driver": L.known_driver(drivers), "live": True}
            self._save(sheet=sheet)
            self.refresh()
            if sheet["driver"] is not None and self._position(self.v_start):
                self.check_laps()
            return
        for path in paths:
            try:
                found = L.read_results(path)
                if found:
                    results = found
                else:
                    drivers = L.read_pdf(path)
                    sheet = {"pdf": str(path), "drivers": drivers, "driver": L.known_driver(drivers),
                             "results": sheet.get("results")}
            except (OSError, ValueError) as e:
                messagebox.showerror("PDF", f"{Path(path).name}\n{e}")
                return
        if not sheet.get("drivers"):
            messagebox.showinfo("PDF", "That is the results sheet. Please choose the lap times PDF of the race as well.")
            return
        if results and not L.same_race(sheet["drivers"], results):
            messagebox.showerror("PDF", "The results and the lap times are not from the same race: "
                                        "the best laps are different.")
            return
        old = sheet.get("results")
        sheet["results"] = results or (old if old and L.same_race(sheet["drivers"], old) else self._results_beside(sheet))
        sheet.pop("chart", None)
        self._save(sheet=sheet)
        self.refresh()
        if sheet["driver"] is not None and self._position(self.v_start):
            self.check_laps()

    def pick_driver(self, i):
        sheet = self.sheet()
        if i == sheet.get("driver"):
            return
        self._save(sheet={"pdf": sheet["pdf"], "drivers": sheet["drivers"], "results": sheet.get("results"),
                          "live": sheet.get("live"), "driver": i})
        L.remember_driver(sheet["drivers"][i]["name"])
        self.refresh()

    def check_laps(self):
        sheet = dict(self.sheet())
        drivers, me, video = sheet["drivers"], sheet["driver"], self.video
        if len(drivers) < 2:
            messagebox.showinfo("Check every lap", "This PDF has only one driver. The times of everybody in the race are needed.")
            return
        start, finish = self._position(self.v_start), self._position(self.v_finish)
        laps, results, basis = drivers[me]["laps"], sheet.get("results"), self._basis()
        # passages checked by the user in the Lap Timer app are better than looking again
        known = self._lap_timer()
        passages = known.get("passages", []) if known.get("laps") == laps else []
        if len(passages) != len(laps) + 1:
            passages = sheet.get("passages", [])

        def job(report):
            found = passages
            if len(found) != len(laps) + 1:
                guesses = line.find(video, laps, lambda p: report(p * .8), self.cancel.is_set)
                if guesses is None:
                    return None
                if not guesses:
                    raise RuntimeError("The start/finish line was not found. Open this race in the Lap Timer app, "
                                       "show it where the line is, and check again.")
                found = [round(guesses[0][0] + s, 3) for s in L.starts(laps)]
            if sheet.get("live"):
                session = live.read(sheet["pdf"])
                result = session.chart(me)
                if not result:
                    raise RuntimeError(
                        "This recording cannot tell positions: " + ("it is not a race." if not session.race else
                        "it began after the start of the race. Start recording before the race."))
                return found, result
            result = results and chart.exact(drivers, me, results)
            if result:
                return found, result
            result = chart.solve(drivers, me, start, finish, progress=lambda p: report(.8 + p * .2),
                                 cancelled=self.cancel.is_set)
            return result and (found, result)

        def done(answer):
            found, result = answer
            self._save(sheet={**sheet, "passages": found, "chart": {
                "for": basis, "official": result.official, "places": [[p.best, p.low, p.high, p.slack] for p in result.places],
                "order": result.order}})
            if not result.official:
                return ("This is an estimate, " + ("because the results do not show your gap at the finish."
                        if results else "because the results PDF is missing.") + " It can be a place or two off.")
            if sheet.get("live"):
                gaps = getattr(result, "gaps", [])
                if gaps:
                    from datetime import datetime
                    return ("The recording lost the connection during the race, at " + ", ".join(
                        f"{datetime.fromtimestamp(a):%H:%M:%S} for {b - a:.0f} s" for a, b in gaps)
                        + ". Laps that ended then are missing, so positions after it can be off.")
                return "Every lap is checked with the live timing. Penalties given after the race are not in it."
            note = " Some penalties could not be read: " + "; ".join(results["other"]) if results["other"] else ""
            return "Every lap is checked with the official results." + note
        self._work("Checking every lap", job, done)

    def use_better_start(self):
        self.v_start.set(str(self.better))

    def fit_laps(self):
        before = self.data["events"]

        def corrected(replace_mine):
            return overlay.fit_laps(self._position(self.v_start), before, self.sheet()["passages"], self.checked(),
                                    self.data.get("race_start", 0.0), self.data.get("total", 0), replace_mine)
        events = corrected(False)
        if self.official():                         # the results are certain enough to doubt my own marks
            strict = corrected(True)
            mine = Counter(e.time for e in before if e.source == "manual")
            gone = sorted((mine - Counter(e.time for e in strict if e.source == "manual")).elements())
            if gone and messagebox.askyesno("Correct it lap by lap", (
                    "The official results do not agree with overtakes you set yourself, at "
                    + ", ".join(clock(t) for t in gone) + ".\n\nRemove them? With No they stay, and another "
                    "moment of that lap is changed instead.")):
                events = strict
        fitted = sum(e.source == "fitted" for e in events)
        self._save(events=events)
        self.refresh()
        left = sum(r[3] == "bad" for r in self.lap_rows())
        self.l_status.configure(text=(
            f"{fitted} moment(s) were changed or added. The count now fits the timing at the line, but when exactly "
            "each pass happened is a guess. They are marked 'fitted' in the editor." if not left else
            f"{left} passage(s) still do not fit, because of overtakes you set yourself. Check those laps in the editor."))

    def open_lap(self):
        sel, rows = self.t_laps.selection(), self.lap_rows()
        if sel and self.editor is None and not self.busy and int(sel[0]) < len(rows):
            i = int(sel[0])
            self.open_editor(max(0.0, rows[i - 1][0] if i else rows[0][0] - 10))

    # ---------- actions ----------
    def find(self):
        if self.data.get("analyzed") and not messagebox.askyesno("Find overtakes again", project.AGAIN):
            return
        video = self.video

        def job(report):
            from kartpos.detector import Detector
            samples = scan_video(video, Detector(), report, self.cancel.is_set)
            return None if samples is None else find_events(samples)

        def done(found):
            mine = [e for e in self.data.get("events", []) if e.source == "manual"]
            found = [e for e in found if not any(abs(m.time - e.time) < 1.5 for m in mine)]
            self._save(events=sorted(mine + found, key=lambda e: e.time), analyzed=True)
            return "Done. Check the final position, then export."
        self._work("Looking for overtakes", job, done)

    def fit(self):
        events = overlay.fit_finish(self._position(self.v_start), self._position(self.v_finish),
                                    self.data["events"], self.data.get("race_start", 0.0),
                                    self.data.get("total", 0))
        if events is None:
            self.l_status.configure(text="The opening laps cannot explain the whole difference. "
                                         "Use Check overtakes to correct the rest of the race.")
            return
        changed = sum(a.delta != b.delta for a, b in zip(self.data["events"], events))
        self._save(events=events)
        self.refresh()
        self.l_status.configure(text=f"Changed {changed} moment(s) in the opening laps. The total is now right, but "
                                     "which passes were changed is a guess. Use Check overtakes to see them.")

    def open_editor(self, at=0.0):
        self.editor = start("editor", self.video, self.file, at)
        self.l_status.configure(text="Close the editor window when you are done, and this window will update.")
        self.refresh()

    def export(self):
        out = self.output
        if out.resolve() == self.video.resolve():
            messagebox.showerror("Export", "Choose another name: that is your race video.")
            return
        if not out.parent.is_dir():
            messagebox.showerror("Export", f"This folder does not exist:\n{out.parent}")
            return
        if out.exists() and not messagebox.askyesno("Export", f"{out.name} already exists. Replace it?"):
            return
        args = (out, self.look(), self.timeline(), self.duration, overlay.export_rate(self.fps),
                overlay.SIZES["4K (3840x2160)"])
        scene = self.scene()

        def done(path):
            info = video_info(path)
            if not info or abs(info[1] - self.duration) > 0.1:
                raise RuntimeError("The exported file does not have the expected length.")
            return (f"Saved {path.name}: {clock(info[1])}, ends on P{(scene.timeline if scene else args[2])[-1][1]}, "
                    f"{path.stat().st_size / 1e6:.0f} MB.")
        self._work("Exporting", lambda rep: overlay.export(
            *args, progress=rep, cancelled=self.cancel.is_set, scene=scene), done)

    # ---------- background work ----------
    def _work(self, label, job, done):
        self.busy = True
        self.cancel.clear()
        self.l_status.configure(text=label + "...")
        self.refresh()
        began = time.time()

        def report(p):
            left = (time.time() - began) / p * (1 - p) if p > 0.02 else 0
            self.jobs.put(("progress", p, f"{label}... {p:.0%}" + (f", about {clock(left)} left" if left else "")))

        def run():
            try:
                self.jobs.put(("done", done, job(report)))
            except Exception as e:
                self.jobs.put(("error", f"{type(e).__name__}: {e}"))
        threading.Thread(target=run, daemon=True).start()

    def _poll(self):
        if self.editor is not None and self.editor.poll() is not None:
            self.editor = None
            self._reload()
            self.l_status.configure(text="Updated with your changes from the editor.")
        while not self.jobs.empty():
            kind, *rest = self.jobs.get()
            if kind == "progress":
                self.progress["value"] = rest[0]
                self.l_status.configure(text=rest[1])
                continue
            self.busy = False
            self.progress["value"] = 0
            problem = rest[0] if kind == "error" else None
            message = "Cancelled."
            if kind == "done" and rest[1] is not None:
                try:
                    message = rest[0](rest[1])
                except (RuntimeError, OSError) as e:
                    problem = str(e)
            self.l_status.configure(text="Something went wrong." if problem else message)
            self.refresh()
            if problem:
                messagebox.showerror("Error", problem)
        self.after(80, self._poll)

    def _close(self):
        self.cancel.set()
        self.destroy()


def main(args):
    app = App()
    if args:
        app.after(100, lambda: app.open_path(args[0]))
    app.mainloop()


if __name__ == "__main__":
    main(sys.argv[1:])
