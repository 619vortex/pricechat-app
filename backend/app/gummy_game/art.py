"""The bears of the deeper Tamagotchi, drawn smooth and glossy (owner, 2026-12-02: "improve the graphics of the gummy as well"). Used by pet.py's
looks; the old pixel art (sprite.py) stays for when the pet is off. Everything is drawn here with Pillow: no pictures from anywhere.

A bear is a soft gummy shape (ellipses melted together), shaded from its own mask, with a face, a pose, what the community's care made of him
(branch), an outfit, a reaction to the last tap and small marks. He's drawn large, then shrunk."""

from __future__ import annotations

import io
import math
from functools import lru_cache
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

W = 384  # the finished picture
S = 2  # drawn twice as large
FRAMES = 8
RGB = tuple[int, int, int]
INK: RGB = (52, 28, 46)

COLORS: dict[str, tuple[RGB, RGB, RGB]] = {"gummy": ((255, 86, 120), (190, 24, 78), (255, 178, 190)), "baked": ((104, 200, 92), (38, 120, 60), (190, 240, 160))}
BRANCH: dict[str, dict[str, tuple[RGB, RGB, RGB]]] = {
    "gummy": {"foodie": ((255, 138, 76), (206, 72, 24), (255, 208, 160)), "scholar": ((172, 112, 255), (100, 44, 190), (222, 196, 255)),
              "athlete": ((246, 66, 70), (160, 14, 36), (255, 168, 156)), "rascal": ((232, 52, 168), (132, 4, 96), (255, 160, 224)),
              "sweetheart": ((255, 146, 196), (220, 76, 140), (255, 222, 236)), "dreamer": ((122, 146, 255), (58, 70, 184), (206, 218, 255))},
    "baked": {"foodie": ((206, 184, 66), (132, 108, 22), (244, 232, 150)), "scholar": ((62, 186, 170), (16, 108, 100), (170, 236, 222)),
              "athlete": ((158, 222, 46), (84, 142, 10), (220, 250, 150)), "rascal": ((84, 146, 70), (30, 78, 34), (160, 206, 136)),
              "sweetheart": ((140, 226, 172), (58, 154, 102), (216, 252, 230)), "dreamer": ((96, 160, 158), (40, 90, 100), (180, 222, 216))},
}
OTHER = {"gummy": "baked", "baked": "gummy"}
WHITE: RGB = (255, 255, 255)
RED, YEL, PUR, TEA, PNK, GRN, GRY = (236, 64, 82), (255, 206, 72), (124, 88, 206), (72, 196, 206), (255, 140, 190), (86, 186, 96), (150, 156, 176)


class Pen:
    """Drawing in picture coordinates (0..384) on a large layer."""

    def __init__(self, im: Image.Image) -> None:
        self.im, self.d = im, ImageDraw.Draw(im)

    def e(self, cx: float, cy: float, rx: float, ry: float, fill: Any = None, line: Any = None, w: float = 0) -> None:
        self.d.ellipse([(cx - rx) * S, (cy - ry) * S, (cx + rx) * S, (cy + ry) * S], fill=fill, outline=line, width=int(w * S))

    def p(self, pts: list[tuple[float, float]], fill: Any, line: Any = None, w: float = 0) -> None:
        q = [(x * S, y * S) for x, y in pts]
        self.d.polygon(q, fill=fill)
        if line:
            self.d.line([*q, q[0], q[1]], fill=line, width=int(w * S), joint="curve")

    def l(self, pts: list[tuple[float, float]], fill: Any, w: float) -> None:
        q = [(x * S, y * S) for x, y in pts]
        self.d.line(q, fill=fill, width=int(w * S), joint="curve")
        for x, y in (q[0], q[-1]):
            r = w * S / 2
            self.d.ellipse([x - r, y - r, x + r, y + r], fill=fill)

    def a(self, cx: float, cy: float, rx: float, ry: float, t0: float, t1: float, fill: Any, w: float) -> None:
        n = 14
        self.l([(cx + rx * math.cos(math.radians(t0 + (t1 - t0) * i / n)), cy + ry * math.sin(math.radians(t0 + (t1 - t0) * i / n))) for i in range(n + 1)], fill, w)

    def r(self, x0: float, y0: float, x1: float, y1: float, rad: float, fill: Any = None, line: Any = None, w: float = 0) -> None:
        self.d.rounded_rectangle([x0 * S, y0 * S, x1 * S, y1 * S], rad * S, fill=fill, outline=line, width=int(w * S))

    def heart(self, cx: float, cy: float, s: float, fill: Any = RED) -> None:
        pts = []
        for i in range(40):
            t = 2 * math.pi * i / 40
            pts.append((cx + s * 0.06 * 16 * math.sin(t) ** 3, cy - s * 0.06 * (13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t))))
        self.p(pts, fill)
        self.e(cx - s * 0.42, cy - s * 0.38, s * 0.16, s * 0.12, (255, 255, 255, 190))

    def star(self, cx: float, cy: float, s: float, fill: Any = YEL, n: int = 5, inner: float = 0.45, turn: float = -90) -> None:
        self.p([(cx + (s if i % 2 == 0 else s * inner) * math.cos(math.radians(turn + i * 180 / n)),
                 cy + (s if i % 2 == 0 else s * inner) * math.sin(math.radians(turn + i * 180 / n))) for i in range(2 * n)], fill)


def _layer() -> Image.Image:
    return Image.new("RGBA", (W * S, W * S), (0, 0, 0, 0))


def _grad(top: RGB, bottom: RGB) -> Image.Image:
    return ImageOps.colorize(Image.linear_gradient("L").resize((W * S, W * S)), top, bottom)


# --- rooms ---------------------------------------------------------------------------------------------------------------------------------


@lru_cache(maxsize=8)
def _room(who: str, night: bool, boss: bool) -> Image.Image:
    if night:
        top, bot = ((28, 28, 74), (62, 52, 116)) if who == "gummy" else ((18, 40, 60), (36, 74, 84))
    elif boss:
        top, bot = (96, 30, 62), (206, 86, 70)
    else:
        top, bot = ((255, 236, 240), (255, 208, 220)) if who == "gummy" else ((246, 240, 214), (226, 232, 190))
    im = _grad(top, bot).convert("RGBA")
    p = Pen(im)
    for i in range(-1, 9):  # soft wallpaper stripes
        lay = _layer()
        Pen(lay).p([(i * 52, 0), (i * 52 + 22, 0), (i * 52 + 22, 300), (i * 52, 300)], (255, 255, 255, 14 if night or boss else 60))
        im.alpha_composite(lay)
    floor = (92, 74, 140) if night else (120, 44, 60) if boss else (250, 182, 200) if who == "gummy" else (206, 172, 120)
    p.r(-20, 312, 404, 420, 0, floor)
    p.r(-20, 308, 404, 316, 0, tuple(min(255, c + 24) for c in floor))
    # the window
    glass = (40, 44, 104) if night else (255, 150, 110) if boss else (176, 226, 255)
    p.r(34, 44, 118, 140, 10, (255, 255, 255))
    p.r(41, 51, 111, 133, 6, glass)
    if night:
        p.e(92, 74, 13, 13, (255, 240, 190))
        p.e(98, 70, 12, 12, glass)
        for x, y in ((54, 66), (66, 110), (100, 112), (74, 84)):
            p.star(x, y, 4, (255, 250, 220), n=4, inner=0.3)
    elif not boss:
        p.e(66, 100, 14, 9, WHITE)
        p.e(80, 96, 16, 11, WHITE)
        p.e(93, 101, 11, 7, WHITE)
    p.r(74, 48, 78, 136, 0, (255, 255, 255))
    p.r(38, 90, 114, 94, 0, (255, 255, 255))
    if who == "baked":  # the couch he lives on
        c, d = ((96, 76, 160), (70, 54, 124)) if not night else ((62, 52, 116), (44, 38, 88))
        p.r(34, 176, 350, 330, 34, c, d, 4)
        p.r(56, 190, 192, 280, 20, None, d, 3)
        p.r(192, 190, 328, 280, 20, None, d, 3)
        p.r(14, 220, 76, 342, 26, c, d, 4)
        p.r(308, 220, 370, 342, 26, c, d, 4)
        p.r(60, 272, 324, 340, 22, tuple(min(255, x + 16) for x in c), d, 4)
    else:  # a bed with a pulse on the headboard
        c = (255, 255, 255) if not night else (150, 146, 200)
        p.r(60, 196, 324, 340, 36, c, (236, 168, 190) if not night else (104, 98, 160), 4)
        p.l([(92, 226), (130, 226), (142, 206), (156, 244), (168, 226), (292, 226)], (255, 130, 160) if not night else (190, 130, 200), 4)
    return im


def _front(im: Image.Image, who: str, f: int, dead: bool) -> None:
    """The drip, in front of the room and beside him."""
    if who != "gummy" or dead:
        return
    p = Pen(im)
    p.l([(342, 66), (342, 330)], GRY, 5)
    p.l([(322, 330), (362, 330)], GRY, 6)
    p.l([(324, 68), (360, 68)], GRY, 5)
    p.r(328, 78, 358, 132, 9, (255, 255, 255, 235), (210, 214, 228), 2)
    p.r(331, 98, 355, 129, 7, (120, 220, 230))
    p.heart(343, 114, 8, (255, 255, 255))
    p.e(343, 138 + (f % 4) * 7, 2.6, 3.6, (120, 220, 230))
    p.a(316, 170, 27, 60, -10, 120, (210, 214, 228), 3)


# --- the bear --------------------------------------------------------------------------------------------------------------------------------


def _bear(who: str, stage: int, branch: str, eyes: str, mouth: str, arms: str, f: int, colors: tuple[RGB, RGB, RGB], outfit: str = "",
          dead: bool = False, breath: float = 1.0, king: bool = False) -> Image.Image:
    """One bear on a transparent layer."""
    body, deep, light = colors
    b = math.sin(2 * math.pi * f / FRAMES) * breath
    grow = {0: 0.80, 1: 0.90, 2: 1.0, 3: 1.04, 4: 1.08}.get(stage, 1.0)
    wide = 1.18 if branch == "foodie" else 1.06 if branch == "athlete" else 1.0
    hy = 142 + (1 - grow) * 92 - 2.5 * b  # the head sits on a smaller body when he's young
    by, brx, bry = 246 + (1 - grow) * 26, 76 * grow * wide + b, 72 * grow - b
    cx = 192.0
    L, R = {"down": ((-80, 4), (80, 4)), "up": ((-84, -58), (84, -58)), "wave": ((-80, 4), (86, -56 - 10 * math.sin(2 * math.pi * f / 4))),
            "hug": ((-58, 12), (58, 12)), "belly": ((-56, 30), (56, 30)), "mouth": ((-80, 6), (46, -52)), "hip": ((-88, -2), (84, -54)),
            "book": ((-50, 26), (50, 26))}[arms]
    ar = (25, 37) if branch != "athlete" else (32, 39)
    parts: list[tuple[float, float, float, float]] = [(cx - 60, hy - 52, 30, 30), (cx + 60, hy - 52, 30, 30), (cx, hy, 86, 70), (cx, by, brx, bry),
                                                      (cx - 44 * grow, 318, 38, 25), (cx + 44 * grow, 318, 38, 25)]
    for dx, dy in (L, R):
        parts.append((cx + dx * (0.94 if grow < 1 else 1) * wide, by - 22 + dy, *(ar if abs(dy) < 40 else (ar[0], ar[1] - 4))))
        if abs(dy) >= 40:
            parts.append((cx + dx * 0.82 * wide, by - 30 + dy * 0.4, 22, 26))
    m = Image.new("L", (W * S, W * S), 0)
    mp = Pen(m)
    for x, y, rx, ry in parts:
        mp.e(x, y, rx, ry, 255)
    m = m.filter(ImageFilter.GaussianBlur(7 * S / 2)).point(lambda v: 255 if v > 128 else 0).filter(ImageFilter.GaussianBlur(1.2))
    im = _layer()
    im.paste((*tuple(int(c * 0.72) for c in deep), 255), (0, 0), m.filter(ImageFilter.MaxFilter(9)))  # outline
    fillc = _grad(tuple(min(255, int(c * 0.55 + l * 0.45)) for c, l in zip(body, light)), body)
    edge = ImageChops.invert(m.filter(ImageFilter.GaussianBlur(17)))
    shaded = Image.composite(Image.new("RGB", fillc.size, deep), fillc, edge.point(lambda v: min(255, int(v * 1.15))))
    glow = Image.new("L", (W * S, W * S), 0)  # light through the jelly
    gp = Pen(glow)
    gp.e(cx + 14, by + 30, 46, 30, 150)
    gp.e(cx + 18, hy + 26, 50, 24, 110)
    shaded = Image.composite(Image.new("RGB", fillc.size, light), shaded, glow.filter(ImageFilter.GaussianBlur(26)))
    im.paste(shaded, (0, 0), m)
    d = _layer()
    p = Pen(d)
    for sx in (-60, 60):
        p.e(cx + sx, hy - 52, 15, 15, (*light, 190))
    p.e(cx, by + 8, brx * 0.55, bry * 0.60, (*light, 110))
    for sx in (-46, 46):  # foot pads
        p.e(cx + sx * grow, 322, 19, 11, (*light, 170))
        for k in (-1, 0, 1):
            p.e(cx + sx * grow + k * 11, 304, 4.4, 4, (*light, 170))
    p.e(cx, hy + 22, 36, 26, (*light, 200))  # muzzle
    for x, y, rx, ry in ((cx - 42, hy - 38, 22, 11), (cx - 74, hy - 64, 8, 5), (cx + 48, hy - 66, 8, 5), (cx - 40, by - 30, 9, 16)):
        p.e(x, y, rx, ry, (255, 255, 255, 165))
    p.e(cx - 14, hy - 49, 6, 4, (255, 255, 255, 150))
    d.putalpha(ImageChops.multiply(d.filter(ImageFilter.GaussianBlur(2.2)).getchannel("A"), m))
    im.alpha_composite(d)
    _face(im, cx, hy, eyes, mouth, f, dead)
    if branch:
        _branch(im, cx, hy, by, brx, bry, stage, branch, f)
    if outfit:
        _outfit(im, cx, hy, by, outfit, f)
    if king:  # the League's day winner
        lay = _layer()
        _crown(Pen(lay), cx, hy - 74, f)
        im.alpha_composite(lay)
    return im


def _face(im: Image.Image, cx: float, hy: float, eyes: str, mouth: str, f: int, dead: bool) -> None:
    lay = _layer()
    p = Pen(lay)
    ink = (*INK, 255)
    ex, ey = 33, hy - 6
    if eyes == "open" and f == FRAMES - 2:
        eyes = "closed"  # a blink
    for s in (-1, 1):
        x = cx + s * ex
        if eyes in ("open", "big", "sad", "sly", "hungry"):
            r = 13 if eyes != "big" else 16
            p.e(x, ey, r, r + 2, ink)
            look = 3 if eyes == "hungry" else 0
            p.e(x - 4, ey - 5 + look, 5, 5.4, WHITE)
            p.e(x + 5, ey + 5, 2.4, 2.4, (255, 255, 255, 220))
            if eyes == "sad":
                p.l([(x - s * 14, ey - 19), (x + s * -0 + s * 10, ey - 13 - 0)], ink, 4) if False else p.l([(x + s * 14, ey - 16), (x - s * 10, ey - 24)], ink, 4)
                p.e(x + s * 2, ey + 11 + (f % 4) * 2, 4, 5, (150, 214, 255, 230))
            if eyes == "sly":
                p.l([(x + s * 14, ey - 24), (x - s * 12, ey - 14)], ink, 5)
        elif eyes == "closed":
            p.a(x, ey - 3, 13, 9, 15, 165, ink, 4.5)
        elif eyes == "happy":
            p.a(x, ey + 5, 13, 13, 200, 340, ink, 5)
        elif eyes == "half":
            p.e(x, ey, 13, 14, ink)
            p.e(x - 4, ey + 3, 4, 4, WHITE)
            p.p([(x - 18, ey - 18), (x + 18, ey - 18), (x + 18, ey - 1), (x - 18, ey - 1)], (0, 0, 0, 0))
            p.l([(x - 15, ey - 2), (x + 15, ey - 2)], ink, 5)
        elif eyes == "heart":
            p.heart(x, ey, 16 + (f % 2) * 2, (*RED, 255))
        elif eyes == "x":
            p.l([(x - 10, ey - 10), (x + 10, ey + 10)], ink, 5.5)
            p.l([(x + 10, ey - 10), (x - 10, ey + 10)], ink, 5.5)
        elif eyes == "dizzy":
            p.l([(x + t * 0.34 * math.cos(t * 0.45 + f * 0.8), ey + t * 0.34 * math.sin(t * 0.45 + f * 0.8)) for t in range(0, 40, 2)], ink, 3.4)
    p.e(cx, hy + 12, 9, 6.5, ink)  # nose
    p.e(cx - 3, hy + 10, 3, 2, (255, 255, 255, 200))
    my = hy + 27
    if mouth == "smile":
        p.a(cx - 9, my - 4, 9, 8, 10, 170, ink, 4)
        p.a(cx + 9, my - 4, 9, 8, 10, 170, ink, 4)
    elif mouth == "open":
        o = 10 + 3 * (f % 2)
        p.e(cx, my + 4, 14, o, ink)
        p.e(cx, my + 8 + o * 0.2, 9, o * 0.45, (236, 96, 120))
    elif mouth == "chew":
        p.e(cx + (f % 2) * 4 - 2, my + 3, 9, 4 + 4 * (f % 2), ink)
    elif mouth == "o":
        p.e(cx, my + 3, 6, 7, ink)
    elif mouth == "sad":
        p.a(cx, my + 12, 13, 10, 200, 340, ink, 4)
    elif mouth == "wavy":
        p.l([(cx + x, my + 4 + 4 * math.sin(x / 3.2 + f)) for x in range(-18, 19, 2)], ink, 4)
    elif mouth == "tongue":
        p.a(cx, my - 5, 17, 13, 10, 170, ink, 4)
        p.e(cx + 6, my + 9, 8, 9, (240, 96, 122))
    elif mouth == "grin":
        p.d.pieslice([(cx - 20) * S, (my - 14) * S, (cx + 20) * S, (my + 16) * S], 0, 180, fill=ink)
        p.d.pieslice([(cx - 15) * S, (my - 10) * S, (cx + 15) * S, (my + 8) * S], 0, 180, fill=(255, 255, 255))
    if not dead:
        for s in (-1, 1):
            p.e(cx + s * 60, hy + 17, 13, 8, (255, 110, 130, 90))
    im.alpha_composite(lay)


def _branch(im: Image.Image, cx: float, hy: float, by: float, brx: float, bry: float, stage: int, branch: str, f: int) -> None:
    lay = _layer()
    p = Pen(lay)
    if branch == "foodie":
        p.p([(cx - 42, by - 48), (cx + 42, by - 48), (cx + 30, by + 14), (cx, by + 34), (cx - 30, by + 14)], (255, 255, 255, 240), (226, 120, 120), 3)
        for x in (-22, 0, 22):
            p.l([(cx + x, by - 46), (cx + x, by + 14)], (240, 150, 150, 170), 3)
        p.l([(cx - 12, by - 16), (cx - 12, by + 12)], GRY, 5)
        p.l([(cx + 12, by - 16), (cx + 12, by + 12)], GRY, 5)
        p.e(cx + 12, by - 18, 7, 9, GRY)
    elif branch == "scholar":
        for s in (-1, 1):
            p.e(cx + s * 33, hy - 6, 23, 22, (255, 255, 255, 60), (*INK, 255), 4)
        p.l([(cx - 10, hy - 8), (cx + 10, hy - 8)], (*INK, 255), 4)
        p.p([(cx - 56, hy - 66), (cx, hy - 86), (cx + 56, hy - 66), (cx, hy - 48)], (54, 46, 92))
        p.r(cx - 30, hy - 66, cx + 30, hy - 48, 6, (70, 60, 116))
        sway = 4 * math.sin(2 * math.pi * f / FRAMES)
        p.l([(cx + 50, hy - 66), (cx + 56 + sway, hy - 36)], YEL, 4)
        p.e(cx + 56 + sway, hy - 33, 6, 7, YEL)
    elif branch == "athlete":
        p.a(cx, hy - 20, 84, 40, 196, 344, RED, 15)
        p.a(cx, hy - 20, 84, 40, 196, 344, WHITE, 4)
        p.p([(cx - 30, by - 56), (cx - 18, by - 56), (cx, by - 10), (cx + 18, by - 56), (cx + 30, by - 56), (cx, by + 8)], (70, 110, 220, 235))
        p.e(cx, by + 12, 17, 17, YEL, (214, 150, 20), 3)
        p.star(cx, by + 12, 10, (255, 246, 190))
    elif branch == "rascal":
        for i, x in enumerate((-20, 0, 20)):
            p.p([(cx + x - 14, hy - 56), (cx + x + (i - 1) * 8, hy - 100 - (6 if i == 1 else 0) + 2 * (f % 2)), (cx + x + 14, hy - 56)], (110, 60, 210))
        p.r(cx - 34, hy - 64, cx + 34, hy - 52, 6, (84, 40, 170))
        p.p([(cx - 12, hy + 32), (cx - 6, hy + 44), (cx, hy + 32)], WHITE)
        p.r(cx - 60, by - 54, cx + 60, by - 42, 6, (40, 34, 52))
        for x in range(-48, 49, 24):
            p.star(cx + x, by - 48, 6, (220, 224, 236), n=4, inner=0.4)
    elif branch == "sweetheart":
        beat = 1 + 0.12 * math.sin(2 * math.pi * f / 4)
        p.heart(cx, by + 4, 27 * beat, (*RED, 255))
        for s in (-1, 1):
            p.p([(cx + 52, hy - 60), (cx + 52 + s * 26, hy - 76), (cx + 52 + s * 26, hy - 44)], PNK, (214, 70, 130), 3)
        p.e(cx + 52, hy - 60, 8, 9, (255, 170, 206), (214, 70, 130), 3)
    elif branch == "dreamer":
        p.e(cx, by + 4, 25, 25, (255, 236, 160))
        p.e(cx + 10, by - 2, 21, 21, (*BRANCH["gummy"]["dreamer"][0], 255))
        for i, (x, y) in enumerate(((-98, -70), (96, -78), (-110, 20), (112, 10))):
            p.star(cx + x, hy + y + 4 * math.sin(2 * math.pi * (f + i * 2) / FRAMES), 9, (255, 246, 196), n=4, inner=0.28)
    if stage >= 4:
        _crown(p, cx, hy - (92 if branch in ("scholar", "rascal") else 66), f)
    im.alpha_composite(lay)


def _crown(p: Pen, cx: float, y: float, f: int) -> None:
    p.p([(cx - 34, y + 8), (cx - 40, y - 26), (cx - 18, y - 8), (cx, y - 34), (cx + 18, y - 8), (cx + 40, y - 26), (cx + 34, y + 8)], YEL, (206, 146, 20), 3)
    for x, c in ((-20, RED), (0, TEA), (20, RED)):
        p.e(cx + x, y, 4.5, 4.5, c)
    if f % 4 < 2:
        p.star(cx + 34, y - 28, 8, WHITE, n=4, inner=0.25)


def _outfit(im: Image.Image, cx: float, hy: float, by: float, outfit: str, f: int) -> None:
    lay = _layer()
    p = Pen(lay)
    sw = 3 * math.sin(2 * math.pi * f / FRAMES)
    if outfit == "flower":
        for i, t in enumerate(range(200, 345, 24)):
            x, y = cx + 78 * math.cos(math.radians(t)), hy - 16 + 52 * math.sin(math.radians(t))
            p.e(x, y + 7, 9, 5, GRN)
            for k in range(5):
                p.e(x + 7 * math.cos(k * 1.257), y + 7 * math.sin(k * 1.257), 6, 6, (PNK, WHITE, (255, 190, 90))[i % 3])
            p.e(x, y, 5, 5, YEL)
    elif outfit == "scarf":
        p.r(cx - 64, by - 66, cx + 64, by - 42, 12, RED, (160, 24, 46), 3)
        for x in range(-52, 60, 26):
            p.r(cx + x - 5, by - 65, cx + x + 5, by - 43, 3, (255, 220, 224))
        p.p([(cx + 24, by - 48), (cx + 50, by - 48), (cx + 54 + sw, by + 14), (cx + 26 + sw, by + 14)], RED, (160, 24, 46), 3)
    elif outfit == "nightcap":
        p.p([(cx - 64, hy - 50), (cx + 10, hy - 106), (cx + 90 + sw, hy - 74), (cx + 64, hy - 50)], PUR, (80, 50, 150), 3)
        p.r(cx - 72, hy - 60, cx + 72, hy - 40, 10, (238, 232, 255))
        p.e(cx + 92 + sw, hy - 68, 13, 13, (238, 232, 255))
    elif outfit == "wizard":
        p.p([(cx - 56, hy - 52), (cx + 6 + sw, hy - 138), (cx + 56, hy - 52)], (74, 60, 170), (46, 36, 112), 3)
        p.e(cx, hy - 52, 78, 13, (74, 60, 170), (46, 36, 112), 3)
        p.star(cx - 10, hy - 72, 10)
        p.star(cx + 12, hy - 98, 7)
        p.star(cx + 22, hy - 66, 6)
    elif outfit == "crown":
        _crown(p, cx, hy - 66, f)
    elif outfit == "apron":
        p.p([(cx - 34, by - 46), (cx + 34, by - 46), (cx + 50, by + 50), (cx - 50, by + 50)], (255, 255, 255, 245), (210, 190, 200), 3)
        p.heart(cx, by + 2, 18)
        for s in (-1, 1):
            p.l([(cx + s * 34, by - 44), (cx + s * 50, by - 68)], (230, 220, 226), 5)
    elif outfit == "headphones":
        p.a(cx, hy - 8, 96, 82, 190, 350, (48, 44, 66), 11)
        for s in (-1, 1):
            p.r(cx + s * 94 - 15, hy - 22, cx + s * 94 + 15, hy + 24, 12, PUR, (48, 44, 66), 3)
        if f % 4 < 2:
            p.l([(cx + 122, hy - 60), (cx + 122, hy - 82), (cx + 134, hy - 86)], (48, 44, 66), 4)
            p.e(cx + 118, hy - 58, 6, 5, (48, 44, 66))
    elif outfit == "tie":
        p.p([(cx - 12, by - 60), (cx + 12, by - 60), (cx + 6, by - 46), (cx + 16, by + 8), (cx, by + 24), (cx - 16, by + 8), (cx - 6, by - 46)], RED, (160, 24, 46), 3)
    elif outfit == "whistle":
        p.a(cx, by - 66, 44, 42, 20, 160, YEL, 4)
        p.e(cx, by - 18, 13, 11, (226, 230, 240), (120, 126, 146), 3)
        p.r(cx, by - 29, cx + 24, by - 18, 3, (226, 230, 240), (120, 126, 146), 3)
    elif outfit == "chefhat":
        for x, r in ((-34, 24), (0, 31), (34, 24)):
            p.e(cx + x, hy - 92, r, r, WHITE, (222, 216, 226), 3)
        p.r(cx - 52, hy - 92, cx + 52, hy - 48, 8, WHITE)
        p.l([(cx - 50, hy - 52), (cx + 50, hy - 52)], (222, 216, 226), 5)
    elif outfit == "shades":
        for s in (-1, 1):
            p.r(cx + s * 34 - 27, hy - 24, cx + s * 34 + 27, hy + 12, 13, (26, 22, 38))
            p.l([(cx + s * 34 - 14, hy + 2), (cx + s * 34 + 2, hy - 16)], (120, 120, 160), 4)
        p.l([(cx - 10, hy - 12), (cx + 10, hy - 12)], (26, 22, 38), 6)
    elif outfit == "cape":
        for s in (-1, 1):
            p.p([(cx + s * 46, by - 62), (cx + s * 66, by - 58), (cx + s * (124 + sw), by + 66), (cx + s * 84, by + 54)], RED, (160, 24, 46), 3)
        p.r(cx - 50, by - 68, cx + 50, by - 54, 7, RED, (160, 24, 46), 3)
        p.e(cx, by - 60, 9, 9, YEL, (206, 146, 20), 3)
    elif outfit == "champ_belt":
        p.r(cx - 78, by + 4, cx + 78, by + 30, 10, (44, 36, 60), (20, 16, 30), 3)
        p.e(cx, by + 17, 31, 25, YEL, (206, 146, 20), 4)
        p.star(cx, by + 17, 17, (255, 250, 214))
        for s in (-1, 1):
            p.e(cx + s * 52, by + 17, 12, 11, YEL, (206, 146, 20), 3)
    elif outfit == "champ_laurel":
        for s in (-1, 1):
            for i in range(7):
                t = math.radians(-90 + s * (24 + i * 19))
                x, y = cx + 94 * math.cos(t), hy - 2 + 70 * math.sin(t)
                p.e(x, y, 11, 6.5, (246, 196, 60), (190, 136, 20), 2.4)
                p.e(x + 5 * s, y + 7, 7, 4.5, (255, 226, 130))
        p.star(cx, hy - 76, 11 + 1.5 * math.sin(2 * math.pi * f / FRAMES), (255, 250, 214))
    elif outfit == "champ_medal":
        p.p([(cx - 42, by - 64), (cx - 20, by - 64), (cx + 8, by - 10), (cx - 8, by - 10)], RED)
        p.p([(cx + 42, by - 64), (cx + 20, by - 64), (cx - 8, by - 10), (cx + 8, by - 10)], (60, 110, 220))
        p.e(cx, by + 20, 38, 38, YEL, (206, 146, 20), 5)
        p.e(cx, by + 20, 28, 28, (255, 226, 130))
        p.star(cx, by + 20, 19, (206, 146, 20))
    elif outfit == "champ_robe":
        for s in (-1, 1):
            p.p([(cx + s * 22, by - 66), (cx + s * 62, by - 60), (cx + s * (100 + sw), by + 70), (cx + s * 42, by + 74)], (122, 40, 140), (78, 20, 96), 3)
            p.p([(cx + s * 16, by - 68), (cx + s * 32, by - 66), (cx + s * 50, by + 74), (cx + s * 34, by + 74)], WHITE)
            for i in range(4):
                p.e(cx + s * (26 + i * 5), by - 42 + i * 32, 3, 5, INK)
        p.e(cx, by - 58, 10, 10, YEL, (206, 146, 20), 3)
    elif outfit == "party":
        p.p([(cx - 36, hy - 54), (cx, hy - 126), (cx + 36, hy - 54)], TEA, (30, 130, 150), 3)
        for x, y, c in ((-12, -70, PNK), (10, -64, YEL), (2, -92, WHITE)):
            p.e(cx + x, hy + y, 6, 6, c)
        p.star(cx, hy - 126, 14, YEL)
    elif outfit == "moustache":
        for s in (-1, 1):
            p.p([(cx, hy + 20), (cx + s * 20, hy + 16), (cx + s * 42, hy + 24), (cx + s * 52, hy + 10), (cx + s * 44, hy + 34), (cx + s * 18, hy + 34)], (62, 38, 26))
    im.alpha_composite(lay)


# --- reactions and marks --------------------------------------------------------------------------------------------------------------------------


def _food(p: Pen, x: float, y: float, bites: int) -> None:
    p.e(x, y, 28, 28, (255, 255, 255, 235))
    p.e(x, y, 25, 25, (226, 160, 84), (160, 98, 40), 3)
    p.e(x, y, 21, 20, PNK)
    p.e(x, y, 8, 8, (255, 232, 238))
    for i in range(9):
        t = i * 0.7
        p.l([(x + 14 * math.cos(t), y + 14 * math.sin(t)), (x + 14 * math.cos(t) + 3, y + 14 * math.sin(t) + 2)], (WHITE, TEA, YEL)[i % 3], 2.4)
    for k in range(bites):  # bites are cut out of the layer
        p.d.ellipse([(x - 34 + k * 17) * S, (y - 34 + (k % 2) * 14) * S, (x - 4 + k * 17) * S, (y - 6 + (k % 2) * 14) * S], fill=(0, 0, 0, 0))


def _react(im: Image.Image, react: str, f: int) -> None:
    lay = _layer()
    p = Pen(lay)
    t = f / FRAMES
    if react in ("eat", "yum"):
        _food(p, 192 + max(0, 70 - f * 16), 190 + max(0, 8 - f), min(3, f // 2))
        for i in range(f):
            p.e(176 + (i * 23) % 60, 214 + (i * 13 + f * 5) % 40, 3, 3, (226, 160, 84))
        if react == "yum":
            for i, x in enumerate((46, 110, 284, 338)):
                p.heart(x, 150 - ((f * 14 + i * 30) % 120), 15 + i % 2 * 5)
    elif react == "yuck":
        _food(p, 300, 226, 1)
        for i in range(3):
            p.l([(286 + i * 14, 190 - (f % 4) * 3), (290 + i * 14, 178 - (f % 4) * 3), (284 + i * 14, 166 - (f % 4) * 3)], (130, 190, 80, 230), 4)
        p.star(80, 110, 18 + 3 * (f % 2), (120, 180, 70), n=7, inner=0.6, turn=f * 12)
    elif react == "play":
        bx, by = 60 + 264 * t, 300 - abs(math.sin(math.pi * 2 * t)) * 190
        p.e(bx, by, 24, 24, RED, (150, 20, 40), 3)
        p.a(bx, by, 24, 12, 0, 180, WHITE, 5)
        for i in range(3):
            p.star((bx + 60 + i * 40) % 384, (by + i * 47) % 220 + 20, 11)
    elif react == "heal":
        for i, x in enumerate((52, 106, 280, 334)):
            y = 250 - ((f * 22 + i * 55) % 200)
            p.r(x - 5, y - 15, x + 5, y + 15, 3, (60, 200, 140))
            p.r(x - 15, y - 5, x + 15, y + 5, 3, (60, 200, 140))
        p.l([(252, 96), (284, 122)], (250, 220, 190), 16)
        p.l([(262, 104), (274, 114)], (240, 190, 150), 12)
    elif react == "read":
        p.p([(120, 262), (190, 276), (190, 330), (120, 316)], WHITE, (90, 60, 150), 4)
        p.p([(264, 262), (194, 276), (194, 330), (264, 316)], WHITE, (90, 60, 150), 4)
        for i in range(3):
            p.l([(132, 280 + i * 12), (180, 290 + i * 12)], (190, 180, 214), 3)
            p.l([(252, 280 + i * 12), (204, 290 + i * 12)], (190, 180, 214), 3)
        for i, (x, s) in enumerate(((300, "a"), (330, "b"), (64, "c"))):
            y = 190 - ((f * 14 + i * 44) % 150)
            p.star(x, y, 13, YEL) if i % 2 == 0 else p.e(x, y, 10, 10, None, PUR, 5)
    elif react == "gym":
        y = 214 - 62 * (0.5 - 0.5 * math.cos(2 * math.pi * t))
        p.l([(60, y), (324, y)], (120, 126, 146), 9)
        for s in (-1, 1):
            p.r(192 + s * 134 - 13, y - 36, 192 + s * 134 + 13, y + 36, 8, (60, 56, 80))
            p.r(192 + s * 112 - 9, y - 26, 192 + s * 112 + 9, y + 26, 6, PUR)
        for i in range(3):
            p.e(120 + i * 70, 70 + ((f * 9 + i * 20) % 60), 5, 7, (120, 206, 250))
    elif react == "wash":
        for i in range(13):
            x, y = 40 + (i * 71) % 310, 340 - ((f * 34 + i * 59) % 310)
            r = 9 + (i * 5) % 14
            p.e(x, y, r, r, (214, 240, 255, 110), (255, 255, 255, 230), 2.5)
            p.e(x - r * 0.35, y - r * 0.35, r * 0.25, r * 0.25, (255, 255, 255, 240))
        for x, y, r in ((150, 70, 24), (190, 58, 30), (230, 70, 24), (206, 84, 22), (170, 84, 22)):
            p.e(x, y, r, r, (255, 255, 255, 245))
    elif react == "cuddle":
        for i, x in enumerate((44, 96, 150, 238, 292, 340)):
            p.heart(x, 280 - ((f * 26 + i * 67) % 250), 16 + (i % 3) * 5, (RED, PNK, (255, 110, 150))[i % 3])
        p.heart(192, 262, 34 + 4 * math.sin(2 * math.pi * t * 2))
    elif react == "nap":
        p.r(84, 238, 300, 350, 26, (130, 110, 214), (90, 72, 170), 4)
        p.r(84, 238, 300, 264, 13, (238, 232, 255))
        for x, y in ((120, 296), (168, 318), (214, 290), (262, 314)):
            p.star(x, y, 10, (255, 236, 160))
        for i in range(3):
            if f // 2 >= i:
                _z(p, 286 + i * 26, 96 - i * 26, 12 + i * 5)
    elif react == "zap":
        for x in ((60, 318) if f % 2 == 0 else (44, 336)):
            p.p([(x, 60), (x + 26, 60), (x + 8, 106), (x + 30, 106), (x - 8, 180), (x + 2, 124), (x - 16, 124)], YEL, (214, 150, 20), 3)
    elif react == "pose":
        for i, (x, y) in enumerate(((50, 70), (330, 60), (40, 230), (344, 210), (200, 34), (110, 40))):
            p.star(x, y, 9 + 9 * abs(math.sin(math.pi * (t + i / 6))), (255, 240, 180), n=4, inner=0.25)
        if f in (2, 3):
            lay.alpha_composite(Image.new("RGBA", lay.size, (255, 255, 255, 70)))
    elif react == "faint":
        for i in range(4):
            a = 2 * math.pi * (t + i / 4)
            p.star(192 + 84 * math.cos(a), 84 + 22 * math.sin(a), 13)
    im.alpha_composite(lay)


def _z(p: Pen, x: float, y: float, s: float) -> None:
    p.l([(x - s / 2, y - s / 2), (x + s / 2, y - s / 2), (x - s / 2, y + s / 2), (x + s / 2, y + s / 2)], (255, 255, 255, 240), max(3, s / 5))


def _marks(im: Image.Image, marks: str, f: int, night: bool) -> None:
    lay = _layer()
    p = Pen(lay)
    t = 2 * math.pi * f / FRAMES
    for m in marks:
        if m == "d":  # needs a bath
            for i in range(3):
                a = t + i * 2.1
                x, y = 192 + 112 * math.cos(a), 130 + 46 * math.sin(a * 2)
                p.e(x, y, 5, 4, (*INK, 255))
                p.e(x - 4, y - 6, 5, 3, (255, 255, 255, 180))
                p.e(x + 4, y - 6, 5, 3, (255, 255, 255, 180))
            for x, y, r in ((150, 250, 15), (236, 274, 11), (160, 120, 9)):
                p.e(x, y, r, r * 0.7, (110, 80, 50, 120))
            for i in range(3):
                p.l([(96 + i * 22, 70 - 4 * math.sin(t + i)), (102 + i * 22, 56), (96 + i * 22, 42)], (130, 170, 70, 190), 4)
        elif m == "c":  # birthday cake
            p.r(18, 300, 116, 352, 10, PNK, (214, 70, 130), 3)
            p.r(18, 300, 116, 318, 9, WHITE)
            for x in (34, 58, 82, 104):
                p.e(x, 318, 8, 8, WHITE)
            for i, x in enumerate((42, 67, 92)):
                p.r(x - 4, 276, x + 4, 300, 2, (TEA, YEL, PUR)[i])
                p.e(x + math.sin(t + i), 268, 5, 8, (255, 170, 60))
                p.e(x, 270, 2.4, 4, (255, 240, 170))
            for i in range(14):
                p.r((i * 53) % 384, (i * 37 + f * 12) % 300, (i * 53) % 384 + 6, (i * 37 + f * 12) % 300 + 9, 1, (RED, TEA, YEL, PUR, GRN)[i % 5])
        elif m == "s":  # sticky fever
            for i, x in enumerate((132, 170, 222, 254)):
                p.l([(x, 196), (x, 222 + 10 * math.sin(t + i))], (255, 190, 60, 220), 9)
            p.l([(206, 172), (262, 156)], WHITE, 7)
            p.l([(244, 161), (264, 155)], RED, 7)
        elif m == "z":  # sugar crash
            for x in (64, 322):
                p.l([(x + k * 0.5 * math.cos(k * 0.4 + t), 90 + k * 0.5 * math.sin(k * 0.4 + t)) for k in range(0, 46, 2)], PNK, 4)
        elif m == "h":  # hiccups
            for i in range(4):
                k = (f + i * 2) % FRAMES
                p.e(240 + i * 12, 180 - k * 17, 6 + k, 6 + k, (200, 236, 255, 120), (255, 255, 255, 230), 2.5)
        elif m == "n":  # sniffles
            p.e(192, 154, 13, 9, (255, 80, 90, 220))
            p.l([(184, 162), (184, 172 + 6 * (f % 3))], (150, 210, 120, 230), 6)
            p.r(252, 180, 304, 216, 8, (255, 255, 255, 240), (214, 214, 230), 2)
        elif m == "w":  # wobbles
            for x in (58, 326):
                for y in (150, 200, 250):
                    p.a(x + 5 * math.sin(t + y), y, 9, 20, 290 if x < 192 else 110, 430 if x < 192 else 250, (255, 255, 255, 220), 5)
        elif m in "123456":  # what he's dreaming of
            p.e(274, 48, 70, 36, (255, 255, 255, 240))
            p.e(224, 62, 34, 22, (255, 255, 255, 240))
            p.e(322, 64, 30, 20, (255, 255, 255, 240))
            p.e(232, 96, 9, 8, (255, 255, 255, 230))
            p.e(220, 114, 5, 5, (255, 255, 255, 220))
            y = 50 + 3 * math.sin(t)
            if m == "1":
                _food(p, 274, y, 0)
            elif m == "2":
                p.star(274, y, 25)
                p.star(314, y + 10, 10)
            elif m == "3":
                p.heart(274, y, 25)
            elif m == "4":
                p.r(246, y - 20, 302, y + 20, 5, PUR)
                p.r(252, y - 15, 296, y + 15, 3, WHITE)
                p.l([(260, y - 5), (288, y - 5)], GRY, 3)
                p.l([(260, y + 5), (282, y + 5)], GRY, 3)
            elif m == "5":
                p.l([(264, y - 22), (264, y + 8), (292, y + 14)], RED, 18)
                p.l([(256, y - 22), (272, y - 22)], WHITE, 7)
            else:
                p.a(274, y + 6, 34, 18, 0, 180, TEA, 14)
                p.e(274, y - 8, 10, 10, (200, 236, 255), TEA, 2)
        elif m == "Z":
            for i in range(3):
                if (f // 2) >= i:
                    _z(p, 284 + i * 25, 112 - i * 26, 13 + i * 5)
        elif m == "B":  # a boss in the shadows
            y = 96 + 8 * math.sin(t)
            p.e(316, y, 54, 60, (50, 16, 46, 225))
            for i in range(4):
                p.e(276 + i * 27, y + 52, 15, 20, (50, 16, 46, 225))
            for s in (-1, 1):
                p.p([(316 + s * 10, y - 4), (316 + s * 32, y - 18), (316 + s * 28, y + 6)], (255, 226, 80))
            p.l([(292 + i * 8, y + 24 + (i % 2) * 9) for i in range(7)], (255, 240, 240), 4)
    im.alpha_composite(lay)


# --- one picture ------------------------------------------------------------------------------------------------------------------------------------

# eyes, mouth, arms
FACE: dict[str, tuple[str, str, str]] = {
    "ok": ("open", "smile", "down"), "happy": ("happy", "grin", "wave"), "hungry": ("hungry", "open", "belly"), "sad": ("sad", "sad", "down"),
    "sick": ("half", "wavy", "belly"), "boss": ("sly", "grin", "up"), "sleeping": ("closed", "smile", "belly"), "napping": ("closed", "o", "belly"),
    "dead": ("x", "wavy", "down")}
REACT: dict[str, tuple[str, str, str]] = {
    "eat": ("happy", "chew", "mouth"), "yum": ("heart", "open", "mouth"), "yuck": ("dizzy", "tongue", "hip"), "play": ("big", "open", "up"),
    "heal": ("happy", "smile", "down"), "read": ("open", "o", "book"), "gym": ("sly", "wavy", "up"), "wash": ("closed", "grin", "wave"),
    "cuddle": ("happy", "smile", "hug"), "nap": ("closed", "o", "belly"), "zap": ("big", "o", "up"), "pose": ("sly", "grin", "hip"), "faint": ("dizzy", "wavy", "up")}
BAKED_EYES = {"open": "half", "hungry": "half"}


def colors_of(who: str, branch: str, dead: bool) -> tuple[RGB, RGB, RGB]:
    if dead:
        return ((206, 210, 224), (140, 146, 170), (244, 246, 252))
    return BRANCH[who].get(branch) or COLORS[who]


def bear_layer(who: str, stage: int, cond: str, f: int, outfit: str = "", branch: str = "", react: str = "", marks: str = "") -> Image.Image:
    eyes, mouth, arms = REACT.get(react) or FACE.get(cond, FACE["ok"])
    if who == "baked":
        eyes = BAKED_EYES.get(eyes, eyes)
    dead = cond == "dead"
    calm = cond in ("sleeping", "napping", "dead") or react == "nap"
    b = _bear(who, stage, branch, eyes, mouth, arms, f, colors_of(who, branch, dead), outfit, dead, 0.6 if calm else 1.4, "K" in marks)
    if react == "faint":
        b = b.rotate([0, 12, 40, 70, 78, 78, 60, 20][f], resample=Image.BICUBIC, center=(192 * S, 300 * S))
    elif react == "play" or cond == "happy" and not react:
        lift = int(abs(math.sin(2 * math.pi * f / FRAMES)) * (26 if react else 12) * S)
        b = ImageChops.offset(b, 0, -lift)
    elif "w" in marks:
        b = b.rotate(5 * math.sin(2 * math.pi * f / 4), resample=Image.BICUBIC, center=(192 * S, 320 * S))
    elif react in ("pose", "cuddle", "wash"):
        b = b.rotate(4 * math.sin(2 * math.pi * f / FRAMES), resample=Image.BICUBIC, center=(192 * S, 320 * S))
    elif "h" in marks and f in (2, 6):
        b = ImageChops.offset(b, 0, -9 * S)
    return b


def frame(who: str, stage: int, cond: str, f: int, kiwi: bool = False, outfit: str = "", visitor: bool = False, branch: str = "", react: str = "",
          marks: str = "") -> Image.Image:
    night = cond == "sleeping"
    im = _room(who, night, cond == "boss").copy()
    sh = _layer()
    Pen(sh).e(192, 338, 104, 15, (40, 20, 50, 90))
    im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(8)))
    if cond == "boss" and not react:
        _marks(im, "B", f, night)
    if visitor:
        v = _bear(OTHER[who], 1, "", "happy", "smile", "wave", (f + 3) % FRAMES, COLORS[OTHER[who]])
        v = v.resize((int(W * S * 0.42),) * 2, Image.LANCZOS)
        im.alpha_composite(v, (int(W * S * 0.645), int(W * S * 0.52)))
    im.alpha_composite(bear_layer(who, stage, cond, f, outfit, branch, react, marks))
    _front(im, who, f, cond == "dead")
    if react:
        _react(im, react, f)
    if cond in ("sleeping", "napping") and not react and not any(c in "123456" for c in marks):
        marks += "Z"
    _marks(im, "".join(c for c in marks if not (react and c in "szhnw123456")), f, night)
    if cond == "dead":
        p = Pen(im)
        p.e(192, 44, 46, 11, None, YEL, 6)
    if kiwi:
        p = Pen(im)
        p.e(352, 354, 22, 22, (122, 84, 52))
        p.e(352, 354, 18, 18, (150, 206, 80))
        p.e(352, 354, 6, 6, (240, 248, 214))
        for i in range(9):
            p.e(352 + 11 * math.cos(i * 0.7), 354 + 11 * math.sin(i * 0.7), 1.8, 1.8, INK)
    return im.convert("RGB").resize((W, W), Image.LANCZOS)


def encode(frames: list[Image.Image], ms: int) -> bytes:
    """An animated GIF with one palette for all frames (no flicker between them)."""
    small = [f.resize((f.width // 4, f.height // 4)) for f in frames]
    sheet = Image.new("RGB", (small[0].width * len(small), small[0].height))
    for i, f in enumerate(small):
        sheet.paste(f, (i * small[0].width, 0))
    pal = sheet.quantize(colors=128, method=Image.MEDIANCUT)
    out = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in frames]
    buf = io.BytesIO()
    out[0].save(buf, "GIF", save_all=True, append_images=out[1:], duration=ms, loop=0, disposal=1)
    return buf.getvalue()


@lru_cache(maxsize=48)
def gif(stage: int, cond: str, kiwi: bool, outfit: str, who: str, visitor: bool, branch: str, react: str, marks: str) -> bytes:
    return encode([frame(who, stage, cond, f, kiwi, outfit, visitor, branch, react, marks) for f in range(FRAMES)], 110 if react else 150)


@lru_cache(maxsize=1)
def welcome() -> bytes:
    """GUMMY VS BAKED (the ads welcome): side by side, squaring up."""
    frames = []
    for f in range(FRAMES):
        im = Image.new("RGBA", (W * 2 * S, W * S))
        for i, w in enumerate(("gummy", "baked")):
            part = _room(w, False, False).copy()
            eyes = "sly" if f < 5 else "happy"
            b = _bear(w, 2, "", eyes, "grin", ("hip", "up")[f % 4 == 3 and i], (f + i * 4) % FRAMES, COLORS[w], breath=1.6)
            part.alpha_composite(b.rotate((6 if i else -6) * abs(math.sin(math.pi * f / FRAMES)), resample=Image.BICUBIC, center=(192 * S, 320 * S)))
            im.paste(part, (i * W * S, 0))
        p = Pen(im)
        k = 1 + 0.07 * math.sin(2 * math.pi * f / 4)
        p.star(W, 206, 92 * k, (255, 206, 72), n=12, inner=0.78, turn=f * 4)
        p.star(W, 206, 78 * k, (255, 250, 226), n=12, inner=0.82, turn=-f * 4)
        for x, pts in ((W - 24, [(-20, -26), (0, 26), (20, -26)]), (W + 24, [(16, -22), (-6, -26), (-14, -12), (14, 10), (6, 25), (-16, 22)])):
            p.l([(x + a * k, 206 + c * k) for a, c in pts], (230, 40, 80), 12)
        frames.append(im.convert("RGB").resize((640, 320), Image.LANCZOS))
    return encode(frames, 140)
