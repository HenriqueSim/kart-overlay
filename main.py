"""Kart Overlay - the start window. Also opens each window of the installed app.

    main.py                      start window
    main.py position [file]      Position app
    main.py laptimer [files]     Lap Timer app
    main.py recorder [page]      Live timing recorder
    main.py editor video project time
    main.py selftest report.txt  checks that everything in the installed app works
"""
import sys
import tkinter as tk
import traceback
from tkinter import messagebox

from PIL import Image, ImageTk

from kartpos.system import CODE, fit_screen, start, ui

BG, PANEL, OVER, FG, MUTED, RED = "#14141c", "#1f1f2b", "#2d2d3f", "#f2f2f5", "#9a9aab", "#e10600"
WINDOWS = [("position", "Position", "Shows your position in the race. It finds the overtakes in your video."),
           ("laptimer", "Lap Timer", "Shows your lap times, with a banner for your best lap."),
           ("recorder", "Record live timing", "Saves the circuit's live timing, for races without the PDFs.")]


class Start(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Kart Overlay")
        self.configure(bg=BG, padx=28, pady=24)
        self.resizable(False, False)
        tk.Label(self, text="What do you want to add to your video?", bg=BG, fg=FG, font=ui(15, True)).pack(anchor="w")
        for window, name, about in WINDOWS:
            self._choice(window, name, about)
        version = CODE / "version.txt"
        self.note = tk.Label(self, text=version.read_text().strip() if version.is_file() else "", bg=BG, fg=MUTED, font=ui(9))
        self.note.pack(anchor="w", pady=(14, 0))

    def _choice(self, window, name, about):
        box = tk.Frame(self, bg=PANEL, cursor="hand2", highlightthickness=2, highlightbackground=PANEL,
                       highlightcolor=RED, takefocus=True)
        box.pack(fill="x", pady=(14, 0))
        tk.Frame(box, bg=RED, width=6).pack(side="left", fill="y")
        texts = tk.Frame(box, bg=PANEL, padx=18, pady=14)
        texts.pack(side="left", fill="both")
        labels = [tk.Label(texts, text=name, bg=PANEL, fg=FG, font=ui(14, True), anchor="w"),
                  tk.Label(texts, text=about, bg=PANEL, fg=MUTED, font=ui(11), anchor="w")]
        for w in labels:
            w.pack(anchor="w")

        def paint(color):
            for w in (box, texts, *labels):
                w.configure(bg=color)

        def go(_=None):
            start(window)
            self.note.configure(text=f"{name} is opening...")
            self.after(6000, lambda: self.note.configure(text=""))
        box.bind("<Enter>", lambda _: paint(OVER))
        box.bind("<Leave>", lambda _: paint(PANEL))
        for key in ("<Return>", "<space>"):
            box.bind(key, go)
        for w in (box, texts, *labels):
            w.bind("<Button-1>", go)


def main(args):
    window, *rest = args or [""]
    if window == "selftest":
        import selftest
        return selftest.main(rest[0] if rest else None)
    if window == "position":
        import app as module
    elif window == "laptimer":
        import laptimer as module
    elif window == "recorder":
        import recorder as module
    elif window == "editor":
        import editor as module
    else:
        Start().mainloop()
        return 0
    module.main(rest)
    return 0


def use_icon():
    """The app's icon on every window."""
    plain = tk.Tk.__init__

    def with_icon(self, *args, **kw):
        plain(self, *args, **kw)
        try:
            self.icon = ImageTk.PhotoImage(Image.open(CODE / "packaging" / "icon.png").resize((64, 64)), master=self)
            self.iconphoto(True, self.icon)
        except (OSError, tk.TclError):
            pass
    tk.Tk.__init__ = with_icon


if __name__ == "__main__":
    fit_screen()
    use_icon()
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception:           # an installed app has no console to show this
        if sys.argv[1:2] == ["selftest"]:
            raise
        messagebox.showerror("Kart Overlay", "Kart Overlay could not start.\n\n" + traceback.format_exc(limit=-3))
        sys.exit(1)
