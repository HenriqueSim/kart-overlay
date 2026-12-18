"""Kart Lap Timer - official lap times from the PDF as a transparent F1 style animation."""
import queue
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import cv2
from PIL import ImageTk

from kartpos import laps as L
from kartpos import line, live, overlay, pick, timer_art
from kartpos.player import Player, clock
from kartpos.system import fonts, ui

BG, PANEL, FG, MUTED = "#14141c", "#1f1f2b", "#f2f2f5", "#9a9aab"
GREEN, RED, AMBER, PURPLE = "#00c85a", "#ff5a4f", "#e0b000", "#c77dff"
VIDEOS = [("Video", "*.mp4 *.mov *.mkv *.avi *.m4v *.webm"), ("All files", "*.*")]
PROJECTS = [("Lap timer project", "*.json")]
OFF = 0.30        # s, a passage this far from the official lap time is pointed out
NOTES = {"first": "", "best": "new best lap", "fastest": "fastest lap of the race so far", "slower": ""}


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Kart Lap Timer")
        self.configure(bg=BG)
        self.resizable(False, False)
        self._clear()
        self.file = self.video = self.output = None
        self.jobs, self.cancel, self.busy = queue.Queue(), threading.Event(), False
        self.loading = self.quiet = False
        self.font_path = str(overlay.DEFAULT_FONT)
        self._style()
        self._build()
        self._keys()
        self.refresh()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(80, self._poll)

    def _clear(self):
        self.pdf, self.drivers, self.driver = "", [], None
        self.laps, self.passages, self.linked = [], [], True    # linked: placed from the official times
        self.guesses, self.guess = [], 0
        self.bad_entry = ""

    # ---------- layout ----------
    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=FG, fieldbackground=PANEL, bordercolor="#33334a",
                    lightcolor=PANEL, darkcolor=PANEL, font=ui(10))
        s.configure("TButton", background="#2d2d3f", padding=(10, 6))
        s.map("TButton", background=[("active", "#3c3c55"), ("disabled", PANEL)],
              foreground=[("disabled", "#66667a")])
        s.configure("Go.TButton", background="#e10600", font=ui(11, True), padding=(12, 8))
        s.map("Go.TButton", background=[("active", "#ff2a22"), ("disabled", PANEL)])
        s.configure("Small.TButton", padding=(4, 1))
        s.configure("Muted.TLabel", foreground=MUTED)
        s.configure("Head.TLabel", font=ui(12, True))
        s.configure("TNotebook", background=BG, borderwidth=0)
        s.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(18, 8), font=ui(11))
        s.map("TNotebook.Tab", background=[("selected", "#2d2d3f")], foreground=[("selected", FG)])
        s.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG, rowheight=25)
        s.configure("Treeview.Heading", background="#2d2d3f", foreground=FG)
        s.map("Treeview", background=[("selected", "#3d3d5c")], foreground=[])
        s.configure("TCombobox", arrowcolor=FG, background="#2d2d3f", foreground=FG)
        s.map("TCombobox", fieldbackground=[("readonly", PANEL)], foreground=[("readonly", FG)])
        s.configure("TEntry", foreground=FG, insertcolor=FG)
        s.configure("Bad.TEntry", fieldbackground="#7a1f1f")
        for w in ("Horizontal.TScale", "Vertical.TScrollbar", "Horizontal.TProgressbar"):
            s.configure(w, troughcolor=PANEL, background="#55557a")
        s.configure("Horizontal.TProgressbar", background="#e10600")
        s.map("TCheckbutton", background=[("active", BG)])
        self.option_add("*TCombobox*Listbox.background", PANEL)
        self.option_add("*TCombobox*Listbox.foreground", FG)

    def _build(self):
        top = ttk.Frame(self, padding=(16, 12, 16, 4))
        top.pack(fill="x")
        ttk.Label(top, text="Project", style="Muted.TLabel").pack(side="left")
        self.l_project = ttk.Label(top, text="")
        self.l_project.pack(side="left", padx=8)
        self.b_save = ttk.Button(top, text="Save as...", command=self.save_as)
        self.b_save.pack(side="right")
        self.b_open = ttk.Button(top, text="Open...", command=self.choose_project)
        self.b_open.pack(side="right", padx=6)

        self.tabs = ttk.Notebook(self)
        self.tabs.pack(padx=16, pady=4, fill="both", expand=True)
        pages = []
        for title in ("1. Video and times", "2. Edit times", "3. Start/finish line", "4. Look and export"):
            page = ttk.Frame(self.tabs, padding=14)
            self.tabs.add(page, text=title)
            pages.append(page)
        self._page_times(pages[0])
        self._page_edit(pages[1])
        self._page_line(pages[2])
        self._page_export(pages[3])
        self.tabs.bind("<<NotebookTabChanged>>", self._tab_changed)

        foot = ttk.Frame(self, padding=(16, 4, 16, 12))
        foot.pack(fill="x")
        self.progress = ttk.Progressbar(foot, length=260, maximum=1.0)
        self.progress.pack(side="left")
        self.b_cancel = ttk.Button(foot, text="Cancel", command=self.cancel.set)
        self.b_cancel.pack(side="left", padx=10)
        self.l_status = ttk.Label(foot, style="Muted.TLabel", text="Choose your race video to begin.")
        self.l_status.pack(side="left")

    @staticmethod
    def _tree(parent, columns, height):
        box = ttk.Frame(parent)
        tree = ttk.Treeview(box, columns=[c[0] for c in columns], show="headings", height=height)
        for name, title, width in columns:
            tree.heading(name, text=title, anchor="w")
            tree.column(name, width=width, anchor="w")
        scroll = ttk.Scrollbar(box, command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        for tag, color in (("best", GREEN), ("fastest", PURPLE), ("off", RED), ("muted", MUTED)):
            tree.tag_configure(tag, foreground=color)
        return box, tree

    def _page_times(self, p):
        p.columnconfigure(1, weight=1)
        for r, text in enumerate(("Race video", "Lap times", "Driver")):
            ttk.Label(p, text=text).grid(row=r, column=0, sticky="w", pady=6, padx=(0, 16))
        self.l_video = ttk.Label(p, style="Muted.TLabel")
        self.l_video.grid(row=0, column=1, sticky="w")
        self.b_video = ttk.Button(p, text="Choose...", command=self.choose_video)
        self.b_video.grid(row=0, column=2)
        self.l_pdf = ttk.Label(p, style="Muted.TLabel")
        self.l_pdf.grid(row=1, column=1, sticky="w")
        self.b_pdf = ttk.Button(p, text="Choose PDF...", command=self.choose_pdf)
        self.b_pdf.grid(row=1, column=2)
        self.b_live = ttk.Button(p, text="Recording...", command=self.choose_recording)
        self.b_live.grid(row=1, column=3, padx=(6, 0))
        self.c_driver = ttk.Combobox(p, state="readonly", width=44, height=20)
        self.c_driver.grid(row=2, column=1, sticky="w")
        self.c_driver.bind("<<ComboboxSelected>>", lambda _: self.pick_driver(self.c_driver.current()))
        self.l_total = ttk.Label(p, style="Head.TLabel")
        self.l_total.grid(row=3, column=0, columnspan=3, sticky="w", pady=(14, 6))
        box, self.t_laps = self._tree(p, [("lap", "Lap", 70), ("time", "Time", 130),
                                          ("gap", "Compared with best so far", 200), ("note", "", 260)], 15)
        box.grid(row=4, column=0, columnspan=3, sticky="nsew")
        ttk.Label(p, style="Muted.TLabel", text="Is something wrong? Correct it in the Edit times tab.").grid(
            row=5, column=0, columnspan=3, sticky="w", pady=(8, 0))

    def _page_edit(self, p):
        ttk.Label(p, text="Correct your lap times", style="Head.TLabel").pack(anchor="w")
        ttk.Label(p, style="Muted.TLabel", text="Type times like 1:06.087. Changes are used as soon as every "
                                                "time can be read.").pack(anchor="w", pady=(2, 10))
        self.f_edit = ttk.Frame(p)
        self.f_edit.pack(anchor="w")
        row = ttk.Frame(p)
        row.pack(anchor="w", pady=12)
        self.b_lap = ttk.Button(row, text="Add a lap at the end", command=self.add_lap)
        self.b_lap.pack(side="left")
        self.b_reset = ttk.Button(row, text="Back to the PDF times", command=self.reset_laps)
        self.b_reset.pack(side="left", padx=8)
        self.l_edit = ttk.Label(p, foreground=RED)
        self.l_edit.pack(anchor="w")
        self.entries = []

    def _page_line(self, p):
        self.player = Player(p, self._paint, lambda: [(t, GREEN) for t in self.passages])
        self.player.pack(side="left", anchor="n")
        r = ttk.Frame(p, padding=(14, 0, 0, 0))
        r.pack(side="left", fill="both", expand=True)
        row = ttk.Frame(r)
        row.pack(fill="x")
        self.b_find = ttk.Button(row, text="Find the line", style="Go.TButton", command=self.find)
        self.b_find.pack(side="left")
        self.b_next = ttk.Button(row, text="Wrong place, try next guess", command=self.next_guess)
        self.b_next.pack(side="left", padx=8)
        self.l_count = ttk.Label(r, style="Head.TLabel")
        self.l_count.pack(anchor="w", pady=(10, 4))
        box, self.t_line = self._tree(r, [("what", "Passage", 100), ("at", "In video", 84), ("seen", "Lap in video", 88),
                                          ("pdf", "Official", 78), ("off", "Off by", 60)], 13)
        box.pack(fill="both", expand=True)
        self.t_line.bind("<<TreeviewSelect>>", self._pick)
        self.b_all = ttk.Button(r, text="The line is here: place all passages", command=self.anchor)
        self.b_all.pack(fill="x", pady=(8, 4))
        row = ttk.Frame(r)
        row.pack(fill="x")
        self.b_add = ttk.Button(row, text="Add passage here", command=self.add_passage)
        self.b_move = ttk.Button(row, text="Move only this one here", command=self.move_passage)
        self.b_delete = ttk.Button(row, text="Delete", command=self.delete_passage)
        for b in (self.b_add, self.b_move, self.b_delete):
            b.pack(side="left", padx=(0, 4))
        self.b_sheet = ttk.Button(r, text="See all passages side by side", command=self.sheet)
        self.b_sheet.pack(fill="x", pady=(4, 6))
        ttk.Label(r, style="Muted.TLabel", text="Keys: Space play, ← → 1 s, Shift+← → 5 s,\n"
                                                ", and . one frame, N next passage").pack(anchor="w")

    def _page_export(self, p):
        self.pic = tk.Label(p, bg="black")
        self.pic.pack(side="left", anchor="n")
        r = ttk.Frame(p, padding=(16, 0, 0, 0))
        r.pack(side="left", fill="both", expand=True)
        r.columnconfigure(1, weight=1)
        self.fonts = fonts()
        self.v_font = tk.StringVar(value=next(iter(self.fonts)))
        self.v_corner = tk.StringVar(value=timer_art.CORNERS[0])
        self.v_f1, self.v_banner = tk.BooleanVar(value=True), tk.BooleanVar(value=True)
        self.v_scale = tk.DoubleVar(value=1.0)
        self.v_size = tk.StringVar(value=next(iter(overlay.SIZES)))
        self.v_fmt = tk.StringVar(value=next(iter(overlay.FORMATS)))

        def choice(row, label, var, values, then):
            ttk.Label(r, text=label).grid(row=row, column=0, sticky="w", pady=4)
            c = ttk.Combobox(r, textvariable=var, values=values, state="readonly", width=30)
            c.grid(row=row, column=1, sticky="ew", padx=(10, 0))
            c.bind("<<ComboboxSelected>>", lambda _: then())
        choice(0, "Font", self.v_font, list(self.fonts), lambda: self.use_font(self.fonts[self.v_font.get()]))
        ttk.Button(r, text="Font file...", command=self.font_file).grid(row=0, column=2, padx=(6, 0))
        ttk.Checkbutton(r, text="F1 look (wide, slanted letters)", variable=self.v_f1,
                        command=self.changed).grid(row=1, column=1, columnspan=2, sticky="w", padx=10)
        choice(2, "Corner", self.v_corner, timer_art.CORNERS, self.changed)
        ttk.Label(r, text="Size").grid(row=3, column=0, sticky="w", pady=4)
        scale = ttk.Scale(r, from_=0.5, to=2.0, variable=self.v_scale, command=lambda _: self._look_preview())
        scale.grid(row=3, column=1, columnspan=2, sticky="ew", padx=(10, 0))
        scale.bind("<ButtonRelease-1>", lambda _: self.changed())
        ttk.Checkbutton(r, text="Show a new best lap at the top", variable=self.v_banner,
                        command=self.changed).grid(row=4, column=1, columnspan=2, sticky="w", padx=10)
        choice(5, "Resolution", self.v_size, list(overlay.SIZES), self.changed)
        choice(6, "Format", self.v_fmt, list(overlay.FORMATS), self.changed)
        ttk.Label(r, text="Save to").grid(row=7, column=0, sticky="w", pady=(18, 4))
        self.l_output = ttk.Label(r, style="Muted.TLabel", wraplength=230)
        self.l_output.grid(row=7, column=1, sticky="w", padx=10, pady=(18, 4))
        self.b_output = ttk.Button(r, text="Change...", command=self.choose_output)
        self.b_output.grid(row=7, column=2, pady=(18, 4))
        self.l_ready = ttk.Label(r, wraplength=380)
        self.l_ready.grid(row=8, column=0, columnspan=3, sticky="w", pady=10)
        self.b_export = ttk.Button(r, text="Export animation", style="Go.TButton", command=self.export)
        self.b_export.grid(row=9, column=0, columnspan=3, sticky="ew")

    def _keys(self):
        def bind(key, fn):
            def run(event):
                if self.tabs.index("current") != 2 or isinstance(event.widget, ttk.Entry):
                    return None
                fn()
                return "break"
            self.bind_all(key, run)
        # buttons and lists would otherwise swallow space / arrows
        for cls, keys in (("TButton", ["<space>"]), ("Treeview", ["<Left>", "<Right>", "<space>"])):
            for k in keys:
                self.unbind_class(cls, k)
        p = self.player
        for key, fn in (("<space>", p.toggle),
                        ("<Left>", lambda: p.seek(p.now - 1)), ("<Right>", lambda: p.seek(p.now + 1)),
                        ("<Shift-Left>", lambda: p.seek(p.now - 5)), ("<Shift-Right>", lambda: p.seek(p.now + 5)),
                        ("<comma>", lambda: p.step(-1)), ("<period>", lambda: p.step(1)), ("n", self.next_passage)):
            bind(key, fn)

    # ---------- what is shown ----------
    def others(self):
        return [d["laps"] for i, d in enumerate(self.drivers) if i != self.driver]

    def timer(self):
        return timer_art.Timer(self.passages, self.laps, self.others(), self.v_banner.get())

    def style(self):
        return overlay.Style(font=self.font_path, f1_look=self.v_f1.get(), corner=self.v_corner.get(),
                             scale=round(float(self.v_scale.get()), 2))

    def _paint(self, img, t):
        if self.laps and self.passages:
            timer_art.draw_on(img, self.style(), self._timer, t)

    def status(self, text):
        self.l_status.configure(text=text)

    def changed(self):
        """Something was edited: save it and show it."""
        self.save()
        self.refresh()

    def verdict(self):
        """(text, color) saying whether the passages fit the lap times."""
        have, need = len(self.passages), len(self.laps) + 1
        if not self.laps:
            return "Choose the PDF and your name first", MUTED
        if not have:
            return f"{need} passages to find", MUTED
        if have != need:
            return f"{have} of {need} passages: " + (f"add {need - have}" if have < need else f"delete {have - need}"), RED
        gaps = [b - a for a, b in zip(self.passages, self.passages[1:])]
        wrong = sum(abs(g - lap) > OFF for g, lap in zip(gaps, self.laps))
        if wrong:
            return f"{have} passages, but {wrong} do not fit the lap times", AMBER
        return f"All {have} passages fit the lap times", GREEN

    def refresh(self):
        self._timer = self.timer()
        idle, video, need = not self.busy, bool(self.video), len(self.laps) + 1

        def enable(on, *widgets):
            for w in widgets:
                w.configure(state="normal" if on else "disabled")
        enable(idle, self.b_video, self.b_open)
        enable(idle and video, self.b_pdf, self.b_live, self.b_save, self.b_output, self.b_lap)
        self.c_driver.configure(state="readonly" if idle and self.drivers else "disabled")
        enable(idle and video and self.laps, self.b_find, self.b_export, self.b_all, self.b_add)
        enable(idle and len(self.guesses) > 1, self.b_next)
        enable(idle and self.passages, self.b_move, self.b_delete, self.b_sheet)
        enable(idle and self.driver is not None, self.b_reset)
        enable(self.busy, self.b_cancel)
        for _, e, x in self.entries:
            enable(idle, e, x)
        self.l_project.configure(text=self.file.stem if self.file else "choose a video, or open a project")
        self.l_video.configure(text=self.video.name if video else "No video chosen")
        self.l_pdf.configure(text=Path(self.pdf).name if self.pdf else "No PDF or recording chosen")
        self.c_driver.configure(values=[f"{d['kart']} - {d['name']}" for d in self.drivers])
        if self.driver is None:
            self.c_driver.set("Choose your name" if self.drivers else "")
        else:
            self.c_driver.current(self.driver)

        self.t_laps.delete(*self.t_laps.get_children())
        for i, x in enumerate(self._timer.laps, 1):
            self.t_laps.insert("", "end", tags=(x["rank"],), values=(
                i, L.show(x["time"]), "" if x["gap"] is None else L.delta(x["gap"]), NOTES[x["rank"]]))
        if self.laps:
            best = min(self.laps)
            self.l_total.configure(text=f"{len(self.laps)} laps, best {L.show(best)} on lap "
                                        f"{self.laps.index(best) + 1}, total {L.show(sum(self.laps))}")
        else:
            self.l_total.configure(text="Your lap times will appear here")

        keep = self.selected()
        self.t_line.delete(*self.t_line.get_children())
        for i, t in enumerate(self.passages):
            seen = t - self.passages[i - 1] if i else None
            pdf = self.laps[i - 1] if 0 < i < need else None
            off = seen - pdf if pdf else None
            bad = i >= need or (off is not None and abs(off) > OFF)
            outside = not 0 <= t <= self.player.duration
            self.t_line.insert("", "end", iid=str(i), tags=("off" if bad else "muted" if outside else "ok",), values=(
                "Start" if not i else "Extra" if i >= need else "Finish" if i == need - 1 else f"End of lap {i}",
                "not in video" if outside else clock(t), L.show(seen) if seen else "", L.show(pdf) if pdf else "",
                f"{off:+.2f}" if off is not None else ""))
        if keep is not None and keep < len(self.passages):
            self.quiet = True
            self.t_line.selection_set(str(keep))
        text, color = self.verdict()
        self.l_count.configure(text=text, foreground=color)
        self.l_ready.configure(text=text, foreground=color)
        self.l_output.configure(text=str(self.output) if self.output else "")
        self.player.redraw_marks()
        self._look_preview()

    def _look_preview(self):
        if self.player.frame is None:
            return
        img = self.player.frame.copy()
        self._paint(img, self.player.now)
        img.thumbnail((760, 428))
        self.look_photo = ImageTk.PhotoImage(img, master=self)
        self.pic.configure(image=self.look_photo)

    def _tab_changed(self, _=None):
        tab = self.tabs.index("current")
        if tab != 2 and self.player.playing:
            self.player.toggle()
        if tab == 2:
            self.focus_set()
            if self.video and self.laps and not self.passages and not self.busy:
                self.find()
        if tab == 3:
            if self._timer.banners and not self._timer.banner_at(self.player.now):
                self.player.seek(self._timer.banners[-1][0] + 2)     # a moment that shows everything
            self._look_preview()

    # ---------- projects ----------
    def data(self):
        return {"video": str(self.video), "duration": self.player.duration, "pdf": self.pdf, "drivers": self.drivers,
                "driver": self.driver, "laps": self.laps, "passages": self.passages, "linked": self.linked,
                "guesses": self.guesses, "guess": self.guess, "output": str(self.output),
                "look": {"font": self.font_path, "f1_look": self.v_f1.get(), "corner": self.v_corner.get(),
                         "scale": self.v_scale.get(), "banner": self.v_banner.get(),
                         "size": self.v_size.get(), "format": self.v_fmt.get()}}

    def save(self):
        if not self.video or self.loading:
            return
        try:
            L.save(self.file, self.data())
        except OSError as e:
            self.status(f"Could not save your changes: {e}")

    def open_path(self, path):
        kind = Path(path).suffix.lower()
        if kind in (".pdf", live.SUFFIX):
            if self.video:
                self.load_pdf(path)
        else:
            (self.open_project if kind == ".json" else self.load)(path)

    def choose_video(self):
        f = filedialog.askopenfilename(title="Choose your race video", filetypes=VIDEOS)
        if f:
            self.load(f)

    def load(self, path, file=None):
        """Show a video with its project: the given one, or the last one used with it."""
        try:
            self.player.open(path)
        except ValueError as e:
            messagebox.showerror("Video", f"{path}\n{e}")
            return False
        self.loading = True
        self.video = Path(path)
        self.file = Path(file) if file else L.current(path)
        d = L.load(self.file)
        self._clear()
        self.pdf, self.drivers, self.driver = d.get("pdf", ""), d.get("drivers", []), d.get("driver")
        self.laps, self.passages, self.linked = d.get("laps", []), d.get("passages", []), d.get("linked", True)
        self.guesses, self.guess = d.get("guesses", []), d.get("guess", 0)
        out = d.get("output")
        self.output = (Path(out) if out and Path(out).parent.is_dir()
                       else self.video.with_name(f"{self.video.stem}_laptimes_4K.mov"))
        look = d.get("look", {})
        if Path(look.get("font", "")).is_file():
            self.font_path = look["font"]
            self.v_font.set(self._font_name())
        for name, var in (("f1_look", self.v_f1), ("corner", self.v_corner), ("scale", self.v_scale),
                          ("banner", self.v_banner), ("size", self.v_size), ("format", self.v_fmt)):
            if name in look:
                var.set(look[name])
        self.loading = False
        self._fill_edit()
        self.refresh()
        self.status("Your earlier work on this race is loaded." if self.laps
                    else "Now choose the PDF with the lap times.")
        return True

    def choose_project(self):
        f = filedialog.askopenfilename(title="Open a project", filetypes=PROJECTS,
                                       initialdir=self.file.parent if self.file else L.FOLDER)
        if f:
            self.open_project(f)

    def open_project(self, path):
        path = Path(path)
        try:
            d = L.read(path)
        except (OSError, ValueError) as e:
            messagebox.showerror("Project", f"{path.name} cannot be opened.\n{e}")
            return
        video = Path(d["video"])
        if not video.is_file():
            video = path.with_name(video.name)      # moved together with the project
        if not video.is_file():
            messagebox.showinfo("Project", f"The race video {video.name} is not where it was. "
                                           "Please show where it is now.")
            f = filedialog.askopenfilename(title=f"Find {video.name}", filetypes=VIDEOS)
            if not f:
                return
            video = Path(f)
        if self.load(video, path):
            length = d.get("duration")
            if length and abs(length - self.player.duration) > 0.5:
                messagebox.showwarning("Project", "This video is not as long as the one the project was made with. "
                                                  "Please check the start/finish line again.")
            self.save()
            self._remember()
            self.status(f"Opened {path.stem}. Changes are saved to it automatically.")

    def save_as(self):
        f = filedialog.asksaveasfilename(title="Save the project as", defaultextension=".json", filetypes=PROJECTS,
                                         initialdir=self.file.parent, initialfile=self.file.name)
        if not f:
            return
        try:
            L.save(f, self.data())
        except OSError as e:
            messagebox.showerror("Project", f"The project could not be saved:\n{e}")
            return
        self.file = Path(f)
        self._remember()
        self.refresh()
        self.status(f"Saved as {self.file.stem}. From now on, changes are saved to it automatically.")

    def _remember(self):
        try:
            L.use(self.video, self.file)
        except OSError:
            pass                                    # only a convenience, the project itself is safe

    # ---------- lap times ----------
    def choose_pdf(self):
        f = filedialog.askopenfilename(title="Choose the PDF with the lap times", filetypes=[("PDF", "*.pdf")])
        if f:
            self.load_pdf(f)

    def choose_recording(self):
        f = pick.choose(self, self.video, self.player.duration)
        if f:
            self.load_pdf(f)

    def load_pdf(self, path):
        if self.edited() and not messagebox.askyesno(
                "Lap times", "Loading a PDF replaces the lap times you corrected. Continue?"):
            return
        try:
            drivers = L.read_pdf(path)
        except (OSError, ValueError) as e:
            messagebox.showerror("Lap times", f"{Path(path).name}\n{e}")
            return
        self.pdf, self.drivers, self.driver, self.laps = str(path), drivers, None, []
        self._forget_line()
        known = L.known_driver(drivers)
        if known is not None:
            self.pick_driver(known)
        else:
            self._fill_edit()
            self.changed()
            self.status(f"{len(drivers)} drivers found. Choose your name.")

    def edited(self):
        return bool(self.laps) and (self.driver is None or self.laps != self.drivers[self.driver]["laps"])

    def pick_driver(self, i):
        if i == self.driver:
            return
        if self.edited() and not messagebox.askyesno(
                "Lap times", "Choosing another driver replaces the lap times you corrected. Continue?"):
            self.refresh()
            return
        self.driver, self.laps = i, list(self.drivers[i]["laps"])
        self._forget_line()
        L.remember_driver(self.drivers[i]["name"])
        self._fill_edit()
        self.changed()
        self.status("Check your times, then go to the Start/finish line tab.")

    def _forget_line(self):
        self.passages, self.linked, self.guesses, self.guess = [], True, [], 0

    def reset_laps(self):
        self.change_laps(list(self.drivers[self.driver]["laps"]))

    def add_lap(self):
        self.change_laps(self.laps + [self.laps[-1] if self.laps else 60.0])

    def remove_lap(self, i):
        self.change_laps(self.laps[:i] + self.laps[i + 1:])

    def change_laps(self, laps, refill=True):
        if self.linked and self.passages:
            self.passages = [round(self.passages[0] + s, 3) for s in L.starts(laps)] if laps else []
        self.laps = laps
        if refill:
            self._fill_edit()
        self.changed()

    def _fill_edit(self):
        for w in self.f_edit.winfo_children():
            w.destroy()
        self.entries, self.bad_entry = [], ""
        self.l_edit.configure(text="")
        for i, t in enumerate(self.laps):
            r, c = i % 12, i // 12 * 3
            ttk.Label(self.f_edit, text=f"Lap {i + 1}").grid(row=r, column=c, sticky="w", pady=3, padx=(0, 10))
            v = tk.StringVar(value=L.show(t))
            e = ttk.Entry(self.f_edit, textvariable=v, width=11, font=ui(12, mono=True))
            e.grid(row=r, column=c + 1)
            x = ttk.Button(self.f_edit, text="✕", width=2, style="Small.TButton", command=lambda i=i: self.remove_lap(i))
            x.grid(row=r, column=c + 2, padx=(6, 34))
            self.entries.append((v, e, x))
            v.trace_add("write", lambda *_: self._typed())

    def _typed(self):
        laps, self.bad_entry = [], ""
        for i, (v, e, _) in enumerate(self.entries, 1):
            try:
                laps.append(L.parse(v.get()))
                e.configure(style="TEntry")
            except ValueError as problem:
                e.configure(style="Bad.TEntry")
                self.bad_entry = self.bad_entry or f"Lap {i}: {problem}."
        self.l_edit.configure(text=self.bad_entry and self.bad_entry + " Until it is, the previous times are used.")
        if not self.bad_entry and laps != self.laps:
            self.change_laps(laps, refill=False)

    # ---------- the line ----------
    def find(self):
        if not self._may_replace("Find the line"):
            return
        video, laps = self.video, list(self.laps)

        def done(guesses):
            if not guesses:
                return "The line was not found. Go to it in the video and press The line is here."
            self.guesses, self.guess = guesses, 0
            self._place(guesses[0][0], 0)
            return "Now check it: See all passages side by side shows every lap at once."
        self._work("Looking for the start/finish line",
                   lambda report: line.find(video, laps, report, self.cancel.is_set), done)

    def _may_replace(self, title):
        return self.linked or not self.passages or messagebox.askyesno(
            title, "This replaces the passages you placed yourself. Continue?")

    def _place(self, t, k):
        """Put passage k at time t and all others at the official distance from it."""
        starts = L.starts(self.laps)
        self.passages = [round(t - starts[k] + s, 3) for s in starts]
        self.linked = True
        self.changed()
        self.player.seek(self.passages[k])

    def next_guess(self):
        if not self._may_replace("Next guess"):
            return
        self.guess = (self.guess + 1) % len(self.guesses)
        self._place(self.guesses[self.guess][0], 0)
        self.status(f"Guess {self.guess + 1} of {len(self.guesses)}. If none is right, go to the line in the video "
                    "and press The line is here.")

    def which_passage(self, t):
        """The passage that moment t must be, given that the whole race has to fit in the video."""
        starts = L.starts(self.laps)
        lo, hi = line.window(self.laps, self.player.duration)
        fits = [k for k, s in enumerate(starts) if lo - .5 <= t - s <= hi + .5]
        first = self.passages[0] if self.passages else (lo + hi) / 2
        return min(fits or range(len(starts)), key=lambda k: abs(t - starts[k] - first))

    def anchor(self):
        if not self._may_replace("Place all passages"):
            return
        k = self.which_passage(self.player.now)
        self._place(self.player.now, k)
        self.status(f"{'The start' if not k else f'The end of lap {k}'} is here. The other passages follow "
                    "from the official times.")

    def selected(self):
        sel = self.t_line.selection()
        return int(sel[0]) if sel else None

    def _hand(self, passages, message):
        self.passages, self.linked = sorted(passages), False
        self.changed()
        self.status(message)

    def add_passage(self):
        self._hand(self.passages + [round(self.player.now, 3)], f"Passage added at {clock(self.player.now)}.")

    def move_passage(self):
        i = self.selected()
        if i is None:
            self.status("Select a passage in the list first.")
            return
        self._hand(self.passages[:i] + [round(self.player.now, 3)] + self.passages[i + 1:],
                   f"Passage moved to {clock(self.player.now)}.")

    def delete_passage(self):
        i = self.selected()
        if i is None:
            self.status("Select a passage in the list first.")
            return
        self._hand(self.passages[:i] + self.passages[i + 1:], "Passage deleted.")

    def _pick(self, _=None):
        if self.quiet:
            self.quiet = False
            return
        i = self.selected()
        if i is not None:
            self.player.seek(self.passages[i])

    def next_passage(self):
        if self.passages:
            i = self.selected()
            i = 0 if i is None else min(i + 1, len(self.passages) - 1)
            self.t_line.selection_set(str(i))
            self.t_line.see(str(i))

    def sheet(self):
        """All passages at once: the line should be in the same place in every picture."""
        top = tk.Toplevel(self, bg=BG)
        top.title("Every passage of the line - click one to go there")
        top.photos = []
        for i, t in enumerate(self.passages):
            img = self.player.picture(t, 300) if 0 <= t < self.player.duration else None
            if img is None:
                continue
            photo = ImageTk.PhotoImage(img, master=top)
            n = len(top.photos)
            top.photos.append(photo)

            def go(_, i=i):
                if i < len(self.passages):
                    self.t_line.selection_set(str(i))
                    self.lift()
            w = tk.Label(top, image=photo, text=f"{'Start' if not i else f'End of lap {i}'}   {clock(t)}",
                         compound="top", bg=BG, fg=FG, font=ui(9), cursor="hand2")
            w.grid(row=n // 5, column=n % 5, padx=3, pady=3)
            w.bind("<Button-1>", go)
        return top

    # ---------- look and export ----------
    def _font_name(self):
        return next((n for n, f in self.fonts.items() if f == self.font_path), Path(self.font_path).stem)

    def font_file(self):
        f = filedialog.askopenfilename(filetypes=[("Fonts", "*.ttf *.otf")])
        if f:
            self.use_font(f)

    def use_font(self, path):
        old, self.font_path = self.font_path, path
        try:
            timer_art.panel(self.style(), timer_art.Timer([0, 61], [61.234]), 70, 80)
        except Exception:
            self.font_path = old
            messagebox.showerror("Font", "That font cannot draw the times. Keeping the previous one.")
        self.v_font.set(self._font_name())
        self.changed()

    def choose_output(self):
        f = filedialog.asksaveasfilename(
            title="Save the animation as", defaultextension=".mov", filetypes=[("QuickTime", "*.mov")],
            initialdir=self.output.parent, initialfile=self.output.name, confirmoverwrite=False)
        if f:
            self.output = Path(f)
            self.changed()

    def export(self):
        out, need = self.output, len(self.laps) + 1
        problem = ("Find the start/finish line first (tab 3)." if not self.passages else
                   f"Correct the times in tab 2 first.\n{self.bad_entry}" if self.bad_entry else
                   "Choose another name: that is your race video." if out.resolve() == self.video.resolve() else
                   f"This folder does not exist:\n{out.parent}" if not out.parent.is_dir() else "")
        if problem:
            messagebox.showerror("Export", problem)
            return
        if len(self.passages) != need and not messagebox.askyesno(
                "Export", f"There are {len(self.passages)} passages but {need} are needed for {len(self.laps)} laps, "
                          "so the wrong times may be shown. Export anyway?"):
            return
        if out.exists() and not messagebox.askyesno("Export", f"{out.name} already exists. Replace it?"):
            return
        seconds = self.player.duration
        args = (out, self.style(), self.timer(), seconds, overlay.export_rate(self.player.fps),
                overlay.SIZES[self.v_size.get()], self.v_fmt.get())

        def done(path):
            cap = cv2.VideoCapture(str(path))
            length = cap.get(cv2.CAP_PROP_FRAME_COUNT) / (cap.get(cv2.CAP_PROP_FPS) or 1)
            cap.release()
            if abs(length - seconds) > 0.1:
                raise RuntimeError("The exported file does not have the expected length.")
            return (f"Saved {path.name}: {int(length // 60)} min {int(length % 60):02d} s, "
                    f"{path.stat().st_size / 1e6:.0f} MB.")
        self._work("Exporting", lambda report: timer_art.export(
            *args, progress=report, cancelled=self.cancel.is_set), done)

    # ---------- background work ----------
    def _work(self, label, job, done):
        self.busy = True
        self.cancel.clear()
        self.status(label + "...")
        self.refresh()
        began = time.time()

        def report(p):
            left = (time.time() - began) / p * (1 - p) if p > 0.02 else 0
            self.jobs.put(("progress", p, f"{label}... {p:.0%}" + (
                f", about {int(left // 60)} min {int(left % 60):02d} s left" if left else "")))

        def run():
            try:
                self.jobs.put(("done", done, job(report)))
            except Exception as e:
                self.jobs.put(("error", f"{type(e).__name__}: {e}"))
        threading.Thread(target=run, daemon=True).start()

    def _poll(self):
        while not self.jobs.empty():
            kind, *rest = self.jobs.get()
            if kind == "progress":
                self.progress["value"] = rest[0]
                self.status(rest[1])
                continue
            self.busy = False
            self.progress["value"] = 0
            problem, message = rest[0] if kind == "error" else None, "Cancelled."
            if kind == "done" and rest[1] is not None:
                try:
                    message = rest[0](rest[1])
                except (RuntimeError, OSError) as e:
                    problem = str(e)
            self.status("Something went wrong." if problem else message)
            self.refresh()
            if problem:
                messagebox.showerror("Error", problem)
        self.after(80, self._poll)

    def _close(self):
        self.cancel.set()
        self.player.close()
        self.destroy()


def main(args):
    app = App()
    files = sorted(args, key=lambda f: f.lower().endswith(".pdf"))      # the video first
    if files:
        app.after(100, lambda: [app.open_path(f) for f in files])
    app.mainloop()


if __name__ == "__main__":
    main(sys.argv[1:])
