"""YOLOX-s (ONNX) wrapper: finds drivers and vehicles in a frame."""
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

from .system import CODE

MODEL = CODE / "models" / "yolox_s.onnx"
SIZE = 640
# COCO has no "kart" class: drivers show up as person, karts as these vehicles.
CLASSES = {0: "person", 1: "vehicle", 2: "vehicle", 3: "vehicle", 5: "vehicle", 7: "vehicle"}


def _session(model):
    """(session, "GPU" or "CPU"). Every PC has another graphics card, so the GPU is only
    used when it works and sees the same as the processor."""
    def make(provider):
        options = ort.SessionOptions()
        options.enable_mem_pattern = False  # required by DirectML
        options.log_severity_level = 3
        return ort.InferenceSession(model, options, providers=[provider])

    def look(session):
        out = session.run(None, {session.get_inputs()[0].name: test})[0][0]
        return out[:, 4:5] * out[:, 5:], out[:, :4]
    cpu = make("CPUExecutionProvider")
    gpu = next((p for p in ("DmlExecutionProvider", "CoreMLExecutionProvider")
                if p in ort.get_available_providers()), None)
    if gpu:
        test = np.random.default_rng(0).integers(0, 255, (3, 20, 20)).repeat(32, 1).repeat(32, 2)[None].astype(np.float32)
        try:
            fast = make(gpu)
            (score, box), (score2, box2) = look(cpu), look(fast)
            if gpu in fast.get_providers() and abs(score - score2).max() < .05 and abs(box - box2).max() < .5:
                return fast, "GPU"
        except Exception:       # whatever a graphics driver can come up with
            pass
    return cpu, "CPU"


class Detector:
    def __init__(self, model=MODEL):
        if not Path(model).exists():
            raise FileNotFoundError(f"Detection model not found: {model}")
        self.session, self.device = _session(str(model))
        self.input = self.session.get_inputs()[0].name
        grids, strides = [], []
        for s in (8, 16, 32):
            n = SIZE // s
            yy, xx = np.mgrid[:n, :n]
            grids.append(np.stack([xx, yy], -1).reshape(-1, 2))
            strides.append(np.full((n * n, 1), s))
        self.grid = np.concatenate(grids).astype(np.float32)
        self.stride = np.concatenate(strides).astype(np.float32)

    def __call__(self, frame, conf=0.25):
        """Return an array of [x1, y1, x2, y2, score, is_person] in 0..1 frame units."""
        h, w = frame.shape[:2]
        r = min(SIZE / h, SIZE / w)
        nw, nh = round(w * r), round(h * r)
        canvas = np.full((SIZE, SIZE, 3), 114, np.uint8)
        canvas[:nh, :nw] = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_AREA)
        blob = canvas.transpose(2, 0, 1)[None].astype(np.float32)
        out = self.session.run(None, {self.input: blob})[0][0]
        ids = list(CLASSES)
        cls_scores = out[:, 5:][:, ids] * out[:, 4:5]
        best = cls_scores.argmax(1)
        score = cls_scores.max(1)
        keep = score > conf
        if not keep.any():
            return np.zeros((0, 6), np.float32)
        centre = (out[keep, :2] + self.grid[keep]) * self.stride[keep]
        size = np.exp(out[keep, 2:4]) * self.stride[keep]
        score = score[keep]
        person = (best[keep] == 0).astype(np.float32)
        xy = centre - size / 2
        boxes = np.concatenate([xy, size], 1)
        # offset by class so a driver never suppresses the kart below
        shifted = boxes.copy()
        shifted[:, 0] += person * 4096
        idx = np.array(cv2.dnn.NMSBoxes(shifted.tolist(), score.tolist(), conf, 0.5)).reshape(-1)
        b = boxes[idx]
        x1, y1 = b[:, 0] / nw, b[:, 1] / nh
        x2, y2 = (b[:, 0] + b[:, 2]) / nw, (b[:, 1] + b[:, 3]) / nh
        return np.stack([x1, y1, x2, y2, score[idx], person[idx]], 1).astype(np.float32)

    def scan(self, frame, conf=0.15):
        """Full frame plus a zoomed look at each side, where karts run alongside.

        In the full frame my own body often hides a half-visible kart next to me;
        the side crops leave most of my body out, so those karts are found.
        """
        full = self(frame, conf)
        h, w = frame.shape[:2]
        side = min(round(h * 0.70), w)
        y0 = round(h * 0.16)
        found = [full]
        for x0 in (0, w - side):
            d = self(frame[y0:y0 + side, x0:x0 + side], conf)
            if not len(d):
                continue
            # boxes cut by the crop's inner border are my own arms / wheel
            inner = d[:, 2] > 0.985 if x0 == 0 else d[:, 0] < 0.015
            floor = d[:, 3] > 0.97
            d = d[~(inner | (floor & (d[:, 2] - d[:, 0] > 0.6)))]
            d[:, [0, 2]] = (d[:, [0, 2]] * side + x0) / w
            d[:, [1, 3]] = (d[:, [1, 3]] * side + y0) / h
            found.append(d)
        return np.concatenate(found)
