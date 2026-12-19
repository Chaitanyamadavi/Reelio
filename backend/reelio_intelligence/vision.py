"""Local analysis of the 4 Hz scouting stream. Only retain informative samples."""

import hashlib
import os
import shutil
import subprocess
from math import hypot

import numpy as np

from .models import Subject

STEP = 250_000


def unit(value):
    return round(max(0.0, min(1.0, float(value))), 4)


def color_names(image):
    pixels = image.reshape(-1, 3).astype(float) / 255
    hi = pixels.max(1)
    lo = pixels.min(1)
    chroma = hi - lo
    hue = (
        np.stack(
            [
                pixels[:, 1] - pixels[:, 2],
                pixels[:, 2] - pixels[:, 0],
                pixels[:, 0] - pixels[:, 1],
            ],
            axis=1,
        )[np.arange(len(pixels)), pixels.argmax(1)]
        / np.maximum(chroma, 0.001)
        + 2 * pixels.argmax(1)
    ) % 6
    names = ("red", "yellow", "green", "cyan", "blue", "magenta")
    tags = [
        name
        for i, name in enumerate(names)
        if ((chroma > 0.16) & (np.floor(hue + 0.5) % 6 == i)).mean() > 0.24
    ]
    if chroma.mean() > 0.36:
        tags.append("colorful")
    if hi.mean() < 0.25:
        tags.append("dark")
    elif lo.mean() > 0.68:
        tags.append("bright")
    if chroma.mean() < 0.04:
        tags.append("monochrome")
    return tags


def compare(small, previous):
    # Histogram distance separates a new composition from moving edges.
    if previous is None:
        return False, 0.0, np.zeros(small.shape[:2])
    delta = np.abs(small.astype(float) - previous).mean(2) / 255

    def histogram(a):
        bins = (a.reshape(-1, 3) // 64) @ np.array([16, 4, 1])
        return np.bincount(bins, minlength=64)

    shift = np.abs(histogram(small) - histogram(previous)).sum() / (2 * delta.size)
    cut = bool((shift > 0.48 and delta.mean() > 0.10) or delta.mean() > 0.34)
    return cut, unit(delta.mean() * 5), delta


def focus(small, delta):
    # Contrast against the border and the local neighbourhood plus motion.
    grid = small.astype(float) / 255
    border = np.concatenate((grid[0], grid[-1], grid[:, 0], grid[:, -1]))
    distance = np.abs(grid - np.median(border, axis=0)).mean(2)
    gray = grid.mean(2)
    gy, gx = np.gradient(gray)
    salience = distance + 0.6 * np.hypot(gx, gy) + delta * 0.6
    mask = salience > max(0.09, float(salience.mean() + salience.std() * 0.65))
    if not mask.any():
        return (0.5, 0.5, 0.0), None
    y, x = np.where(mask)
    weights = salience[mask]
    h, w = mask.shape
    center = (
        unit((np.average(x, weights=weights) + 0.5) / w),
        unit((np.average(y, weights=weights) + 0.5) / h),
        unit(weights.mean() * 2),
    )
    # Enclose the central mass and ignore isolated noisy border pixels.
    x0, x1 = np.percentile(x, [4, 96])
    y0, y1 = np.percentile(y, [4, 96])
    area = (x1 + 1 - x0) * (y1 + 1 - y0) / (w * h)
    box = (x0 / w, y0 / h, (x1 + 1 - x0) / w, (y1 + 1 - y0) / h)
    return center, tuple(map(unit, box)) if 0.004 <= area <= 0.70 else None


def face_detector():
    try:
        import cv2
    except ImportError:
        return None
    cv2.setNumThreads(1)
    cascade = cv2.CascadeClassifier(
        cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    )
    if cascade.empty():
        return None

    def detect(image):
        h, w = image.shape[:2]
        gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
        boxes = cascade.detectMultiScale(
            cv2.equalizeHist(gray), scaleFactor=1.13, minNeighbors=4, minSize=(22, 22)
        )
        return [
            (unit(x / w), unit(y / h), unit(dx / w), unit(dy / h))
            for x, y, dx, dy in sorted(boxes, key=lambda b: -b[2] * b[3])[:6]
        ]

    return detect


def associate(state, image, detections, timestamp, scene):
    """Greedy one-to-one association. Track numbers describe appearance, never identity."""
    h, w = image.shape[:2]
    tracks = state.setdefault("tracks", {})
    for key in list(tracks):
        if timestamp - tracks[key]["time"] > 12_000_000:
            del tracks[key]
    used = set()
    subjects = []
    for kind, box in detections:
        x, y, bw, bh = box
        crop = image[
            int(y * h) : max(int(y * h) + 1, round((y + bh) * h)),
            int(x * w) : max(int(x * w) + 1, round((x + bw) * w)),
        ]
        signature = np.concatenate(
            [np.bincount(crop[:, :, c].ravel() // 32, minlength=8) for c in range(3)]
        ).astype(float)
        signature /= max(1, signature.sum())
        center = (x + bw / 2, y + bh / 2)
        matches = []
        for key, prior in tracks.items():
            if key in used or prior["kind"] != kind:
                continue
            distance = hypot(prior["x"] - center[0], prior["y"] - center[1])
            change = np.abs(signature - prior["signature"]).sum() / 2
            gap = scene != prior["scene"] or timestamp - prior["time"] > 2_000_000
            if (gap and change < 0.12) or (
                not gap and change < 0.45 and distance < 0.32
            ):
                matches.append((change + 0.45 * distance, key))
        if matches:
            key = min(matches)[1]
        else:
            state["count"] += 1
            key = str(state["count"])
        tracks[key] = dict(
            kind=kind,
            time=timestamp,
            scene=scene,
            x=center[0],
            y=center[1],
            signature=signature.tolist(),
        )
        subjects.append(Subject(track=int(key), kind=kind, box=box))
        used.add(key)
    return subjects


def classify(subjects, text, strength):
    faces = [s for s in subjects if s.kind == "face"]
    if len(faces) > 1:
        return "group"
    if faces:
        return "close-up" if faces[0].box[3] > 0.38 else "medium"
    if text:
        return "graphic"
    if subjects and strength > 0.35:
        return "detail"
    return "wide"


def ocr_program():
    return shutil.which("tesseract")


def read_text(image, executable):
    h, w = image.shape[:2]
    header = f"P6\n{w} {h}\n255\n".encode()
    output = subprocess.run(
        [executable, "stdin", "stdout", "-l", "eng", "--psm", "11"],
        env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        input=header + image.tobytes(),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=8,
        check=True,
    )
    return " ".join(output.stdout.decode("utf-8", "replace").split())[:512]


def frame_key(image):
    return hashlib.sha256(str(image.shape).encode() + image.tobytes()).hexdigest()
