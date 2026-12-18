"""A window to choose a live timing recording, with the one taken while the video was filmed first."""
import os
import re
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import ttk

from . import live


def filmed(video, seconds):
    """(start, end) of a video in computer time: from a name like DJI_20261213115702, else the file's date."""
    video = Path(video)
    m = re.search(r"(20\d\d)(\d\d)(\d\d)[_-]?(\d\d)(\d\d)(\d\d)", video.stem)
    if m:
        try:
            start = datetime(*map(int, m.groups())).timestamp()
            return start, start + seconds
        except ValueError:
            pass
    try:
        end = os.path.getmtime(video)        # cameras write the file until the end of the video
    except OSError:
        return None
    return end - seconds, end


def choose(parent, video=None, seconds=0.0):
    """The chosen recording's path, or None."""
    found = live.recordings()
    if not found:
        from tkinter import messagebox
        messagebox.showinfo("Live timing", "There are no recordings yet. Record a race day with "
                                           "Record live timing, in the Kart Overlay start window.", parent=parent)
        return None
    when = filmed(video, seconds) if video else None

    def overlap(start, end):
        return when and min(end, when[1]) - max(start, when[0]) > 0

    top = tk.Toplevel(parent)
    top.title("Choose a recording")
    top.configure(bg=parent.cget("bg"), padx=18, pady=16)
    top.transient(parent)
    ttk.Label(top, text="Which session was your race?").pack(anchor="w")
    box = ttk.Frame(top)
    box.pack(fill="both", pady=10)
    tree = ttk.Treeview(box, columns=("day", "time", "what", "karts", "laps", "match"), show="headings", height=12)
    for c, text, w in (("day", "Day", 100), ("time", "Time", 110), ("what", "Session", 200), ("karts", "Karts", 60),
                       ("laps", "Laps", 60), ("match", "", 150)):
        tree.heading(c, text=text, anchor="w")
        tree.column(c, width=w, anchor="w")
    scroll = ttk.Scrollbar(box, command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    tree.pack(side="left", fill="both", expand=True)
    tree.tag_configure("match", foreground="#00c85a")
    first = None
    for i, (path, start, title, summary, end) in enumerate(found):
        a, b, match = datetime.fromtimestamp(start), datetime.fromtimestamp(end), overlap(start, end)
        tree.insert("", "end", iid=str(i), tags=("match",) if match else (), values=(
            a.strftime("%a %d %b"), f"{a:%H:%M} - {b:%H:%M}", title, summary["karts"], summary["laps"],
            "filmed at this time" if match else ""))
        if match and first is None:
            first = str(i)
    tree.selection_set(first or "0")
    tree.see(first or "0")
    chosen = []

    def done(_=None):
        if tree.selection():
            chosen.append(found[int(tree.selection()[0])][0])
        top.destroy()
    row = ttk.Frame(top)
    row.pack(fill="x")
    ttk.Button(row, text="Use this recording", command=done).pack(side="right")
    ttk.Button(row, text="Cancel", command=top.destroy).pack(side="right", padx=8)
    tree.bind("<Double-1>", done)
    top.bind("<Return>", done)
    top.bind("<Escape>", lambda _: top.destroy())
    top.grab_set()
    tree.focus_set()
    parent.wait_window(top)
    return chosen[0] if chosen else None
