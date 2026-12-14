"""The position badge together with what the timing sheets add to it.

Names: a bar with the drivers around me.  At every passage of the line the order comes
from the sheets; in between, each overtake swaps me with whoever is next to me.
Penalties: just after the finish the place changes to the official one, with a banner.
"""
from bisect import bisect_right

from PIL import Image, ImageDraw

from .overlay import DARK, FLASH, RED, ROLL, WHITE, _paste, _text, badge, place
from .timer_art import BANNER, notice

ROWS = 7
GREY, LIGHT, ORANGE = (165, 165, 178), (44, 44, 58), (235, 120, 0)
DECISION = 1.0     # s between the finish and the penalties


def short_name(name):
    """VERA VELOZ -> V. VELOZ"""
    words = name.upper().split()
    return f"{words[0][0]}. {words[-1]}" if len(words) > 1 else name.upper()


class Scene:
    def __init__(self, timeline, sheet, names=True, penalty=True):
        """`timeline` as from overlay.positions, `sheet` with passages and a checked chart."""
        drivers, passages, order = sheet["drivers"], sheet["passages"], sheet["chart"]["order"]
        official = sheet["chart"].get("official")
        self.names = [short_name(d["name"]) for d in drivers]
        self.me, self.show_names = sheet["driver"], names
        changes = sorted([(t, 1, p) for t, p in timeline[1:]]
                         + [(t, 0, k) for k, t in enumerate(passages) if t > 0 and k < len(order)])
        if official:
            changes = [c for c in changes if c[0] <= passages[-1]]      # the race is over
        # passages before the video begins still tell who was where
        before = [k for k, t in enumerate(passages) if t <= 0 and k < len(order)]
        spot = timeline[0][1]
        line = self._put(order[before[-1] if before else 0], spot)
        self.timeline = [(0.0, spot, self._rows(line))]         # (time, my place, rows)
        self.penalty, self.penalised = None, []
        for t, kind, value in changes:
            if kind:
                spot = value
                line = self._put(line, spot)
            else:
                line = self._put(order[value], spot)
            self._add(t, spot, self._rows(line))
        if penalty and official and official["penalties"] and official["rank"] != spot:
            self._add(passages[-1] + DECISION, official["rank"], self._rows(official["order"]))
            self.penalty, self.penalised = len(self.timeline) - 1, official["penalties"]

    def _add(self, t, spot, rows):
        if (spot, rows) == self.timeline[-1][1:]:
            return
        if t == self.timeline[-1][0]:
            self.timeline[-1] = (t, spot, rows)
        else:
            self.timeline.append((t, spot, rows))

    def _put(self, line, spot):
        line = [i for i in line if i != self.me]
        return line[:spot - 1] + [self.me] + line[spot - 1:]

    def _rows(self, line):
        """((place, driver), ...) around me"""
        if not self.show_names:
            return ()
        at = line.index(self.me)
        first = max(0, min(at - ROWS // 2, len(line) - ROWS))
        return tuple((n + 1, line[n]) for n in range(first, min(len(line), first + ROWS)))

    def index_at(self, t):
        """(index in the timeline, seconds since then)"""
        i = max(0, bisect_right([x[0] for x in self.timeline], t) - 1)
        return i, t - self.timeline[i][0] if i else 99.0

    def seconds(self, i):
        """How long state i keeps moving."""
        return BANNER if i == self.penalty else FLASH

    def picture(self, style, i, age, unit, size):
        """Badge, names and banner for a frame of `size`; as large as the frame with a banner."""
        _, spot, rows = self.timeline[i]
        before = self.timeline[i - 1] if i else None
        out = badge(style, spot, before[1] if before else None, age, unit)
        if self.show_names:
            out = self._with_names(style, out, rows, before[2] if before else rows, age, unit)
        if i != self.penalty or age >= BANNER:
            return out
        frame = Image.new("RGBA", size, (0, 0, 0, 0))
        frame.paste(out, place(style, size, out.size))
        if len(self.penalised) > 2:
            text = f"{len(self.penalised)} DRIVERS"
        else:
            text = "   ".join(f"{short_name(n)} +{s:g}s" for n, s in self.penalised)
        sign = notice(style, "PENALTY" if len(self.penalised) == 1 else "PENALTIES", ORANGE,
                      _text(text, style.font, round(unit * .20), style.f1_look), age, unit)
        # below the place of the lap timer's banner, so both fit
        frame.paste(sign, (max(0, (size[0] - sign.width) // 2), round(size[1] * .02 + unit * .56)))
        return frame

    def _with_names(self, style, top, rows, old, age, unit):
        bar = self._bar(style, rows, old, age, unit)
        gap = round(unit * .14)
        out = Image.new("RGBA", (max(top.width, bar.width), top.height + gap + bar.height), (0, 0, 0, 0))
        right = "right" in style.corner
        under = "Top" in style.corner
        for img, y in ((top, 0 if under else bar.height + gap), (bar, top.height + gap if under else 0)):
            out.paste(img, (out.width - img.width if right else 0, y))
        return out

    def _bar(self, style, rows, old, age, unit):
        font, f1 = style.font, style.f1_look
        h, pad, bar = round(unit * .34), round(unit * .10), round(unit * .06)
        number_w = _text("88", font, round(unit * .17), f1).width
        x = bar + pad + number_w + pad
        longest = max(_text(n, font, round(unit * .15), f1).width for n in self.names)
        w = x + min(longest, round(unit * 2.1)) + pad
        img = Image.new("RGBA", (w, h * ROWS), (0, 0, 0, 0))
        k = 1 - (1 - min(1.0, age / ROLL)) ** 3
        was = {driver: n for n, (_, driver) in enumerate(old)}
        moving = []
        for n, (spot, driver) in enumerate(rows):
            # whoever was outside the bar comes in from the nearest end
            start = was.get(driver, -1 if n < ROWS // 2 else ROWS)
            moving.append((driver == self.me, round((start + (n - start) * k) * h), spot, driver))
        for mine, y, spot, driver in sorted(moving):           # me last, on top
            row = Image.new("RGBA", (w, h), (WHITE if mine else DARK) + (255,))
            draw = ImageDraw.Draw(row)
            draw.rectangle((0, 0, bar - 1, h), fill=(RED if mine else LIGHT) + (255,))
            draw.line((0, h - 1, w, h - 1), fill=LIGHT + (255,))
            number = _text(str(spot), font, round(unit * .17), f1)
            name = _text(self.names[driver], font, round(unit * .15), f1)
            _paste(row, number, (bar + pad + (number_w - number.width) // 2, (h - number.height) // 2),
                   RED if mine else GREY)
            _paste(row, name, (x, (h - name.height) // 2), DARK if mine else WHITE)
            img.paste(row, (0, y))
        return img


def from_sheet(sheet, timeline, names, penalty):
    """The scene for a saved sheet, or None when the plain badge is enough."""
    chart = (sheet or {}).get("chart")
    if not chart or not (names or (penalty and chart.get("official"))):
        return None
    return Scene(timeline, sheet, names, penalty)
