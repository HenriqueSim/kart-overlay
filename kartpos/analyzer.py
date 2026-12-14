"""Turns a forward-facing helmet/chest video into a list of position changes.

Idea: a rival can only swap places with you by passing through the side of the
picture.  For each side of the frame, compare what is there just before and
just after a rival is alongside:

    ahead -> side -> gone          you overtook them      (gain)
    side (from behind) -> ahead    they overtook you      (loss)
    ahead -> side -> ahead         just alongside         (no change)
"""
from dataclasses import dataclass

import cv2
import numpy as np

SAMPLE_FPS = 7.5      # pictures analysed per second of video
EDGE = 0.025          # box this close to the frame border counts as "beside me"
NEAR = 0.30           # how far inside the border still counts as "just ahead of me"
LOOK = 0.6            # s inspected before and after a side-by-side moment
SETTLE = 1.0          # s without company before a side-by-side moment is over
SEEN = 0.25           # share of LOOK a rival must be visible to count


@dataclass
class Event:
    time: float
    delta: int            # +1 gained a place, -1 lost one, 0 alongside: please check
    confidence: float = 1.0
    side: str = ""
    source: str = "auto"  # auto | manual | fitted (changed to match the real result)
    enabled: bool = True
    original: int = 0     # delta before it was fitted


def is_own_kart(d):
    """My own arms, wheel and kart: huge box resting on the bottom of the frame."""
    w = d[:, 2] - d[:, 0]
    cx = (d[:, 0] + d[:, 2]) / 2
    on_floor = d[:, 3] > 0.85
    return on_floor & ((w > 0.42) | ((cx > 0.22) & (cx < 0.78) & (d[:, 3] > 0.93)))


def is_blind(d):
    """Head tucked down behind the wheel: own kart fills the picture."""
    own = d[is_own_kart(d)]
    return bool(len(own) and own[:, 1].min() < 0.10)


def _zone(box, side):
    """Where a rival is relative to one side of the frame.

    'beside' - close and cut off by the frame border
    'near'   - fully visible, just inside that border: the place every kart must
               cross when it moves between "ahead" and "beside"
    """
    x1, y1, x2, y2, score, person = box[:6]
    h = y2 - y1
    gap = x1 if side == "L" else 1 - x2
    if gap < EDGE:
        close = h > 0.2 if person else (y2 > 0.48 and h > 0.12)
        return "beside" if close and score > 0.2 else ""
    if gap < NEAR and score > 0.25:
        close = h > 0.13 if person else (y2 > 0.42 and h > 0.09)
        return "near" if close else ""
    return ""


def _runs(times, gap):
    spans = []
    for t in times:
        if spans and t - spans[-1][1] <= gap:
            spans[-1][1] = t
            spans[-1][2] += 1
        else:
            spans.append([t, t, 1])
    return spans


def find_events(samples, start=0.0):
    """Position changes after `start` seconds."""
    if len(samples) < 2:
        return []
    times = np.array([t for t, _ in samples])
    blind = np.array([len(d) > 0 and is_blind(d) for _, d in samples])
    rivals = [d[~is_own_kart(d)] if len(d) else d for _, d in samples]
    events = []
    for side in "LR":
        zones = [{_zone(b, side) for b in d} for d in rivals]
        beside = np.array(["beside" in z for z in zones]) & ~blind
        near = np.array(["near" in z for z in zones])

        def seen(lo, hi):
            """Share of the window with a rival just ahead on this side; None if blind."""
            w = (times > lo) & (times < hi)
            if not w.any() or blind[w].mean() > 0.5:
                return None
            return float(near[w & ~blind].mean())

        for a, b, count in _runs(times[beside], SETTLE):
            if count < 3 or b < start:
                continue
            unsure = Event(round(float(b), 2), 0, 0.0, side)
            before, after = seen(a - LOOK, a), seen(b, b + LOOK)
            if after is None or a - LOOK < times[0]:     # nothing to compare with
                events.append(unsure)
                continue
            if before is None:
                # surfaced from behind the wheel with a kart alongside that then
                # dropped away: most likely passed, but it is a guess
                if after < SEEN:
                    events.append(Event(round(float(b), 2), 1, 0.3, side))
                else:
                    events.append(unsure)
                continue
            came, left = before >= SEEN, after >= SEEN
            if came == left:
                events.append(unsure)
                continue
            strength = abs(before - after)
            conf = 0.35 + 0.6 * min(1.0, strength)
            if b - a > 4:
                conf *= 0.75     # long battle or busy pack, easier to get wrong
            events.append(Event(round(float(b), 2), 1 if came else -1,
                                round(float(np.clip(conf, 0.05, 0.95)), 2), side))
    return sorted((e for e in events if e.time >= start), key=lambda e: e.time)


def scan_video(path, detector, progress=None, cancelled=None, start=0.0, end=None):
    """Run the detector over the video; returns [(time, detections), ...]."""
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise ValueError(f"Cannot open video: {path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    total = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 1
    last = min(total, end * fps) if end else total
    step = max(1, round(fps / SAMPLE_FPS))
    n = int(start * fps)
    if n:
        cap.set(cv2.CAP_PROP_POS_FRAMES, n)
    first, samples = n, []
    try:
        while n < last and cap.grab():
            if (n - first) % step == 0:
                ok, frame = cap.retrieve()
                if ok:
                    samples.append((n / fps, detector.scan(frame)))
                if progress and len(samples) % 15 == 0:
                    progress((n - first) / max(1, last - first))
                if cancelled and cancelled():
                    return None
            n += 1
    finally:
        cap.release()
    return samples
