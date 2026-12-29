"""Layered, deterministic cel animation. No neural inference or audio synthesis."""

from base64 import b64encode
from math import cos, hypot, pi, sin, sqrt
from random import Random
from time import monotonic

import numpy as np

from reelio_core.battle import CONTACT
from reelio_core.errors import InvalidEdit

from .control import render_control
from .errors import RenderFailed
from .ffmpeg import _run
from .generation import COMMON, OUTPUT


def drawing():
    try:
        import cv2
    except ImportError as exc:
        raise InvalidEdit(
            "Install Reelio's camera extra for procedural animation and boards."
        ) from exc
    return cv2


def ink(hex_code):
    return tuple(bytes.fromhex(hex_code.lstrip("#"))[::-1])


def joint(a, b, length, side):
    # Intersection of the two limb circles, clamped at full extension.
    dx, dy = b[0] - a[0], b[1] - a[1]
    distance = max(0.01, hypot(dx, dy))
    offset = side * sqrt(max(0, length**2 - distance**2 / 4)) / distance
    return ((a[0] + b[0]) / 2 - dy * offset, (a[1] + b[1]) / 2 + dx * offset)


NIGHT = ink("0B1022")
WHITE = ink("FFF6DB")
SKY = {
    "eclipse": ("101137", "EB7370", "FFE0A4"),
    "sunset": ("491646", "FF9B53", "FFFAD4"),
    "storm": ("061530", "549FC7", "CAFFFE"),
}


class Stage:
    def __init__(self, d, size):
        self.cv = drawing()
        self.d = d
        w, h = self.w, self.h = size
        top, horizon, sun = map(ink, SKY[d.lighting])
        self.light = sun
        # Precompute the sky and halo once per scene.
        y, x = np.ogrid[:h, :w]
        grad = np.minimum(1, y / h * 1.5)[:, :, None]
        glow = np.exp(
            -10 * ((x - w * 0.49) ** 2 + (y - 0.34 * h) ** 2) / min(w, h) ** 2
        )[:, :, None]
        self.sky = np.clip(
            np.array(top) * (1 - grad) + np.array(horizon) * grad + glow * 82, 0, 255
        ).astype("uint8")
        self.cv.circle(
            self.sky,
            (round(w * 0.49), round(h * 0.34)),
            int(min(w, h) * 0.18),
            sun,
            -1,
            self.cv.LINE_AA,
        )
        if d.lighting == "eclipse":
            self.cv.circle(
                self.sky,
                (round(w * 0.47), round(h * 0.31)),
                int(min(w, h) * 0.16),
                ink("372449"),
                -1,
                self.cv.LINE_AA,
            )
        rng = Random(d.seed)
        for _ in range(105):
            self.cv.circle(
                self.sky,
                (rng.randrange(w), rng.randrange(h // 2)),
                rng.randrange(1, 3),
                sun,
                -1,
            )
        self.layers = []
        for i in range(3):
            row = []
            for j in range(-23, 24):
                x = j * 47
                height = rng.uniform(40, 160) + min(125, abs(x) * 0.35)
                row.append((x, round(height), rng.randrange(20, 60)))
            self.layers.append(row)

    def point(self, x, y):
        return round(self.cx + x * self.z), round(self.cy + y * self.z)

    def polygon(self, color, *pts):
        self.cv.fillPoly(
            self.image,
            [np.array([self.point(*p) for p in pts], np.int32)],
            color,
            self.cv.LINE_AA,
        )

    def line(self, color, width, *pts):
        self.cv.polylines(
            self.image,
            [np.array([self.point(*p) for p in pts], np.int32)],
            False,
            color,
            max(1, round(width * self.z)),
            self.cv.LINE_AA,
        )

    def orb(self, color, x, y, r, stroke=-1):
        self.cv.circle(
            self.image,
            self.point(x, y),
            max(1, round(r * self.z)),
            color,
            -1 if stroke < 0 else max(1, round(stroke * self.z)),
            self.cv.LINE_AA,
        )

    def landscape(self, t):
        for i, row in enumerate(self.layers):
            shade = (
                ink(("73516B", "392D52", "191B38")[i])
                if self.d.lighting != "storm"
                else ink(("305375", "222F50", "121D38")[i])
            )
            for x, h, w in row:
                x -= self.pan * (3 - i) * 0.22
                top = 46 - h + i * 42
                if self.d.world == "peaks":
                    self.polygon(shade, (x - 150, 70), (x, top), (x + 130, 70))
                    self.polygon(
                        self.light,
                        (x, top),
                        (x + 20, top + 30),
                        (x + 1, top + 20),
                        (x - 20, top + 34),
                    )
                elif self.d.world == "citadel":
                    self.polygon(shade, (x, 70), (x, top), (x + w, top), (x + w, 70))
                    self.line(shade, 2, (x + 6, top), (x + 6, top - 23))
                    for k in range(3):
                        self.line(
                            self.light,
                            1,
                            (x + 5, top + 8 + k * 9),
                            (x + w * 0.44, top + 8 + k * 9),
                        )
                elif w % 3 == 0:
                    self.polygon(
                        shade, (x, 70), (x - 12, top + 16), (x + w, top), (x + w, 70)
                    )
                    self.line(self.light, 2, (x + w, top), (x + w, top + 63))
        self.polygon(ink("10152B"), (-1400, 0), (1400, 0), (1400, 1000), (-1400, 1000))
        self.line(self.light, 2, (-1400, 0), (1400, 0))
        for k in range(-14, 15):
            self.line(ink("35304A"), 2, (k * 48, 0), (k * 164, 400))
        for y in [8, 24, 52, 96, 175, 304]:
            self.line(ink("443450"), 1, (-1100, y), (1100, y))
        rng = Random(self.d.seed)
        for _ in range(120):
            x = (rng.uniform(0, 1400) + t * 80) % 1400 - 700
            y = rng.uniform(-390, 200) - t * 25
            self.line(self.light, 1, (x, y), (x + 5, y - 2))

    def fighter(self, f, x, base, side, t, attack, travel, jump, rest):
        c = ink(f.color)

        def p(u, v):
            return (x + side * u, base + v)

        lean = 8 + attack * 20 + travel * 9
        hip = p(0, -52 + attack * 10 + sin(t * 9) * 2)
        shoulder = p(lean, hip[1] - base - 39 + attack * 6)
        sx, sy = shoulder

        def s(u, v):
            return sx + side * u, sy + v

        edge = ink("353F60")
        # Independently planted feet, tucked trailing leg on the leap.
        for k in (-1, 1):
            stride = sin(t * 24) * k * travel
            foot = p(
                k * (21 + attack * 17) + 18 * stride,
                -max(0, stride) * 18 - jump * (16 - 10 * k),
            )
            knee = joint(hip, foot, 32, -side)
            self.line(NIGHT, 16, hip, knee, foot, (foot[0] + side * 12, foot[1]))
            self.line(edge, 8, hip, knee, foot)
            self.line(c, 3, knee, (knee[0] + side * 5, knee[1] + 9))
        flutter = sin(t * 14) * 8
        if f.silhouette == "mantle":
            self.polygon(
                c,
                s(-7, -9),
                s(-41, -1),
                s(-72, 41 + flutter),
                s(-37, 31),
                s(-51, 58 + flutter),
                s(0, 34),
            )
        elif f.silhouette == "scarf":
            self.polygon(
                c,
                s(6, -4),
                s(-42, -15),
                s(-78, flutter),
                s(-109, -11 + flutter),
                s(-77, 10 + flutter),
                s(-42, -4),
                s(2, 6),
            )
        self.line(NIGHT, 28, hip, shoulder)
        self.line(edge, 16, hip, shoulder)
        self.line(c, 4, s(11, -5), s(3, 16), (hip[0] + side * 8, hip[1]))
        self.line(c, 5, (hip[0] - 13, hip[1]), (hip[0] + 13, hip[1]))
        self.orb(NIGHT, *s(3, -18), 14)
        if f.silhouette == "crest":
            self.polygon(
                c, s(16, -21), s(-15, -44), s(-10, -31), s(-32, -41), s(-8, -16)
            )
        else:
            self.polygon(
                NIGHT, s(14, -24), s(-22, -35), s(-13, -22), s(-26, -24), s(-9, -10)
            )
        self.line(c, 3, s(4, -18), s(16, -19))
        self.line(WHITE, 1, s(9, -18), s(13, -18))
        self.line(c, 6, s(-10, -5), s(11, -3))
        for k in (-1, 1):
            hand = s(21 + 24 * attack + k * 5, 20 - 28 * attack + rest * 13 + k * 3)
            elbow = joint(s(-k * 6, 3), hand, 24, side)
            self.line(NIGHT, 13, s(-k * 6, 3), elbow, hand)
            self.line(edge, 6, elbow, hand)
            self.orb(c, *elbow, 4)
        angle = -1.26 + attack * 1.16 + rest * 1.94
        tip = (hand[0] + side * 70 * cos(angle), hand[1] + 70 * sin(angle))
        self.line(c, 6, hand, tip)
        self.line(WHITE, 2, hand, tip)
        self.line(
            NIGHT,
            4,
            (hand[0] - sin(angle) * 10, hand[1] + side * cos(angle) * 10),
            (hand[0] + sin(angle) * 10, hand[1] - side * cos(angle) * 10),
        )

    def frame(self, b, t):
        self.image = self.sky.copy()
        d = self.d
        lead = 1 if b.lead == "left" else -1
        dt = t - CONTACT
        hit = b.action not in ("watch", "truce")
        drive = sin(pi * 0.5 * max(0, min(1, 1 - abs(dt) * 2.5))) ** 2 if hit else 0
        self.pan = {"pan": lead * 38 * (0.5 - t), "push": 0, "pull": 0, "still": 0}[
            b.camera
        ]
        scale = {
            "pan": 1.02,
            "push": 0.89 + 0.24 * t,
            "pull": 1.13 - 0.24 * t,
            "still": 1,
        }[b.camera]
        # Vary focal length and anticipation between takes without moving the set.
        scale *= 1 + 0.035 * sin(b.variant * 2.4)
        if b.action == "clash":
            scale *= 1.46
        elif b.action == "blast":
            scale *= 1 + 0.18 * drive - max(0, dt) * 0.32
        elif b.action == "rupture":
            scale *= 1.16
        self.z = min(self.w / 548, self.h / 315) * scale
        self.cx = self.w / 2 + self.pan * self.z
        self.cy = self.h * 0.59 + 53 * self.z
        self.landscape(t + 0.11 * (b.variant % 9))
        if b.action == "rupture" and dt > 0:
            rng = Random(d.seed)
            for branch in (-1, 1):
                points = [(0, 0)]
                for i in range(1, min(22, 2 + int(dt * 105))):
                    points.append(
                        (
                            branch * i * 14 + rng.uniform(-11, 11),
                            i * 7 + rng.uniform(-6, 6),
                        )
                    )
                self.line(NIGHT, 11, *points)
                self.line(self.light, 3, *points)
        rng = Random(413 + b.variant)
        accent = ink((d.left if lead == 1 else d.right).color)
        if d.style == "anime" and drive > 0.45:
            for _ in range(60):
                angle = rng.random() * pi * 2
                r = rng.uniform(110, 310)
                self.line(
                    WHITE,
                    1,
                    (r * cos(angle), r * sin(angle) - 80),
                    (730 * cos(angle), 730 * sin(angle) - 80),
                )
        for side, f in ((1, d.left), (-1, d.right)):
            main = side == lead
            distance = 170 if main else 150
            if b.action == "clash":
                distance = 118
            if b.action == "blast":
                distance = 141 if main else 174
            if b.action == "truce":
                distance = 134
            x = -side * (
                distance
                - (distance - (105 if main else 114)) * drive
                + max(0, dt) * (125 if b.action == "blast" and not main else 50) * hit
            )
            jump = (
                sin(pi * min(1, max(0, (t - 0.08) / 0.51))) ** 2
                if main and b.action == "vault"
                else 0
            )
            travel = (
                drive * (1 - drive) * 4 if main and b.action in ("rush", "vault") else 0
            )
            self.cv.ellipse(
                self.image,
                self.point(x, 3),
                (round(64 * self.z), max(1, round(5 * self.z))),
                0,
                0,
                360,
                NIGHT,
                -1,
            )
            self.fighter(
                f,
                x,
                -jump * 82,
                side,
                t,
                drive,
                travel,
                jump,
                t if b.action == "truce" else 0,
            )
        if b.effect == "energy" and dt < 0:
            self.orb(accent, lead * (-78 + drive * 77), -75, drive * 27, 3)
        if b.effect != "none" and dt >= 0:
            age = dt / 0.45
            if b.effect == "energy":
                self.orb(accent, 0, -75, 17 + age * 400, 9 * (1 - age))
                self.orb(WHITE, 0, -75, 10 + age * 361, 2)
            for _ in range(44 if b.effect == "debris" else 76):
                a = rng.uniform(-pi, pi)
                r = rng.uniform(130, 470) * sqrt(age)
                x = r * cos(a)
                y = r * sin(a) - 73 + age**2 * 190
                if b.effect == "debris":
                    y = -abs(r * sin(a)) + age**2 * 360
                    n = rng.uniform(3, 15)
                    self.polygon(
                        NIGHT, (x - n, y), (x, y - n), (x + n, y + n), (x, y + n)
                    )
                    self.line(accent, 2, (x - n, y), (x, y - n))
                else:
                    self.line(
                        accent if rng.randrange(2) else WHITE,
                        2 * (1 - age),
                        (x, y),
                        (x * 0.84, y - 0.15 * r * sin(a)),
                    )
            if age < 0.15:
                self.cv.addWeighted(
                    self.image, 1, self.image, 0, 112 * (1 - age / 0.15), dst=self.image
                )
        return self.image

    def sheet(self, f):
        self.image = np.full((180, 690, 3), ink("27293D"), np.uint8)
        self.cx = 0
        self.cy = 0
        self.z = 1
        for i in range(3):
            self.fighter(
                f,
                112 + 209 * i,
                152,
                -1 if i == 1 else 1,
                0,
                1 if i == 2 else 0,
                0,
                0,
                0,
            )
        return self.image


def jpeg(image):
    return (
        "data:image/jpeg;base64,"
        + b64encode(drawing().imencode(".jpg", image)[1]).decode()
    )


def render_battle(ffmpeg, work, shot, size, report):
    take = shot.battle
    stage = Stage(take.direction, size)
    frames = shot.seconds * 24
    for i in range(frames):
        if i % 8 == 0:
            if control := render_control.get():
                control.check(work)
            report("Animating duel", 55 + int(32 * i / frames))
        if not stage.cv.imwrite(
            str(work / f"{i:04}.jpg"), stage.frame(take.beat, i / frames)
        ):
            raise RenderFailed("Unable to write battle frames.")
    dest = work / "scene.mp4"
    _run(
        ffmpeg,
        [*COMMON, "-framerate", "24", "-i", str(work / "%04d.jpg"), *OUTPUT, str(dest)],
        monotonic() + 120,
        watch=work,
    )
    return dest
