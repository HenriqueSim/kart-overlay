"""Detailed editor: review every overtake and change the look of the badge."""
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import cv2
from PIL import Image, ImageTk

from kartpos import overlay, project, tower
from kartpos.chart import Place
from kartpos.analyzer import Event, find_events, scan_video
from kartpos.system import fonts, ui

VIEW = (960, 540)
BG, PANEL, FG, MUTED = "#14141c", "#1f1f2b", "#f2f2f5", "#9a9aab"
COLORS = {1: "#00c85a", -1: "#ff3b30", 0: "#e0b000"}


def clock(t):
    return f"{int(t // 60)}:{t % 60:04.1f}"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Kart Position Editor")
        self.configure(bg=BG)
        self.cap = self.video = self.file = None
        self.fps, self.duration, self.now = 30.0, 0.0, 0.0
        self.events, self.race_start = [], 0.0
        self.penalty = True
        self.laps, self.sheet = [], None      # [(time, Place)] from the timing sheet
        self.playing = self.loading = False
        self.frame_image = self.scene = None
        self.jobs, self.cancel, self.busy = queue.Queue(), threading.Event(), False
        self.font_path = str(overlay.DEFAULT_FONT)
        self._style()
        self._build()
        self._keys()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(50, self._poll)

    # ---------- layout ----------
    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=FG, fieldbackground=PANEL,
                    bordercolor="#33334a", lightcolor=PANEL, darkcolor=PANEL, font=ui(10))
        s.configure("TButton", background="#2d2d3f", padding=(10, 6))
        s.map("TButton", background=[("active", "#3c3c55"), ("disabled", PANEL)],
              foreground=[("disabled", "#66667a")])
        s.configure("Go.TButton", background="#e10600", font=ui(10, True))
        s.map("Go.TButton", background=[("active", "#ff2a22"), ("disabled", PANEL)])
        s.configure("Muted.TLabel", foreground=MUTED)
        s.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG, rowheight=25)
        s.configure("Treeview.Heading", background="#2d2d3f", foreground=FG)
        s.map("Treeview", background=[("selected", "#3d3d5c")], foreground=[])
        for w in ("TSpinbox", "TCombobox"):
            s.configure(w, arrowcolor=FG, background="#2d2d3f", foreground=FG)
            s.map(w, fieldbackground=[("readonly", PANEL)], foreground=[("readonly", FG)])
        for w in ("Horizontal.TScale", "Vertical.TScrollbar", "Horizontal.TProgressbar"):
            s.configure(w, troughcolor=PANEL, background="#55557a")
        s.configure("Horizontal.TProgressbar", background="#e10600")
        s.map("TCheckbutton", background=[("active", BG)])
        self.option_add("*TCombobox*Listbox.background", PANEL)
        self.option_add("*TCombobox*Listbox.foreground", FG)

    def _build(self):
        top = ttk.Frame(self, padding=(12, 10))
        top.pack(fill="x")
        ttk.Button(top, text="1. Open video", command=self.open_dialog).pack(side="left")
        ttk.Label(top, text="   2. Starting position").pack(side="left")
        self.v_start = tk.StringVar(value="1")
        ttk.Spinbox(top, from_=1, to=99, width=4, textvariable=self.v_start).pack(side="left", padx=4)
        ttk.Label(top, text="of").pack(side="left")
        self.v_total = tk.StringVar(value="0")
        ttk.Spinbox(top, from_=0, to=99, width=4, textvariable=self.v_total).pack(side="left", padx=4)
        ttk.Label(top, text="karts (0 = hide)", style="Muted.TLabel").pack(side="left")
        self.b_start = ttk.Button(top, text="Race starts here", command=self.mark_start)
        self.b_start.pack(side="left", padx=(12, 4))
        self.b_analyze = ttk.Button(top, text="3. Find overtakes", style="Go.TButton", command=self.analyze)
        self.b_analyze.pack(side="left", padx=4)
        self.b_export = ttk.Button(top, text="5. Export overlay", style="Go.TButton", command=self.export)
        self.b_export.pack(side="right")

        mid = ttk.Frame(self, padding=(12, 0))
        mid.pack(fill="both", expand=True)
        left = ttk.Frame(mid)
        left.pack(side="left", anchor="n")
        self.view = tk.Canvas(left, width=VIEW[0], height=VIEW[1], bg="black", highlightthickness=0)
        self.view.pack()
        self.view.create_text(VIEW[0] // 2, VIEW[1] // 2, fill=MUTED, font=ui(14),
                              text="Open a race video to begin", tags="hint")
        self.bar = tk.Canvas(left, width=VIEW[0], height=46, bg=PANEL, highlightthickness=0)
        self.bar.pack(pady=(6, 4))
        self.bar.bind("<Button-1>", self._bar_seek)
        self.bar.bind("<B1-Motion>", self._bar_seek)
        ctl = ttk.Frame(left)
        ctl.pack(fill="x")
        self.b_play = ttk.Button(ctl, text="Play", width=7, command=self.toggle_play)
        self.b_play.pack(side="left")
        self.v_speed = tk.StringVar(value="1x")
        ttk.Combobox(ctl, values=["0.5x", "1x", "2x", "4x"], width=5, state="readonly",
                     textvariable=self.v_speed).pack(side="left", padx=6)
        self.l_time = ttk.Label(ctl, text="0:00.0")
        self.l_time.pack(side="left", padx=6)
        ttk.Button(ctl, text="▼ I was overtaken", command=lambda: self.add(-1)).pack(side="right")
        ttk.Button(ctl, text="▲ I overtook", command=lambda: self.add(1)).pack(side="right", padx=6)

        right = ttk.Frame(mid, padding=(12, 0, 0, 0))
        right.pack(side="left", fill="both", expand=True)
        ttk.Label(right, text="4. Check the overtakes", font=ui(12, True)).pack(anchor="w")
        box = ttk.Frame(right)
        box.pack(fill="both", expand=True, pady=4)
        self.tree = ttk.Treeview(box, columns=("t", "what", "pos", "sure"), show="headings", height=13)
        for c, text, w in (("t", "Time", 66), ("what", "What happened", 160), ("pos", "Position", 66), ("sure", "Signal", 66)):
            self.tree.heading(c, text=text)
            self.tree.column(c, width=w, anchor="w")
        scroll = ttk.Scrollbar(box, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        for d, c in COLORS.items():
            self.tree.tag_configure(str(d), foreground=c)
        self.tree.tag_configure("off", foreground="#66667a")
        self.tree.tag_configure("lapgood", background="#2a2a3a", foreground="#00c85a")
        self.tree.tag_configure("lapclose", background="#2a2a3a", foreground="#e0b000")
        self.tree.tag_configure("lapbad", background="#3a2028", foreground="#ff7a70")
        self.tree.bind("<<TreeviewSelect>>", self._pick)
        row = ttk.Frame(right)
        row.pack(fill="x")
        for text, d in (("▲ Gain", 1), ("▼ Loss", -1), ("No change", None)):
            ttk.Button(row, text=text, command=lambda d=d: self.set_event(d)).pack(side="left", padx=(0, 4))
        ttk.Button(row, text="Delete", command=self.delete).pack(side="left")
        self.v_checks = tk.BooleanVar(value=True)
        ttk.Checkbutton(right, text="Show side-by-side moments to check", variable=self.v_checks,
                        command=self.refresh).pack(anchor="w", pady=(6, 8))

        look = ttk.Frame(right)
        look.pack(fill="x")
        look.columnconfigure(1, weight=1)
        self.fonts = fonts()
        self.v_font = tk.StringVar(value="Bahnschrift (F1 style)")
        self.v_corner = tk.StringVar(value=overlay.CORNERS[0])
        self.v_size = tk.StringVar(value=list(overlay.SIZES)[0])
        self.v_fmt = tk.StringVar(value=list(overlay.FORMATS)[0])
        self.v_scale = tk.DoubleVar(value=1.0)
        self.v_f1 = tk.BooleanVar(value=True)
        self.v_names = tk.BooleanVar(value=False)
        self.v_full = tk.BooleanVar(value=False)

        def line(r, label, var, values):
            ttk.Label(look, text=label).grid(row=r, column=0, sticky="w", pady=2)
            c = ttk.Combobox(look, textvariable=var, values=values, state="readonly")
            c.grid(row=r, column=1, sticky="ew", padx=(8, 0))
            return c
        line(0, "Font", self.v_font, list(self.fonts)).bind("<<ComboboxSelected>>", self._font_chosen)
        ttk.Button(look, text="Font file...", command=self.font_file).grid(row=0, column=2, padx=(6, 0))
        ttk.Checkbutton(look, text="F1 look (wide, slanted letters)", variable=self.v_f1,
                        command=self.redraw).grid(row=1, column=1, columnspan=2, sticky="w", padx=8)
        line(2, "Corner", self.v_corner, overlay.CORNERS).bind("<<ComboboxSelected>>", lambda e: self.redraw())
        ttk.Label(look, text="Badge size").grid(row=3, column=0, sticky="w")
        ttk.Scale(look, from_=0.5, to=2.5, variable=self.v_scale,
                  command=lambda _: self.redraw()).grid(row=3, column=1, columnspan=2, sticky="ew", padx=(8, 0))
        line(4, "Resolution", self.v_size, list(overlay.SIZES))
        line(5, "Format", self.v_fmt, list(overlay.FORMATS))
        ttk.Checkbutton(look, text="Full frame rate animation (bigger file)",
                        variable=self.v_full).grid(row=6, column=1, columnspan=2, sticky="w", padx=8)

        self.c_names = ttk.Checkbutton(look, text="Show the names around me", variable=self.v_names,
                                       command=self.refresh, state="disabled")
        self.c_names.grid(row=7, column=1, columnspan=2, sticky="w", padx=8)

        foot = ttk.Frame(self, padding=(12, 8))
        foot.pack(fill="x")
        self.progress = ttk.Progressbar(foot, length=260, maximum=1.0)
        self.progress.pack(side="left")
        self.b_cancel = ttk.Button(foot, text="Cancel", command=self.cancel.set, state="disabled")
        self.b_cancel.pack(side="left", padx=8)
        self.l_status = ttk.Label(foot, style="Muted.TLabel",
                                  text="Keys: Space play   ← → 1 s   Shift+← → 5 s   ↑ I overtook   ↓ I was overtaken   N next")
        self.l_status.pack(side="left")
        for v in (self.v_start, self.v_total):
            v.trace_add("write", lambda *_: self.refresh())

    def _keys(self):
        def bind(key, fn):
            def run(event):
                if isinstance(event.widget, (ttk.Spinbox, ttk.Combobox)):
                    return None
                fn()
                return "break"
            self.bind_all(key, run)
        # buttons and the list would otherwise swallow space / arrows
        for cls, keys in (("TButton", ["<space>"]), ("Treeview", ["<Up>", "<Down>", "<Left>", "<Right>", "<space>"])):
            for k in keys:
                self.unbind_class(cls, k)
        bind("<space>", self.toggle_play)
        bind("<Left>", lambda: self.seek(self.now - 1))
        bind("<Right>", lambda: self.seek(self.now + 1))
        bind("<Shift-Left>", lambda: self.seek(self.now - 5))
        bind("<Shift-Right>", lambda: self.seek(self.now + 5))
        bind("<Up>", lambda: self.add(1))
        bind("<Down>", lambda: self.add(-1))
        bind("<Delete>", self.delete)
        bind("n", self.next_event)

    # ---------- fonts and style ----------
    def _font_chosen(self, _=None):
        self._use_font(self.fonts[self.v_font.get()])

    def font_file(self):
        f = filedialog.askopenfilename(filetypes=[("Fonts", "*.ttf *.otf")])
        if f:
            self.v_font.set(Path(f).stem)
            self._use_font(f)

    def _use_font(self, path):
        old, self.font_path = self.font_path, path
        try:
            overlay.badge(self.style(), 12, unit=80)
        except Exception:
            self.font_path = old
            messagebox.showerror("Font", "That font cannot draw the position numbers. Keeping the previous one.")
            return
        self.redraw()

    def number(self, var, default):
        try:
            return max(0, int(var.get()))
        except (ValueError, tk.TclError):
            return default

    def style(self):
        return overlay.Style(font=self.font_path, f1_look=self.v_f1.get(), corner=self.v_corner.get(),
                             scale=float(self.v_scale.get()), total=self.number(self.v_total, 0))

    def timeline(self):
        live = [e for e in self.events if e.time >= self.race_start]
        return overlay.positions(max(1, self.number(self.v_start, 1)), live, self.number(self.v_total, 0))

    # ---------- video ----------
    def open_dialog(self):
        if self.busy:
            return
        f = filedialog.askopenfilename(filetypes=[("Video", "*.mp4 *.mov *.mkv *.avi *.m4v *.webm"), ("All", "*.*")])
        if f:
            self.load(f)

    def load(self, path, file=None, at=0.0):
        cap = cv2.VideoCapture(str(path))
        ok, first = cap.read()
        if not ok:
            messagebox.showerror("Video", f"Cannot read this video:\n{path}")
            return
        self.save()
        if self.cap:
            self.cap.release()
        self.cap, self.video, self.playing = cap, Path(path), False
        self.file = Path(file) if file else project.current(path)
        self.fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        self.duration = cap.get(cv2.CAP_PROP_FRAME_COUNT) / self.fps
        self.events, self.race_start, self.now = [], 0.0, 0.0
        self.loading = True
        d = project.load(self.file)
        self.sheet = d.get("sheet") or {}
        places = (self.sheet.get("chart") or {}).get("places", [])
        self.laps = [(t, Place(*p)) for t, p in zip(self.sheet.get("passages", []), places)]
        self.penalty = d.get("penalty", True)
        self.v_names.set(bool(d.get("names")) and bool(self.laps))
        self.c_names.configure(state="normal" if self.laps else "disabled")
        if d:
            self.events = d["events"]
            self.race_start = d.get("race_start", 0.0)
            self.v_start.set(str(d.get("start", 1)))
            self.v_total.set(str(d.get("total", 0)))
            look = d.get("look", {})
            if Path(look.get("font", "")).is_file():
                self.font_path = look["font"]
                names = [n for n, p in self.fonts.items() if p == self.font_path]
                self.v_font.set(names[0] if names else Path(self.font_path).stem)
            self.v_f1.set(look.get("f1_look", True))
            self.v_corner.set(look.get("corner", overlay.CORNERS[0]))
            self.v_scale.set(look.get("scale", 1.0))
        self.loading = False
        self.title(f"Kart Position Editor - {self.file.stem}")
        self.view.delete("hint")
        self._show(first)
        self.refresh()
        if float(at):
            self.seek(float(at))
        self.status(f"{self.video.name}   {clock(self.duration)}   {self.fps:.2f} fps")

    def save(self):
        if not self.video or self.loading:
            return
        st = self.style()
        try:
            project.save(self.file, video=str(self.video), start=max(1, self.number(self.v_start, 1)), total=st.total,
                         race_start=self.race_start, events=self.events, names=self.v_names.get(),
                         look={"font": st.font, "f1_look": st.f1_look,
                               "corner": st.corner, "scale": st.scale})
        except OSError as e:
            self.status(f"Could not save your changes: {e}")

    def seek(self, t):
        if not self.cap:
            return
        self.now = min(max(0.0, t), max(0.0, self.duration - 1 / self.fps))
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, round(self.now * self.fps))
        ok, f = self.cap.read()
        if ok:
            self._show(f)
        self.clock0 = (time.perf_counter(), self.now)

    def toggle_play(self):
        if not self.cap:
            return
        self.playing = not self.playing
        self.b_play.configure(text="Pause" if self.playing else "Play")
        if self.playing:
            self.clock0 = (time.perf_counter(), self.now)
            self._tick()

    def _tick(self):
        if not self.playing:
            return
        wall, base = self.clock0
        target = base + (time.perf_counter() - wall) * float(self.v_speed.get()[:-1])
        if target >= self.duration:
            self.toggle_play()
            return
        behind = round((target - self.now) * self.fps)
        if behind > 60:                      # too slow to decode everything: jump
            self.seek(target)
        elif behind > 0:
            for _ in range(behind):
                self.cap.grab()
            ok, f = self.cap.retrieve()
            self.now += behind / self.fps
            if ok:
                self._show(f)
        self.after(12, self._tick)

    def _show(self, bgr):
        h, w = bgr.shape[:2]
        r = min(VIEW[0] / w, VIEW[1] / h)
        small = cv2.resize(bgr, (round(w * r), round(h * r)), interpolation=cv2.INTER_AREA)
        self.frame_image = Image.fromarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB))
        self.redraw()

    def redraw(self):
        if self.frame_image is None:
            return
        img = self.frame_image.copy()
        style = self.style()
        if self.scene:
            b = self.scene.picture(style, *self.scene.index_at(self.now), overlay.unit_for(style, img.size), img.size)
        else:
            pos, prev, age = overlay.state_at(self.timeline(), self.now)
            b = overlay.badge(style, pos, prev, age, overlay.unit_for(style, img.size))
        img.paste(b, overlay.place(style, img.size, b.size), b)
        self.photo = ImageTk.PhotoImage(img)
        self.view.delete("all")
        self.view.create_image(VIEW[0] // 2, VIEW[1] // 2, image=self.photo)
        self.l_time.configure(text=f"{clock(self.now)} / {clock(self.duration)}")
        self.bar.delete("now")
        x = self.now / max(self.duration, .01) * VIEW[0]
        self.bar.create_line(x, 0, x, 46, fill="white", width=2, tags="now")

    def _bar_seek(self, e):
        self.seek(e.x / VIEW[0] * self.duration)

    # ---------- events ----------
    def shown(self):
        return [(i, e) for i, e in enumerate(self.events)
                if e.time >= self.race_start and (e.delta or self.v_checks.get())]

    def refresh(self):
        self.events.sort(key=lambda e: e.time)
        keep = self.selected()
        tl = self.timeline()
        self.scene = tower.from_sheet(self.sheet, tl, self.v_names.get(), self.penalty)
        self.tree.delete(*self.tree.get_children())
        self.bar.delete("all")
        k = VIEW[0] / max(self.duration, .01)
        self.bar.create_rectangle(0, 0, self.race_start * k, 46, fill="#101016", width=0)
        ends = [(t, n) for n, (t, *_) in enumerate(self.laps)]
        for i, e in self.shown():
            while ends and ends[0][0] < e.time:
                self._lap_row(tl, ends.pop(0)[1])
            what = {1: "▲ You overtook", -1: "▼ You were overtaken", 0: "Side by side, check"}[e.delta]
            sure = "yours" if e.source == "manual" else "fitted" if e.source == "fitted" else "?" if not e.delta else (
                "strong" if e.confidence >= 0.75 else "medium" if e.confidence >= 0.5 else "weak")
            self.tree.insert("", "end", iid=str(i), tags=(str(e.delta),), values=(
                clock(e.time), what, f"P{overlay.state_at(tl, e.time)[0]}" if e.delta else "", sure))
            x, tall = e.time * k, 4 if e.delta else 30
            self.bar.create_line(x, tall, x, 42, fill=COLORS[e.delta], width=3 if e.delta else 2)
        for _, n in ends:
            self._lap_row(tl, n)
        for t, *_ in self.laps:
            self.bar.create_line(t * k, 0, t * k, 46, fill="#8a8aff", dash=(2, 2))
        if keep is not None and keep in self.events and self.tree.exists(str(self.events.index(keep))):
            self.quiet = True
            self.tree.selection_set(str(self.events.index(keep)))
        self.save()
        self.redraw()

    def _lap_row(self, tl, n):
        """A line in the list for a passage of the finish line, with the position from the sheet."""
        t, p = self.laps[n]
        mine = overlay.state_at(tl, t)[0]
        verdict = p.judge(mine)
        self.tree.insert("", "end", iid=f"lap{n}", tags=("lap" + verdict,), values=(
            clock(t), f"{f'End of lap {n}' if n else 'Start line'}: PDF P{p.low if p.low == p.high else f'{p.low}-{p.high}'}",
            f"P{mine}", {"good": "ok", "close": "1 off", "bad": "differs"}[verdict]))

    def selected(self):
        sel = self.tree.selection()
        return self.events[int(sel[0])] if sel and sel[0].isdigit() and int(sel[0]) < len(self.events) else None

    def _pick(self, _=None):
        if getattr(self, "quiet", False):
            self.quiet = False
            return
        e, sel = self.selected(), self.tree.selection()
        if e:
            self.seek(e.time - 2.5)         # start a little before, to see it happen
        elif sel and sel[0].startswith("lap"):
            self.seek(self.laps[int(sel[0][3:])][0])

    def add(self, delta):
        if not self.cap:
            return
        self.events.append(Event(round(self.now, 2), delta, 1.0, source="manual"))
        if self.now < self.race_start:
            self.status("Note: this is before the race start mark, so it is not counted.")
        self.refresh()

    def set_event(self, delta):
        e = self.selected()
        if not e:
            self.status("Select a line in the list first.")
            return
        if delta is None:
            self.delete()
            return
        e.delta, e.source, e.confidence = delta, "manual", 1.0
        self.refresh()

    def delete(self):
        e = self.selected()
        if not e:
            return
        i = self.events.index(e)
        self.tree.selection_remove(*self.tree.selection())
        del self.events[i]
        self.refresh()

    def next_event(self):
        ids = [i for i in self.tree.get_children() if i.isdigit()]
        if not ids:
            return
        sel = self.tree.selection()
        if sel and sel[0] not in ids:                   # on a lap line: continue from there
            everything = self.tree.get_children()
            after = [x for x in everything[everything.index(sel[0]):] if x in ids]
            i = ids.index(after[0]) if after else len(ids)
        else:
            i = ids.index(sel[0]) + 1 if sel else 0
        if i < len(ids):
            self.tree.selection_set(ids[i])
            self.tree.see(ids[i])

    def mark_start(self):
        if self.cap:
            self.race_start = round(self.now, 2)
            self.refresh()
            self.status(f"Race start set to {clock(self.race_start)}. Anything earlier is ignored.")

    # ---------- background work ----------
    def status(self, text):
        self.l_status.configure(text=text)

    def _work(self, label, job, done):
        self.busy = True
        self.cancel.clear()
        self.status(label)
        self.b_cancel.configure(state="normal")
        for b in (self.b_analyze, self.b_export):
            b.configure(state="disabled")
        began = time.time()

        def report(p):
            left = (time.time() - began) / p * (1 - p) if p > 0.02 else 0
            self.jobs.put(("progress", p, f"{label}  {p:.0%}" + (f", about {clock(left)[:-2]} left" if left else "")))

        def run():
            try:
                self.jobs.put(("done", done, job(report)))
            except Exception as e:
                self.jobs.put(("error", f"{type(e).__name__}: {e}"))
        threading.Thread(target=run, daemon=True).start()

    def _poll(self):
        try:
            while True:
                kind, *data = self.jobs.get_nowait()
                if kind == "progress":
                    self.progress["value"] = data[0]
                    self.status(data[1])
                    continue
                self.busy = False
                self.progress["value"] = 0
                self.b_cancel.configure(state="disabled")
                for b in (self.b_analyze, self.b_export):
                    b.configure(state="normal")
                if kind == "error":
                    self.status("Something went wrong.")
                    messagebox.showerror("Error", data[0])
                elif data[1] is None:
                    self.status("Cancelled.")
                else:
                    data[0](data[1])
        except queue.Empty:
            pass
        self.after(80, self._poll)

    def analyze(self):
        if not self.cap or self.busy:
            return
        if project.load(self.file).get("analyzed") and not messagebox.askyesno("Find overtakes again", project.AGAIN):
            return
        video = str(self.video)

        def job(report):
            from kartpos.detector import Detector
            samples = scan_video(video, Detector(), report, self.cancel.is_set)
            return None if samples is None else find_events(samples)

        def done(events):
            self.events = [e for e in self.events if e.source == "manual"] + [  # keep the user's own
                e for e in events if not any(m.source == "manual" and abs(m.time - e.time) < 1.5
                                             for m in self.events)]
            project.save(self.file, video=str(self.video), analyzed=True)
            self.refresh()
            found = [e for e in events if e.delta and e.time >= self.race_start]
            self.status(f"Found {len(found)} likely changes. Press N to step through the list and check them.")
        self._work("Looking for overtakes", job, done)

    def export(self):
        if not self.cap or self.busy:
            return
        size = overlay.SIZES[self.v_size.get()]
        out = filedialog.asksaveasfilename(
            defaultextension=".mov", filetypes=[("QuickTime", "*.mov")], initialdir=self.video.parent,
            initialfile=f"{self.video.stem}_position_{'4K' if size[0] > 2000 else '1080p'}.mov")
        if not out:
            return
        if Path(out).resolve() == self.video.resolve():
            messagebox.showerror("Export", "Choose another name: that is your race video.")
            return
        args = (out, self.style(), self.timeline(), self.duration,
                overlay.export_rate(self.fps, self.v_full.get()), size, self.v_fmt.get())
        scene = self.scene

        def done(path):
            self.status(f"Saved {path}  ({path.stat().st_size / 1e6:.0f} MB)")
        self._work("Exporting", lambda rep: overlay.export(*args, rep, self.cancel.is_set, scene), done)

    def _close(self):
        self.cancel.set()
        self.save()
        self.destroy()


def main(args):
    app = App()
    if args:
        app.after(100, lambda: app.load(*args[:3]))
    app.mainloop()


if __name__ == "__main__":
    import sys
    main(sys.argv[1:])
