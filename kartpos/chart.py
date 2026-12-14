"""My position at every passage of the line, worked out from everybody's lap times.

The sheet times each driver from their own first passage, so it does not say how far
apart they were at the start.

With the results sheet this is known (`exact`): the official gaps minus the penalties
are the real gaps at the finish, and taking the lap times off again, lap by lap, gives
everybody's moment at every passage back to the start.

Without it the start gaps are estimated (`solve`).  Few values make sense:

- my starting and finishing place are known, and the sheet is in finishing order
- a rolling start is a tight pack
- two karts cannot cross the line at the same spot and moment
- places are not swapped back and forth without reason

Many sets of start gaps that respect this are drawn at random (simulated annealing,
then sampling).  Where they agree on my position it is certain; otherwise the spread
says how unsure it is.
"""
from dataclasses import dataclass

import numpy as np

from .laps import starts

GRAIN = 0.03         # s, precision of the start gaps
WIDEST = 45.0        # s, largest start gap between two drivers
CHAINS = 48          # independent searches running side by side
STEPS = 5000
SPACING = 0.25       # s between two karts in the starting pack
TOUCH = 0.08         # s, two karts nose to tail; closer than this is nearly impossible
TOUCHING, SWAP, ORDER = 0.7, 0.4, 2.0      # cost of each oddity
START, FINISH, SHEET, SPREAD, CLUMP = 3.0, 5.0, 1.0, 5.0, 0.5


@dataclass
class Place:
    best: int
    low: int           # 90 % of the solutions lie between low and high
    high: int
    slack: int = 1     # the estimate itself can be one place off; 0 when the place is known

    def judge(self, place):
        """'good' inside the range, 'close' just outside, 'bad' further away"""
        away = max(self.low - place, place - self.high)
        return "good" if away <= 0 else "close" if away <= self.slack else "bad"


@dataclass
class Chart:
    places: list       # one Place per passage, the start included
    order: list        # per passage: driver numbers from first to last
    official: dict = None    # with the results: my rank, the order and the penalties that changed it


def _passages(drivers):
    """[driver, passage] seconds since each driver's own first passage; nan when never reached."""
    at = np.full((len(drivers), max(len(d["laps"]) for d in drivers) + 1), np.nan)
    for i, d in enumerate(drivers):
        at[i, :len(d["laps"]) + 1] = starts(d["laps"])
    return at


def exact(drivers, me, results):
    """Chart from the official gaps, or None when my own gap is not in the results."""
    rows = {(r["kart"], r["name"]): r for r in results["rows"]}
    rows = [rows.get((d["kart"], d["name"])) for d in drivers]
    n, laps = len(drivers), len(drivers[me]["laps"])
    if not rows[me] or rows[me]["gap"] is None or rows[me]["laps"] != laps:
        return None
    at = _passages(drivers)
    end = np.array([starts(d["laps"])[-1] for d in drivers])
    # moment of the finish on the track, with the winner's official time as zero
    finish = np.array([r["gap"] - r["penalty"] if r and r["gap"] is not None and r["laps"] == len(d["laps"])
                       else np.nan for r, d in zip(rows, drivers)])
    gaps = finish - end
    known = np.isfinite(gaps)
    # lapped or retired: somewhere in the starting pack, so count every possibility
    draws = np.repeat(gaps[None], 600, 0)
    rng = np.random.default_rng(1)
    for i in np.flatnonzero(~known):
        low, high = gaps[known].min() - 1, gaps[known].max() + 2
        flagged = np.nanmin(finish) - end[i]        # lapped drivers get the flag after the winner
        if low < flagged < high:
            low = flagged
        draws[:, i] = rng.uniform(low, high, len(draws))
    places, order = [], []
    for k in range(laps + 1):
        when = draws + at[None, :, k]
        rank = 1 + np.sum(when < when[:, [me]], 1)
        places.append(Place(round(float(np.median(rank))), int(rank.min()), int(rank.max()), 0))
        order.append(_around_me(np.median(when, 0), me, places[-1].best))
    ranked = sorted(range(n), key=lambda i: rows[i]["rank"] if rows[i] else 999)
    mine = rows[me]
    moved = [i for i in range(n) if i != me and rows[i] and rows[i]["penalty"]
             and finish[i] < finish[me] and rows[i]["rank"] > mine["rank"]]
    if mine["penalty"] and any(finish[i] > finish[me] and rows[i]["rank"] < mine["rank"] for i in range(n) if rows[i]):
        moved = [me]
    return Chart(places, order, {
        "rank": mine["rank"], "order": ranked,
        "penalties": [[drivers[i]["name"], rows[i]["penalty"]] for i in moved]})


def _pair_costs(at, laps, end):
    """cost[i, j, q]: how odd it is that i started q * GRAIN seconds after j.

    Worked out once for every pair, so the search only has to look it up.
    """
    n = len(at)
    q = np.arange(-round(WIDEST / GRAIN), round(WIDEST / GRAIN) + 1) * GRAIN
    out = np.zeros((n, n, len(q)), np.float32)
    for i in range(n):
        for j in range(i + 1, n):
            both = np.isfinite(at[i]) & np.isfinite(at[j])
            rel = q[:, None] + (at[i] - at[j])[both]             # > 0: i passes after j
            cost = np.clip(1 - np.abs(rel) / TOUCH, 0, 1).sum(1) * TOUCHING
            cost += (rel[:, 1:] * rel[:, :-1] < 0).sum(1) * SWAP
            if laps[i] == laps[j]:                               # i is listed before j
                cost += np.clip((q + end[i] - end[j]) / 0.2, 0, 1) * ORDER
            out[i, j], out[j, i] = cost, cost[::-1]
    return out


def solve(drivers, me, start, finish=None, seed=1, steps=STEPS, progress=None, cancelled=None):
    """Chart for driver number `me`. None when cancelled."""
    rng = np.random.default_rng(seed)
    n, at = len(drivers), _passages(drivers)
    laps = np.array([len(d["laps"]) for d in drivers])
    end = at[np.arange(n), laps]
    table = _pair_costs(at, laps, end)
    half = table.shape[2] // 2
    mine = int(laps[me])
    rows, everyone = np.arange(CHAINS), np.arange(n)[None]
    start = min(max(1, start or (n + 1) // 2), n)
    target, pull = (min(finish, n), FINISH) if finish else (me + 1, SHEET)

    def against_all(i, gap, gaps):
        """Cost of driver i[c] starting at gap[c], against the others in chain c."""
        q = np.rint((gap[:, None] - gaps) / GRAIN).astype(int) + half
        return table[i[:, None], everyone, np.clip(q, 0, 2 * half)]

    def whole(gaps):
        """Cost of the start as a whole and of my first and last place."""
        first = 1 + np.sum(gaps < 0, 1)
        last = 1 + np.sum(gaps + at[None, :, mine] < at[me, mine], 1)
        space = np.diff(np.sort(gaps, 1), axis=1)
        return (START * abs(first - start) + pull * abs(last - target)
                + SPREAD * np.sum(np.maximum(space - SPACING * 1.2, 0), 1)
                + CLUMP * np.sum(np.clip(1 - space / 0.1, 0, 1), 1))

    gaps = np.array([(rng.permutation(n) - start + 1) * SPACING for _ in rows])
    gaps[:, me] = 0
    now = whole(gaps)
    others = np.array([i for i in range(n) if i != me])
    samples = []
    for step in range(steps if n > 1 else 0):
        if step % 100 == 0:
            if cancelled and cancelled():
                return None
            if progress:
                progress(step / steps)
        heat = max(1.0, 4 * (1 - 2 * step / steps))
        i = rng.choice(others, CHAINS)
        new = gaps.copy()
        if step % 4 == 3 and n > 2:            # swap two drivers
            j = rng.choice(others, CHAINS)
            new[rows, i], new[rows, j] = gaps[rows, j], gaps[rows, i]
            before = against_all(i, gaps[rows, i], gaps).sum(1) + against_all(j, gaps[rows, j], gaps).sum(1)
            after = against_all(i, new[rows, i], new).sum(1) + against_all(j, new[rows, j], new).sum(1)
            valid = i != j
        else:
            wide = rng.random(CHAINS) < 0.25
            new[rows, i] += rng.normal(size=CHAINS) * np.where(wide, 2.0, 0.3)
            before = against_all(i, gaps[rows, i], gaps).sum(1)
            after = against_all(i, new[rows, i], new).sum(1)
            valid = True
        total = whole(new)
        take = valid & (np.log(rng.random(CHAINS)) < -(after - before + total - now) / heat)
        gaps[take], now[take] = new[take], total[take]
        if step >= steps // 2 and step % 25 == 0:
            samples.append(gaps.copy())
    drawn = np.concatenate(samples) if samples else gaps
    places, order = [], []
    for k in range(mine + 1):
        when = drawn + at[None, :, k]
        rank = 1 + np.sum(when < at[me, k], 1)
        low, best, high = np.percentile(rank, [5, 50, 95])
        places.append(Place(round(best), int(np.floor(low)), int(np.ceil(high))))
        order.append(_around_me(np.median(when, 0), me, places[-1].best))
    places[0].slack = 3      # places can change between the grid and the line
    if finish:
        places[-1] = Place(target, target, target, 0)
        order[-1] = _around_me(np.median(drawn + at[None, :, mine], 0), me, target)
    return Chart(places, order)


def _around_me(when, me, place):
    """Everybody in order of passage, with me exactly on my place."""
    line = [int(i) for i in np.argsort(np.where(np.isfinite(when), when, np.inf), kind="stable") if i != me]
    return line[:place - 1] + [me] + line[place - 1:]
