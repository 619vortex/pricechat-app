"""The bears' rooms, as the community keeps them (home.py): rubbish, flies, a mouse, the plant, what's broken and the decorations, drawn into
art.py's picture. back() goes behind the bear, front() before him. The code is home.code()'s."""

from __future__ import annotations

import math
from typing import Any

from PIL import Image, ImageDraw

from app.gummy_game import art
from app.gummy_game.art import FRAMES, GRN, GRY, INK, PNK, PUR, RED, S, TEA, WHITE, YEL, Pen, _layer

# in front of his feet first, then up onto the furniture: (x, y, size)
SPOTS = ((46, 358, 1.0), (330, 362, 1.0), (108, 366, 0.95), (274, 364, 0.95), (186, 368, 1.0), (30, 330, 0.85), (352, 336, 0.85), (232, 358, 0.9))


def parse(code: str) -> dict[str, Any]:
    return {"trash": int(code[0]), "mix": int(code[1]), "mouse": code[2] == "m", "plant": int(code[3]), "thirst": int(code[4]), "broken": code[5], "decor": int(code[6])}


def _t(f: float) -> float:
    return 2 * math.pi * f / FRAMES


def back(im: Image.Image, who: str, h: dict[str, Any], night: bool, f: float) -> None:
    lay = _layer()
    p = Pen(lay)
    t, n = _t(f), h["decor"]
    dim = 0.62 if night else 1.0

    def c(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
        return tuple(int(v * dim) for v in rgb)  # type: ignore[return-value]

    if n >= 1:  # fairy lights, along the top
        pts = [(x, 10 + 12 * math.sin(math.pi * (x % 96) / 96)) for x in range(0, 385, 12)]
        p.l(pts, c((96, 120, 110)), 2)
        for i, (x, y) in enumerate(pts[1::2]):
            g = 0.5 + 0.5 * math.sin(t + i * 2.1)
            col = (RED, YEL, TEA, PUR, GRN, PNK)[i % 6]
            p.e(x, y + 6, 8, 8, (*col, int(30 + 60 * g)))
            p.e(x, y + 6, 3.6, 4.8, (*col, int(170 + 85 * g)))
    if n >= 2:  # a shelf under the window, and what's on it
        p.r(8, 170, 104, 177, 3, c((190, 140, 92)), c((140, 94, 50)), 2)
        p.p([(14, 170), (34, 170), (30, 130), (18, 130)], (*c(PUR), 235))  # the lava lamp
        for i in range(3):
            y = 164 - ((f / FRAMES + i / 3) % 1) * 30
            p.e(24 + 2 * math.sin(t + i * 2), y, 4.2 - i * 0.6, 4.8, (255, 150, 190))
        p.r(12, 168, 36, 172, 2, c(GRY))
        p.p([(18, 130), (30, 130), (27, 122), (21, 122)], c(GRY))
    if n >= 3:  # balloons
        for i, (x, y, col) in enumerate(((346, 34, RED), (366, 50, YEL), (330, 52, TEA))):
            dx, dy = 2.5 * math.sin(t + i * 2), 2 * math.cos(t + i)
            p.l([(x + dx, y + dy + 14), (350, 104)], c((150, 150, 170)), 1.6)
            p.e(x + dx, y + dy, 13, 16, c(col))
            p.e(x + dx - 4, y + dy - 6, 3, 4, (255, 255, 255, 170))
    if n >= 4:  # a radio, dancing a little
        y = -1.5 * abs(math.sin(t))
        p.r(44, 146 + y, 76, 170, 4, c((236, 120, 92)), c((160, 66, 46)), 2)
        p.e(53, 159 + y, 6.5, 6.5, c((70, 50, 60)))
        p.e(53, 159 + y, 3, 3, c(GRY))
        p.r(63, 152 + y, 73, 157 + y, 1, c((255, 240, 200)))
        p.l([(70, 146 + y), (78, 130 + y)], c(GRY), 2)
        u = (f / FRAMES * 2) % 1
        p.e(84, 140 - 16 * u, 3, 2.4, (*PUR, int(220 * (1 - u))))
        p.l([(86.5, 140 - 16 * u), (86.5, 130 - 16 * u)], (*PUR, int(220 * (1 - u))), 1.6)
    if n >= 5:  # a cactus on the window sill
        p.r(50, 130, 62, 140, 2, c((210, 120, 80)))
        p.e(56, 120, 5.5, 11, c((80, 170, 100)))
        p.l([(56, 122), (64, 122), (64, 115)], c((80, 170, 100)), 4)
        p.e(56, 109, 3, 3, c(PNK))
    if n >= 6:  # a trophy, on the shelf
        g = 0.5 + 0.5 * math.sin(t)
        p.p([(80, 146), (100, 146), (96, 158), (84, 158)], c(YEL))
        p.a(79, 151, 4.5, 4.5, 90, 270, c((214, 160, 40)), 2)
        p.a(101, 151, 4.5, 4.5, -90, 90, c((214, 160, 40)), 2)
        p.r(88, 158, 92, 164, 1, c((214, 160, 40)))
        p.r(83, 164, 97, 170, 1, c((140, 94, 50)))
        p.star(96, 149, 3 + 3 * g, (255, 255, 240), n=4, inner=0.3)
    if h["broken"] == "w":  # cracks in the window, and a draught
        for pts in (((76, 92), (60, 76), (64, 66), (52, 56)), ((76, 92), (92, 80), (100, 84), (108, 70)), ((76, 92), (66, 108), (70, 120), (60, 130)), ((76, 92), (96, 104), (106, 122))):
            p.l(list(pts), (60, 70, 100, 230), 2.4)
        for i in range(3):
            u = (f / FRAMES + i / 3) % 1
            p.a(120 + 50 * u, 96 + i * 18, 16, 6, 180, 350, (255, 255, 255, int(220 * math.sin(math.pi * u))), 3)
    if h["broken"] == "p":  # a leaking pipe
        p.l([(384, 190), (350, 190), (350, 214)], c((170, 176, 190)), 11)
        p.r(340, 208, 360, 218, 3, c((130, 136, 152)))
        for i in range(3):
            u = (f / FRAMES + i / 3) % 1
            p.e(350, 222 + 118 * u, 3.4, 5.4, (110, 190, 240, 235))
    im.alpha_composite(lay)
    if h["broken"] == "l" and not night:  # a dark room, and a bulb that buzzes
        dark = Image.new("RGBA", im.size, (24, 16, 54, 104 if int(f) not in (2, 3, 5) else 74))
        im.alpha_composite(dark)
    if h["broken"] == "l":
        lay = _layer()
        p = Pen(lay)
        on = int(f) in (2, 3, 5)
        x = 232 + 5 * math.sin(t)  # it swings
        if on:
            p.e(x, 42, 34, 34, (255, 240, 170, 60))
        p.l([(232, 0), (x, 30)], (60, 50, 70), 3)
        p.e(x, 42, 11, 13, (255, 240, 170) if on else (120, 116, 110), (60, 50, 70), 2)
        p.l([(x - 6, 36), (x + 6, 48)], (60, 50, 70), 2)
        for i in range(3 if on else 0):
            p.l([(x - 8 + i * 8, 58), (x - 10 + i * 10, 64)], YEL, 2)
        im.alpha_composite(lay)


def front(im: Image.Image, who: str, h: dict[str, Any], night: bool, f: float) -> None:
    lay = _layer()
    p = Pen(lay)
    t = _t(f)
    if h["broken"] == "p":
        p.e(338, 350, 44 + 2 * math.sin(t), 10, (110, 190, 240, 170))
        for i in range(2):  # rings where the drops land
            u = (f / FRAMES + i / 2) % 1
            p.e(350, 351, 6 + 26 * u, 2 + 5 * u, None, (255, 255, 255, int(200 * (1 - u))), 1.6)
        p.e(330, 348, 16, 3, (255, 255, 255, 150))
    _plant(p, h["plant"], h["thirst"], f)
    for i in range(h["trash"]):
        x, y, k = SPOTS[i]
        # the paper, the noodles and the bag stir a little, each in its own time
        _rubbish(p, x + (1.2 * math.sin(t + i * 1.9) if i % 2 else 0), y - 0.9 * max(0.0, math.sin(t + i * 2.4)), k, (i + 3 * h["mix"]) % 9, f)
    if not h["trash"] and h["broken"] == "-" and h["thirst"] == 0 and not night:  # spotless: the floor gleams
        for i, (x, y) in enumerate(((70, 364), (150, 372), (250, 370), (330, 360))):
            s = max(0.0, math.sin(t + i * 1.6)) ** 3
            if s > 0.05:
                p.star(x, y, 3 + 7 * s, (255, 255, 255, int(230 * s)), n=4, inner=0.22)
    if h["trash"] >= 4:
        for i in range(2 + (h["trash"] - 4)):
            x, y = SPOTS[i % h["trash"]][:2]
            a = t + i * 2.3
            fx, fy = x + 20 * math.cos(a) + 5 * math.sin(3 * a), y - 30 + 9 * math.sin(2 * a)
            wing = 1.2 + 1.4 * abs(math.sin(4 * t + i))  # it beats
            p.e(fx - 2.8, fy - 3, 3.2, wing, (255, 255, 255, 190))
            p.e(fx + 2.8, fy - 3, 3.2, wing, (255, 255, 255, 190))
            p.e(fx, fy, 3, 2.4, (*INK, 255))
        for x, y, _ in SPOTS[:2]:  # the smell
            p.l([(x + 4 * math.sin(t + k * 0.9), y - 28 - k * 6) for k in range(5)], (140, 176, 70, 170), 3)
    if h["mouse"]:
        x = 214 + 22 * math.sin(t)
        d = 1 if math.cos(t) >= 0 else -1
        m = (164, 158, 172)
        p.l([(x - d * 18, 376), (x - d * 30, 370 + 3 * math.sin(2 * t)), (x - d * 38, 376)], PNK, 3)
        hop = 2.4 * abs(math.sin(3 * t))
        for s in (-8, 6):  # its feet
            p.e(x + s + 3 * math.sin(6 * t + s), 382, 4, 2.4, PNK)
        p.e(x, 372 - hop * 0.6, 18, 11, m, INK, 2)
        p.e(x + d * 16, 367 - hop, 10, 8, m, INK, 2)
        p.e(x + d * 12, 358, 6, 6, (236, 170, 190), INK, 2)
        p.e(x + d * 19, 366, 1.8, 2, INK)
        p.e(x + d * 26, 369, 2, 2, PNK)
        p.p([(x + d * 24, 372), (x + d * 36, 368), (x + d * 34, 377)], YEL, (200, 140, 30), 1.5)
    im.alpha_composite(lay)


def _plant(p: Pen, size: int, thirst: int, f: float) -> None:
    """Bottom right of the window wall, in a pot: it droops when it's thirsty and flowers when it's loved."""
    x, y = 28.0, 300.0
    green = ((84, 178, 98), (142, 172, 84), (168, 140, 84))[thirst]
    sway = (3.2 * math.sin(_t(f)) + 0.8 * math.sin(2 * _t(f))) * (1 if thirst == 0 else 0.4)
    tall = (22, 38, 52, 60)[size]
    bend = (0, 10, 24)[thirst]
    tip = (x + sway + bend, y - tall + (0, 6, 22)[thirst])
    p.l([(x, y), (x + sway * 0.4, y - tall * 0.5), tip], tuple(int(v * 0.72) for v in green), 4)
    for i in range(1 + size):
        u = 0.35 + 0.6 * i / (1 + size)
        lx, ly = x + sway * u + bend * u * u, y - tall * u + (0, 4, 16)[thirst] * u
        for s in (-1, 1):
            drop = (-6, 4, 14)[thirst] + (1.6 if thirst == 0 else 0.6) * math.sin(_t(f) + i + s)  # the leaves breathe
            p.p([(lx, ly), (lx + s * 9, ly + drop - 7), (lx + s * 20, ly + drop), (lx + s * 9, ly + drop + 5)], green)
    if size >= 2 and thirst < 2:
        for i, (dx, dy) in enumerate(((0, 0), (-13, 16), (13, 20))[: 1 if size == 2 else 3]):
            r = 4 if size == 2 else 6
            for k in range(5):
                a = k * 1.257 + i
                p.e(tip[0] + dx + r * math.cos(a), tip[1] + dy + r * math.sin(a), r * 0.75, r * 0.75, (PNK, YEL, PUR)[i])
            p.e(tip[0] + dx, tip[1] + dy, r * 0.6, r * 0.6, (255, 240, 170))
    if thirst == 2:
        p.p([(x + 22, y + 14), (x + 34, y + 10), (x + 30, y + 18)], (168, 140, 84))
    p.p([(x - 18, y - 2), (x + 18, y - 2), (x + 13, y + 30), (x - 13, y + 30)], (220, 120, 80), (160, 80, 50), 3)
    p.r(x - 21, y - 6, x + 21, y + 4, 3, (236, 140, 96), (160, 80, 50), 2)


def _rubbish(p: Pen, x: float, y: float, k: float, kind: int, f: float) -> None:
    def q(dx: float, dy: float) -> tuple[float, float]:
        return x + dx * k, y + dy * k

    p.e(x, y + 9 * k, 22 * k, 5 * k, (40, 20, 50, 70))
    if kind == 0:  # a banana skin
        for a in (-26, 0, 26):
            p.l([q(0, -12), q(a * 0.5, -2), q(a, 8)], (250, 210, 70), 8 * k)
        p.e(*q(0, -14), 3.4 * k, 3.4 * k, (120, 84, 40))
    elif kind == 1:  # a crushed can
        p.p([q(-13, -18), q(11, -20), q(8, -6), q(14, 8), q(-12, 9), q(-8, -5)], RED, (140, 20, 40), 2)
        p.e(*q(-1, -19), 12 * k, 3.6 * k, (206, 210, 222))
        p.l([q(-7, -4), q(8, -7)], WHITE, 3 * k)
    elif kind == 2:  # a pizza box
        p.p([q(-24, -6), q(20, -10), q(26, 6), q(-20, 10)], (214, 170, 116), (150, 104, 60), 2)
        p.p([q(-22, -8), q(18, -12), q(12, -28), q(-18, -22)], (232, 192, 140), (150, 104, 60), 2)
        p.p([q(-8, -2), q(8, -4), q(2, 6)], YEL)
        p.e(*q(0, 0), 2.4 * k, 2 * k, RED)
    elif kind == 3:  # a ball of paper
        p.p([q(-13, 2), q(-9, -11), q(3, -15), q(13, -7), q(12, 6), q(0, 10)], (246, 246, 252), (176, 180, 200), 2)
        p.l([q(-8, -4), q(0, -8), q(6, 0)], (176, 180, 200), 2)
    elif kind == 4:  # a sock
        p.l([q(-6, -18), q(-5, 2), q(13, 6)], TEA, 12 * k)
        p.l([q(-11, -18), q(-1, -18)], WHITE, 5 * k)
        p.e(*q(14, 6), 4 * k, 5 * k, RED)
    elif kind == 5:  # a fish bone
        p.l([q(-18, 0), q(14, 0)], (236, 240, 248), 3.4 * k)
        for dx in (-10, -2, 6):
            p.l([q(dx, -9), q(dx, 9)], (236, 240, 248), 3 * k)
        p.p([q(12, -9), q(27, 0), q(12, 9)], (236, 240, 248), (170, 176, 196), 2)
        p.e(*q(18, -2), 2 * k, 2 * k, INK)
        p.p([q(-18, 0), q(-27, -8), q(-27, 8)], (236, 240, 248))
    elif kind == 6:  # an apple core
        p.r(x - 5 * k, y - 14 * k, x + 5 * k, y + 6 * k, 3, (250, 240, 196))
        p.e(*q(0, -14), 11 * k, 5 * k, RED)
        p.e(*q(0, 6), 11 * k, 5 * k, RED)
        p.l([q(0, -17), q(3, -24)], (110, 70, 40), 2.6 * k)
    elif kind == 7:  # noodles in a cup, spilled
        p.p([q(-20, -10), q(0, -12), q(2, 8), q(-20, 6)], WHITE, (190, 60, 60), 2)
        for i in range(3):
            p.l([q(0, -6 + i * 5), q(10, -8 + i * 6), q(18, -2 + i * 4), q(26, 2 + i * 3)], (246, 214, 120), 3 * k)
    else:  # a full bag
        p.e(*q(0, -6), 19 * k, 17 * k, (70, 74, 96), (40, 42, 60), 2)
        p.p([q(-6, -20), q(6, -20), q(11, -31), q(-11, -31)], (70, 74, 96), (40, 42, 60), 2)
        p.l([q(-8, -20), q(8, -20)], YEL, 3 * k)
        p.e(*q(-6, -11), 4 * k, 6 * k, (255, 255, 255, 60))


def react(p: Pen, kind: str, f: float) -> None:
    """A chore just done: sweep, pour, mend."""
    t = f / FRAMES
    if kind == "sweep":
        x = 192 + 120 * math.sin(2 * math.pi * t)
        lean = 22 * math.cos(2 * math.pi * t)
        p.l([(x - lean, 226), (x, 338)], (176, 120, 70), 8)
        p.p([(x - 20, 336), (x + 20, 336), (x + 28, 370), (x - 28, 370)], (240, 196, 90), (170, 120, 40), 3)
        for i in range(-2, 3):
            p.l([(x + i * 8, 344), (x + i * 10, 366)], (190, 140, 50), 2)
        for i in range(6):
            u = (t * 2 + i / 6) % 1
            p.e(x + (i - 3) * 16, 366 - 34 * u, 5 + 7 * u, 4 + 5 * u, (255, 255, 255, int(170 * (1 - u))))
    elif kind == "pour":
        p.p([(92, 200), (136, 190), (144, 236), (100, 246)], TEA, (30, 130, 140), 3)
        p.l([(94, 214), (66, 196)], (30, 130, 140), 8)
        p.a(142, 214, 18, 20, -80, 80, (30, 130, 140), 6)
        for i in range(8):
            u = (t * 2 + i / 8) % 1
            p.e(62 - 22 * u + (i % 3) * 5, 204 + 70 * u, 3, 5, (110, 196, 246, 235))
        for i in range(3):
            p.heart(24 + i * 18, 190 - ((t * 60 + i * 20) % 60), 9, (96, 206, 120))
    elif kind == "mend":
        a = -60 + 70 * abs(math.sin(2 * math.pi * t))
        hx, hy = 300.0, 214.0
        ex, ey = hx + 58 * math.cos(math.radians(a - 60)), hy + 58 * math.sin(math.radians(a - 60))
        p.l([(hx, hy), (ex, ey)], (176, 120, 70), 10)
        dx, dy = -math.sin(math.radians(a - 60)), math.cos(math.radians(a - 60))
        p.l([(ex - dx * 20, ey - dy * 20), (ex + dx * 20, ey + dy * 20)], (130, 138, 158), 18)
        if abs(math.sin(2 * math.pi * t)) > 0.8:
            for i in range(6):
                b = i * 1.05
                p.star(340 + 26 * math.cos(b), 190 + 26 * math.sin(b), 8, n=4, inner=0.3)
