"""Finds the start/finish line in the video with the help of the official lap times.

The lap times fix the distance between all passages, so only one number is unknown:
when the line was crossed for the first time.  Every possible moment is tried.  A
painted line makes the tarmac light up for a blink; at the right moment that blink
is there in all laps at once, anywhere else it is not.
"""
import subprocess

import cv2
import numpy as np

from .laps import starts
from .overlay import FFMPEG, NO_WINDOW

W, H = 160, 90
LAG = 0.083        # s, the line must be gone this long before and after
SKY = 22           # rows at the top that never show tarmac
SLACK = 1.0        # s, tolerance on where the first passage can be
GRID = 60.0        # s, longest wait before the start in a video that misses the finish
APART = 0.2        # s, between two guesses


def window(laps, duration):
    """(earliest, latest) possible first passage; negative if the video starts after it.

    When the race does not fit, its beginning or its end is missing: both are tried.
    """
    spare = duration - starts(laps)[-1]
    return (0.0, spare) if spare >= 0 else (spare - SLACK, GRID)


def _spans(laps, duration):
    lo, hi = window(laps, duration)
    spans = []
    for c in starts(laps):
        a, b = max(0.0, c + lo - 0.5), min(duration, c + hi + 0.5)
        if b <= a:
            continue
        if spans and a <= spans[-1][1]:
            spans[-1][1] = b
        else:
            spans.append([a, b])
    return spans


def _blink(frames, lag):
    """Share of the visible tarmac that is brighter now than just before and after."""
    n = len(frames)
    out = np.zeros(n)
    for a in range(0, n, 600):
        i = np.arange(a, min(n, a + 600))
        now = frames[i].astype(np.int16)
        before = frames[np.clip(i - lag, 0, None)].astype(np.int16)
        after = frames[np.clip(i + lag, None, n - 1)].astype(np.int16)
        # same before and after: the camera held still and only the line went by
        tarmac = (abs(before - after) < 8) & (before > 105) & (before < 225)
        tarmac[:, :SKY] = False
        line = tarmac & (now - np.maximum(before, after) > 12)
        out[i] = line.mean((1, 2)) / (tarmac.mean((1, 2)) + 0.03)
    return out


def find(video, laps, progress=None, cancelled=None, guesses=6):
    """[(first passage, score)], best first. None when cancelled."""
    cap = cv2.VideoCapture(str(video))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    duration = cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps
    cap.release()
    spans = _spans(laps, duration)
    total, done = sum(b - a for a, b in spans) or 1, 0.0
    signal = np.full(int(duration * fps) + 2, np.nan)
    for a, b in spans:
        first = round(a * fps)
        # half a frame early so rounding can never skip the first one
        cmd = [FFMPEG, "-v", "error", "-hwaccel", "auto", "-ss", f"{max(0, (first - .5) / fps):.5f}",
               "-t", f"{b - a:.3f}", "-i", str(video), "-an", "-vf", f"scale={W}:{H}:flags=area,format=gray",
               "-fps_mode", "passthrough", "-f", "rawvideo", "-"]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        parts = []
        try:
            while chunk := p.stdout.read(W * H * 60):
                parts.append(chunk)
                if cancelled and cancelled():
                    return None
                if progress:
                    progress(min(1.0, (done + len(parts) * 60 / fps) / total))
        finally:
            p.kill()
            p.wait()
        frames = np.frombuffer(b"".join(parts), np.uint8)
        frames = frames[:len(frames) // (W * H) * W * H].reshape(-1, H, W)
        s = np.convolve(_blink(frames, max(1, round(LAG * fps))), np.ones(5) / 5, "same") if len(frames) > 5 else []
        s = s[:len(signal) - first]
        signal[first:first + len(s)] = s
        done += b - a
    lo, hi = window(laps, duration)
    tries = np.arange(lo, hi + 1e-6, 1 / fps)
    at = np.round((tries[:, None] + np.array(starts(laps))) * fps).astype(int)
    inside = (at >= 0) & (at < len(signal))
    values = np.where(inside, signal[np.clip(at, 0, len(signal) - 1)], np.nan)
    if not np.isfinite(values).any():
        return []
    seen = np.isfinite(values).sum(0) > 0
    values = values[:, seen]
    values = np.minimum(values / (np.nanpercentile(values, 90, axis=0) + 1e-9), 3)
    score = np.where(np.isfinite(values).any(1), np.nansum(values, 1), 0) / values.shape[1]
    out, near = [], round(APART * fps)
    for _ in range(guesses):
        j = int(score.argmax())
        if score[j] <= 0:
            break
        out.append((round(float(tries[j]), 3), round(float(score[j]), 2)))
        score[max(0, j - near):j + near + 1] = 0
    return out
