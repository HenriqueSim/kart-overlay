"""Video preview with a timeline, used by the lap timer window."""
import time
import tkinter as tk
from tkinter import ttk

import cv2
from PIL import Image, ImageTk

PANEL = "#1f1f2b"


def clock(t):
    return f"{int(t // 60)}:{t % 60:05.2f}"


class Player(ttk.Frame):
    """`paint(image, t)` draws the overlay; `marks()` gives [(time, color)] for the timeline."""

    def __init__(self, parent, paint, marks, size=(880, 495)):
        super().__init__(parent)
        self.paint, self.marks, self.size = paint, marks, size
        self.cap = self.frame = None
        self.fps, self.duration, self.now, self.playing = 30.0, 0.0, 0.0, False
        self.clock0 = (0.0, 0.0)
        self.view = tk.Canvas(self, width=size[0], height=size[1], bg="black", highlightthickness=0)
        self.view.pack()
        self.bar = tk.Canvas(self, width=size[0], height=36, bg=PANEL, highlightthickness=0)
        self.bar.pack(pady=(6, 4))
        for e in ("<Button-1>", "<B1-Motion>"):
            self.bar.bind(e, lambda e: self.seek(e.x / self.size[0] * self.duration))
        row = ttk.Frame(self)
        row.pack(fill="x")
        self.b_play = ttk.Button(row, text="Play", width=7, command=self.toggle)
        self.b_play.pack(side="left")
        ttk.Button(row, text="◀ frame", command=lambda: self.step(-1)).pack(side="left", padx=(6, 0))
        ttk.Button(row, text="frame ▶", command=lambda: self.step(1)).pack(side="left", padx=6)
        self.v_speed = tk.StringVar(value="1x")
        ttk.Combobox(row, values=["0.25x", "0.5x", "1x", "2x", "4x"], width=6, state="readonly",
                     textvariable=self.v_speed).pack(side="left")
        self.v_speed.trace_add("write", lambda *_: self._restart())
        self.label = ttk.Label(row, text="")
        self.label.pack(side="left", padx=10)

    def open(self, path):
        cap = cv2.VideoCapture(str(path))
        ok, frame = cap.read()
        if not ok:
            raise ValueError("This video cannot be read.")
        self.close()
        self.cap, self.now = cap, 0.0
        self.fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        self.duration = cap.get(cv2.CAP_PROP_FRAME_COUNT) / self.fps
        self._show(frame)

    def close(self):
        if self.playing:
            self.toggle()
        if self.cap:
            self.cap.release()
            self.cap = None

    def _restart(self):
        self.clock0 = (time.perf_counter(), self.now)

    def _jump(self, t):
        n = min(max(0, round(t * self.fps)), max(0, round(self.duration * self.fps) - 1))
        self.now = n / self.fps
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, n)
        ok, frame = self.cap.read()
        if ok:
            self._show(frame)

    def seek(self, t):
        if self.cap:
            self._jump(t)
            self._restart()

    def step(self, frames):
        if self.playing:
            self.toggle()
        self.seek(self.now + frames / self.fps)

    def toggle(self):
        if not self.cap:
            return
        self.playing = not self.playing
        self.b_play.configure(text="Pause" if self.playing else "Play")
        if self.playing:
            self._restart()
            self._tick()

    def _tick(self):
        if not self.playing:
            return
        wall, base = self.clock0
        target = base + (time.perf_counter() - wall) * float(self.v_speed.get()[:-1])
        if target >= self.duration:
            self.toggle()
            return
        behind = round((target - self.now) * self.fps)
        if behind > 60:                      # too slow to decode everything: jump
            self._jump(target)
        elif behind > 0:
            for _ in range(behind):
                self.cap.grab()
            ok, frame = self.cap.retrieve()
            self.now += behind / self.fps
            if ok:
                self._show(frame)
        self.after(12, self._tick)

    def picture(self, t, width):
        """A small picture of moment t, without moving the player."""
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, round(t * self.fps))
        ok, frame = self.cap.read()
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, round(self.now * self.fps) + 1)
        return self._fit(frame, (width, width)) if ok else None

    @staticmethod
    def _fit(bgr, box):
        h, w = bgr.shape[:2]
        r = min(box[0] / w, box[1] / h)
        small = cv2.resize(bgr, (round(w * r), round(h * r)), interpolation=cv2.INTER_AREA)
        return Image.fromarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB))

    def _show(self, bgr):
        self.frame = self._fit(bgr, self.size)
        self.redraw()

    def redraw(self):
        if self.frame is None:
            return
        img = self.frame.copy()
        self.paint(img, self.now)
        self.photo = ImageTk.PhotoImage(img, master=self)
        self.view.delete("all")
        self.view.create_image(self.size[0] // 2, self.size[1] // 2, image=self.photo)
        self.label.configure(text=f"{clock(self.now)} / {clock(self.duration)}")
        self.bar.delete("now")
        x = self.now / max(self.duration, .01) * self.size[0]
        self.bar.create_line(x, 0, x, 36, fill="white", width=2, tags="now")

    def redraw_marks(self):
        self.bar.delete("all")
        for t, color in self.marks():
            x = t / max(self.duration, .01) * self.size[0]
            self.bar.create_line(x, 5, x, 31, fill=color, width=3)
        self.redraw()
