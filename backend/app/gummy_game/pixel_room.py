"""The two rooms for the pixel-art preview (pixel_art.py), drawn in code on the 160 x 140 scene grid.

GUMMY lives in a dramatic, hospital-chic bedroom: striped pink walls over a mint wainscot, velvet curtains, his own portrait in a gold
frame, a white hospital bed with a heart, an IV pole and a checked floor. BAKED lives in a couch den: purple wallpaper over wood panels,
half-closed blinds, a pizza poster, an arched floor lamp, a sagging couch, a CRT telly and a shaggy rug.

The room state is home.code()'s (rubbish, its mix, mouse, plant size, plant thirst, what's broken, decorations) plus the light: night,
morning/evening sky, rain and the boss. Broken things are big on purpose: a cracked window letting the rain in, a lamp throwing sparks,
a pipe spraying water into a spreading puddle. back() draws behind the bear, front() in front of him."""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

from PIL import Image

from app.gummy_game.pixel_kit import (BLUE, BROWN, CREAM, GOLD, GOLD_D, GREEN, GREEN_D, GREY, GREY_D, INK, ORANGE, PINK, PURPLE, RED, TEAL, WATER,
                                      WATER_D, WHITE, YEL, Col, Pen, dark, mix, new, spr)

W, SH = 160, 140  # the scene; the HUD sits under it
FLOOR = 98

# where things are, per room
LAYOUT: dict[str, dict[str, Any]] = {
    "gummy": {"win": (12, 14, 44, 54), "lamp": (24, 68), "pipe_x": 151, "leak": (151, 62), "puddle": (140, 116), "plant": (139, 134),
              "shelf": (124, 146, 46), "seat": (80, 95), "floor": (80, 130), "bed": True},
    "baked": {"win": (116, 14, 150, 52), "lamp": (36, 30), "pipe_y": 4, "leak": (104, 6), "puddle": (104, 124), "plant": (30, 135),
              "shelf": (80, 106, 44), "seat": (78, 99), "floor": (80, 130), "bed": False},
}

# where rubbish lands (in front of the furniture first, then the corners)
SPOTS = ((58, 122), (104, 126), (82, 134), (40, 130), (122, 120), (66, 112), (96, 113), (20, 118))


def parse(code: str) -> dict[str, Any]:
    """home.code(): trash, mix, mouse, plant size, thirst, broken (l/p/w/-), decorations."""
    code = (code or "").ljust(7, "0")
    try:
        return {"trash": int(code[0]), "mix": int(code[1]), "mouse": code[2] == "m", "plant": min(3, int(code[3])), "thirst": min(2, int(code[4])),
                "broken": code[5] if code[5] in "lpw" else "-", "decor": min(6, int(code[6]))}
    except ValueError:
        return {"trash": 0, "mix": 0, "mouse": False, "plant": 1, "thirst": 0, "broken": "-", "decor": 0}


# ---------------------------------------------------------------------------------------------------------------- the static rooms


@lru_cache(maxsize=4)
def base(who: str) -> Image.Image:
    im = new(W, SH)
    p = Pen(im)
    (_gummy_base if who == "gummy" else _baked_base)(p)
    return im


@lru_cache(maxsize=4)
def base_full(who: str, h: int = 160) -> Image.Image:
    """The room down to the bottom of the picture (simple mode draws no need bars): the floor carries on under the scene."""
    im = new(W, h)
    im.paste(base(who), (0, 0))
    p = Pen(im)
    if who == "gummy":
        for y in range(FLOOR, h, 7):  # the same checked floor
            for x in range(0, W, 12):
                if y + 6 >= SH:
                    c = (255, 236, 242) if ((x // 12) + (y - FLOOR) // 7) % 2 == 0 else (240, 196, 214)
                    p.rect(x, max(y, SH), x + 11, y + 6, c)
    else:
        for y in range(FLOOR, h, 6):  # the same plank floor
            if y + 5 < SH:
                continue
            p.rect(0, max(y, SH), W, y + 5, (176, 122, 78) if (y // 6) % 2 else (166, 112, 70))
            p.rect(0, y + 5, W, y + 5, (130, 84, 52))
            off = (y * 7) % 40
            for x in range(off, W, 40):
                p.rect(x, max(y, SH), x, y + 4, (130, 84, 52))
    return im


def _gummy_base(p: Pen) -> None:
    for x in range(0, W, 12):  # striped wallpaper
        p.rect(x, 0, x + 5, 66, (255, 200, 214))
        p.rect(x + 6, 0, x + 11, 66, (255, 186, 204))
        p.px(x + 2, 20 + (x // 12 % 3) * 16, (255, 226, 234))  # little hearts in the paper
    p.rect(0, 0, W, 2, (255, 240, 244))
    p.rect(0, 3, W, 3, (236, 160, 184))
    p.rect(0, 67, W, 68, (255, 248, 250))
    p.rect(0, 69, W, 69, (196, 150, 170))
    p.rect(0, 70, W, 93, (176, 230, 210))  # mint wainscot
    for x in range(4, W, 14):
        p.rect(x, 73, x + 10, 90, (160, 216, 196))
        p.rect(x, 73, x + 10, 73, (200, 244, 226))
    p.rect(0, 94, W, 97, (250, 250, 252))
    p.rect(0, 97, W, 97, (200, 196, 214))
    for y in range(FLOOR, SH, 7):  # checked floor
        for x in range(0, W, 12):
            c = (255, 236, 242) if ((x // 12) + (y - FLOOR) // 7) % 2 == 0 else (240, 196, 214)
            p.rect(x, y, x + 11, y + 6, c)
    p.rect(0, FLOOR, W, FLOOR, (226, 180, 198))
    # his own portrait, in gold (he is the star of the room)
    p.box(66, 6, 94, 36, (40, 36, 92), GOLD_D, GOLD, GOLD_D, round_=False)
    p.rect(68, 8, 92, 34, GOLD)
    p.rect(70, 10, 90, 32, (54, 48, 120))
    for x, y in ((72, 12), (88, 14), (74, 28), (87, 29)):
        p.px(x, y, (255, 240, 170))
    p.ell(80, 24, 7, 6, (255, 110, 150))
    p.ell(74, 18, 2.5, 2.5, (255, 110, 150))
    p.ell(86, 18, 2.5, 2.5, (255, 110, 150))
    p.ell(80, 26, 3, 2, (255, 190, 210))
    p.px(77, 22, INK)
    p.px(83, 22, INK)
    p.px(77, 21, WHITE)
    p.px(83, 21, WHITE)
    p.rect(76, 37, 84, 39, GOLD)  # the plaque
    p.rect(77, 38, 83, 38, GOLD_D)
    # the night stand and the lamp on it
    p.box(10, 84, 36, 112, (255, 214, 226), (150, 80, 110), (255, 236, 242), (230, 170, 192))
    p.rect(12, 96, 34, 96, (210, 140, 168))
    p.px(23, 90, GOLD)
    p.px(23, 102, GOLD)
    p.rect(12, 112, 14, 114, (150, 80, 110))
    p.rect(32, 112, 34, 114, (150, 80, 110))
    # the bed (the headboard; the blanket is in front of him: bed_front())
    p.box(50, 48, 110, 92, (246, 246, 252), (120, 118, 160), WHITE, (210, 212, 232))
    p.box(54, 52, 106, 88, (226, 230, 246), (170, 172, 206), (240, 242, 252), (206, 210, 234))
    for x in (58, 66, 94, 102):
        p.rect(x, 56, x + 1, 84, (206, 212, 236))
    p.ell(80, 64, 9, 8, (150, 80, 110))  # a heart in the headboard
    p.ell(76, 62, 4.5, 4.5, (255, 110, 150))
    p.ell(84, 62, 4.5, 4.5, (255, 110, 150))
    p.poly([(72, 63), (88, 63), (80, 72)], (255, 110, 150))
    p.px(75, 60, (255, 210, 226))
    p.box(58, 80, 102, 92, WHITE, (170, 170, 206), WHITE, (226, 228, 244))  # the pillow
    # the IV pole
    p.rect(121, 28, 122, 108, (120, 124, 160))
    p.rect(116, 26, 127, 27, (120, 124, 160))
    p.rect(116, 108, 127, 109, (120, 124, 160))
    p.px(116, 110, INK)
    p.px(127, 110, INK)
    p.box(113, 30, 125, 46, (240, 246, 255), (120, 124, 160), WHITE, (206, 216, 240))
    p.rect(114, 38, 124, 45, (255, 170, 196))
    p.ell(119, 41, 2.5, 2, (236, 60, 100))
    p.px(117, 40, (236, 60, 100))
    p.px(121, 40, (236, 60, 100))
    p.line([(119, 47), (119, 52), (114, 60), (108, 70)], (210, 226, 246))
    # the shelf on the right
    p.rect(124, 46, 146, 47, (190, 130, 150))
    p.rect(124, 48, 146, 48, (150, 90, 116))
    p.px(127, 49, (150, 90, 116))
    p.px(143, 49, (150, 90, 116))
    # the medical chart
    p.box(130, 56, 143, 74, (255, 252, 240), (120, 100, 110), WHITE, (230, 220, 210), round_=False)
    p.rect(134, 55, 139, 57, GREY_D)
    for y in (61, 64, 67, 70):
        p.rect(132, y, 141, y, (200, 190, 200))
    p.line([(132, 70), (135, 66), (137, 68), (141, 61)], RED)
    # the pipe down the right-hand wall
    p.rect(150, 0, 154, 97, (168, 172, 196))
    p.rect(150, 0, 150, 97, (210, 214, 232))
    p.rect(154, 0, 154, 97, (120, 124, 150))
    for y in (30, 60, 88):
        p.rect(148, y, 156, y + 3, (140, 144, 170))
        p.rect(148, y, 156, y, (220, 224, 240))


def _baked_base(p: Pen) -> None:
    p.rect(0, 0, W, 59, (118, 92, 164))  # wallpaper
    for y in range(4, 58, 10):
        for x in range((y // 10 % 2) * 8, W, 16):
            p.px(x, y, (136, 108, 184))
            p.px(x - 1, y + 1, (136, 108, 184))
            p.px(x + 1, y + 1, (136, 108, 184))
            p.px(x, y + 2, (136, 108, 184))
    p.rect(0, 59, W, 60, (90, 60, 44))
    for x in range(0, W, 10):  # wood panels
        p.rect(x, 61, x + 9, 93, (150, 98, 64) if (x // 10) % 2 else (140, 90, 58))
        p.rect(x, 61, x, 93, (110, 70, 44))
    p.rect(0, 94, W, 97, (86, 54, 36))
    for y in range(FLOOR, SH, 6):  # plank floor
        p.rect(0, y, W, y + 5, (176, 122, 78) if (y // 6) % 2 else (166, 112, 70))
        p.rect(0, y + 5, W, y + 5, (130, 84, 52))
        off = (y * 7) % 40
        for x in range(off, W, 40):
            p.rect(x, y, x, y + 4, (130, 84, 52))
    # the ceiling pipe
    p.rect(0, 2, W, 6, (150, 150, 168))
    p.rect(0, 2, W, 2, (200, 200, 216))
    p.rect(0, 6, W, 6, (96, 96, 118))
    for x in (30, 104, 140):
        p.rect(x - 2, 1, x + 2, 7, (124, 124, 146))
        p.rect(x - 2, 1, x + 2, 1, (210, 210, 226))
    # the pizza poster, a bit crooked
    p.poly([(48, 15), (72, 13), (74, 41), (50, 43)], (255, 236, 200), (90, 50, 40))
    p.poly([(53, 19), (69, 18), (61, 37)], (255, 196, 80), (170, 90, 30))
    p.rect(53, 18, 69, 19, (206, 130, 60))
    for x, y in ((58, 23), (64, 23), (61, 29)):
        p.rect(x, y, x + 1, y + 1, RED)
    p.px(61, 12, GREY_D)
    # "do not disturb", hanging on the wall
    p.line([(26, 40), (30, 34), (34, 40)], (200, 190, 150))
    p.box(22, 40, 38, 50, (255, 220, 90), (130, 90, 20), (255, 240, 170), (230, 180, 60))
    p.rect(25, 44, 35, 45, (150, 90, 20))
    p.rect(25, 47, 31, 47, (150, 90, 20))
    # the shelf over the couch
    p.rect(80, 44, 106, 45, (110, 70, 44))
    p.rect(80, 46, 106, 46, (70, 44, 28))
    # the arched floor lamp (the shade is drawn with the light: lamp())
    p.rect(10, 120, 22, 123, (60, 50, 60))
    p.rect(10, 120, 22, 120, (110, 100, 110))
    p.rect(15, 26, 16, 120, (80, 70, 84))
    p.line([(15, 26), (17, 18), (22, 14), (30, 14), (35, 18), (36, 22)], (80, 70, 84))
    # the couch
    c0, c1, c2, cl = (150, 96, 200), (178, 130, 226), (118, 70, 166), (60, 32, 90)
    p.box(36, 60, 122, 96, c2, cl, c1, (96, 54, 140))
    for x0, x1 in ((42, 79), (79, 116)):  # back cushions, sagging in the middle where he sits
        p.box(x0, 64, x1, 92, c0, cl, c1, c2)
        p.rect(x0 + 2, 66, x0 + 6, 66, (206, 170, 246))
        p.px((x0 + x1) // 2, 78, c2)
    p.box(36, 96, 122, 108, c2, cl, c0, (96, 54, 140), round_=False)
    for x0 in (28, 114):  # rolled arms
        p.box(x0, 78, x0 + 16, 108, c0, cl, c1, c2)
        p.box(x0 - 1, 74, x0 + 17, 86, c1, cl, (206, 170, 246), c0)
    p.rect(40, 108, 43, 111, (60, 36, 24))
    p.rect(114, 108, 117, 111, (60, 36, 24))
    # a crumb-coloured stain on the seat (it has seen things)
    p.ell(98, 93, 4, 1.5, (130, 84, 150))
    # the rug
    p.ell(80, 124, 54, 11, (196, 120, 50))
    p.ell(80, 124, 52, 10, (232, 170, 72))
    for i in range(0, 104, 4):
        x = 28 + i
        p.px(x, 124 + int(8 * math.sin(i * 0.3)) // 3, (246, 196, 104))
    p.ell(80, 124, 38, 6, (226, 150, 62))
    # the telly
    p.box(128, 102, 158, 122, (140, 92, 60), (64, 38, 26), (176, 124, 84), (100, 62, 40))
    p.rect(130, 111, 156, 111, (100, 62, 40))
    p.box(130, 78, 158, 102, (96, 90, 112), (36, 28, 40), (132, 126, 150), (64, 60, 80))
    p.line([(138, 78), (134, 70)], (60, 56, 72))
    p.line([(148, 78), (153, 69)], (60, 56, 72))
    p.rect(153, 84, 155, 85, (60, 56, 72))
    p.px(154, 90, RED)
    # a bowl of popcorn on the floor
    p.ell(50, 128, 7, 3.5, (110, 30, 30))
    p.ell(50, 128, 6, 2.5, (226, 70, 70))
    for x, y in ((46, 124), (49, 123), (52, 124), (55, 125), (48, 125)):
        p.rect(x, y, x + 1, y + 1, CREAM)
        p.px(x + 1, y + 1, (255, 220, 120))


# ---------------------------------------------------------------------------------------------------------------- per frame, behind him


def sky_cols(sky: str, night: bool, boss: bool) -> tuple[Col, Col]:
    if boss:
        return (120, 30, 40), (70, 14, 30)
    if night:
        return (30, 36, 86), (54, 50, 120)
    if sky == "m":
        return (255, 226, 160), (170, 214, 255)
    if sky == "e":
        return (255, 150, 110), (150, 110, 190)
    return (150, 210, 255), (206, 236, 255)


def window(p: Pen, who: str, st: dict[str, Any], f: int) -> None:
    x0, y0, x1, y1 = LAYOUT[who]["win"]
    top, bot = sky_cols(st["sky"], st["night"], st["boss"])
    for y in range(y0, y1 + 1):
        p.rect(x0, y, x1, y, mix(top, bot, (y - y0) / max(1, y1 - y0)))
    rain = st["rain"] or st["broken"] == "w"
    if st["night"] and not st["boss"]:
        for i, (sx, sy) in enumerate(((4, 6), (14, 4), (24, 10), (8, 20), (27, 26), (18, 18), (5, 32))):
            if x0 + sx < x1 and y0 + sy < y1:
                p.px(x0 + sx, y0 + sy, (255, 250, 220) if (f + i) % 5 else (140, 140, 200))
        p.ell(x1 - 8, y0 + 8, 4, 4, (255, 246, 200))
        p.ell(x1 - 6, y0 + 7, 3, 3, top)
    elif not rain and not st["boss"]:
        cx = x0 + (f * 0.5 + 6) % (x1 - x0 + 16) - 8
        for dx, dy, r in ((0, 0, 4), (4, -2, 4), (8, 0, 3)):
            if x0 <= cx + dx <= x1:
                p.ell(cx + dx, y0 + 10 + dy, r, 2.5, WHITE)
        if st["sky"] in ("", "m"):
            p.ell(x0 + 6, y0 + 6, 3, 3, (255, 236, 140) if st["sky"] == "" else (255, 250, 210))
    if rain:
        p.rect(x0, y0, x1, y0 + 6, (130, 140, 160) if not st["night"] else (50, 54, 80))
        for i in range(10):
            rx = x0 + (i * 7 + f * 2) % (x1 - x0)
            ry = y0 + 6 + (i * 11 + f * 5) % (y1 - y0 - 6)
            p.line([(rx, ry), (rx - 1, ry + 3)], (200, 220, 255) if not st["night"] else (120, 140, 200))
    # the frame and the bars
    fc, fl = ((250, 250, 255), (190, 186, 214)) if who == "gummy" else ((150, 100, 64), (96, 60, 38))
    p.rect(x0 - 2, y0 - 2, x1 + 2, y0 - 1, fc)
    p.rect(x0 - 2, y1 + 1, x1 + 2, y1 + 3, fc)
    p.rect(x0 - 2, y0, x0 - 1, y1, fc)
    p.rect(x1 + 1, y0, x1 + 2, y1, fc)
    p.rect(x0 - 3, y1 + 3, x1 + 3, y1 + 4, fl)
    mx, my = (x0 + x1) // 2, (y0 + y1) // 2
    p.rect(mx - 1, y0, mx, y1, fc)
    p.rect(x0, my - 1, x1, my, fc)
    if who == "baked":  # blinds, half down
        for y in range(y0, my - 2, 3):
            p.rect(x0, y, x1, y + 1, (232, 220, 196))
            p.rect(x0, y + 1, x1, y + 1, (190, 176, 150))
        p.line([(x1 - 3, y0), (x1 - 3, my + 6)], (232, 220, 196))
    if st["broken"] == "w":
        _cracked(p, who, x0, y0, x1, y1, f)
    if who == "gummy":
        _curtains(p, x0, y0, x1, y1, f, st["broken"] == "w")


def _cracked(p: Pen, who: str, x0: int, y0: int, x1: int, y1: int, f: int) -> None:
    """A big hole with cracks running out of it to every corner, and tape over the worst of it."""
    hx, hy = x0 + (x1 - x0) * 0.62, y0 + (y1 - y0) * 0.38
    p.poly([(hx - 4, hy - 3), (hx + 1, hy - 5), (hx + 5, hy - 1), (hx + 3, hy + 4), (hx - 2, hy + 5), (hx - 5, hy + 1)], (24, 26, 50))
    crack = (255, 255, 255)
    for ang, ln in ((200, 22), (250, 16), (300, 14), (20, 16), (70, 18), (120, 20), (160, 14)):
        a = math.radians(ang)
        pts = [(hx, hy)]
        for k in range(1, 4):
            j = 2.2 * math.sin(ang + k * 2.0)
            pts.append((hx + math.cos(a) * ln * k / 3 + j * math.sin(a), hy + math.sin(a) * ln * k / 3 - j * math.cos(a)))
        p.line(pts, crack)
    for r in (7, 11):  # the web rings
        for t in range(0, 360, 30):
            a = math.radians(t + r * 3)
            p.px(hx + r * math.cos(a), hy + r * 0.8 * math.sin(a), (230, 236, 255))
    tape = (255, 170, 196) if who == "gummy" else (176, 176, 186)
    p.line([(hx - 9, hy - 7), (hx + 9, hy + 7)], tape, 3)
    p.line([(hx - 9, hy + 7), (hx + 9, hy - 7)], tape, 3)
    if who == "baked":  # a pizza box lid over the hole: problem solved, he says
        p.box(int(hx) - 4, int(hy) + 6, int(hx) + 8, int(hy) + 14, (214, 170, 110), (120, 80, 40), (236, 200, 140), (180, 130, 80))
        p.rect(int(hx) - 1, int(hy) + 9, int(hx) + 5, int(hy) + 9, RED)
    # the draught: wind lines blowing into the room
    for i in range(3):
        k = (f * 2 + i * 5) % 14
        y = hy + 6 + i * 5
        x = hx + (k if who == "baked" else -k) * (1 if who == "baked" else 1) - (2 if who == "baked" else 0)
        sx = -1 if who == "baked" else 1
        p.line([(x + sx * 0, y), (x + sx * 4, y - 1), (x + sx * 7, y)], (232, 240, 255))


def _curtains(p: Pen, x0: int, y0: int, x1: int, y1: int, f: int, draught: bool) -> None:
    vel, vd, vl = (196, 40, 86), (130, 20, 60), (232, 84, 130)
    flap = (0, 1, 2, 1)[f % 4] if draught else 0
    for side in (-1, 1):
        edge = x0 - 4 if side < 0 else x1 + 4
        inner = x0 + 5 if side < 0 else x1 - 5
        pts = [(edge - side * 2, y0 - 8), (inner + side * flap, y0 - 8), (inner + side * 2 + side * flap, y0 + 22), (edge + side * 3, y0 + 36),
               (inner + side * 1 - side * flap, y1 + 12), (edge - side * 3, y1 + 16)]
        p.poly(pts, vel, vd)
        p.line([(edge + side * 1, y0 - 6), (edge + side * 2, y0 + 30), (edge - side * 1, y1 + 12)], vl)
        p.ell(edge + side * 3, y0 + 36, 2, 2, GOLD)  # the tie-back
    p.rect(x0 - 8, y0 - 10, x1 + 8, y0 - 6, vel)  # the valance
    for x in range(x0 - 8, x1 + 8, 6):
        p.ell(x + 3, y0 - 5, 3, 2, vel)
        p.px(x + 3, y0 - 4, vd)
    p.rect(x0 - 8, y0 - 10, x1 + 8, y0 - 10, vl)
    p.rect(x0 - 9, y0 - 11, x1 + 9, y0 - 11, GOLD)


def lamp(p: Pen, who: str, st: dict[str, Any], f: int) -> bool:
    """The lamp; returns whether its light is on in this frame (a broken lamp only flickers)."""
    broken = st["broken"] == "l"
    on = not broken or f % 5 in (1, 3)
    glow = (255, 244, 190) if on else (150, 140, 120)
    if who == "gummy":
        p.rect(21, 76, 26, 84, GOLD_D)
        p.rect(19, 82, 28, 84, GOLD)
        if broken:  # the shade knocked sideways, the bulb bare
            p.poly([(12, 62), (26, 58), (30, 68), (16, 72)], (255, 150, 180), (150, 60, 100))
            p.ell(25, 74, 3, 3, glow)
            p.px(24, 73, WHITE if on else (190, 180, 160))
        else:
            p.poly([(17, 64), (31, 64), (34, 75), (14, 75)], (255, 170, 196), (150, 60, 100))
            p.rect(15, 74, 33, 75, GOLD)
            p.rect(18, 65, 20, 72, (255, 206, 222))
    else:
        if broken:
            p.poly([(30, 22), (40, 24), (38, 33), (28, 30)], (240, 200, 90), (120, 80, 20))
            p.ell(37, 32, 2.5, 2.5, glow)
        else:
            p.poly([(30, 22), (42, 22), (45, 30), (27, 30)], (250, 210, 100), (120, 80, 20))
            p.rect(31, 23, 33, 28, (255, 236, 170))
            p.rect(33, 30, 39, 31, glow)
    if broken:
        _sparks(p, (25, 72) if who == "gummy" else (37, 32), f)
    return on


def _sparks(p: Pen, at: tuple[int, int], f: int) -> None:
    """Big zig-zag sparks and a puff of smoke."""
    x, y = at
    rnd = (f * 37) % 11
    if f % 2 == 0:  # the flash
        p.ell(x, y, 6, 6, (255, 240, 150))
        p.ell(x, y, 3.5, 3.5, WHITE)
    for k in range(6):
        a = math.radians(k * 60 + 20 + rnd * 9)
        ln = 10 + (f + k) % 3 * 4
        if (f + k) % 3 == 2:
            continue
        mx, my = x + math.cos(a) * ln * 0.5 + 3 * math.sin(a), y + math.sin(a) * ln * 0.5 - 3 * math.cos(a)
        ex, ey = x + math.cos(a) * ln, y + math.sin(a) * ln
        p.line([(x, y), (mx, my), (ex, ey)], (255, 250, 160), 2)
        p.line([(x, y), (mx, my), (ex, ey)], WHITE)
        p.rect(ex, ey, ex + 1, ey + 1, (255, 200, 60))
    s = (f % 8)
    p.ell(x + 3 + s // 2, y - 6 - s, 2 + s // 3, 2 + s // 4, (120, 116, 128))


def pipe_leak(p: Pen, who: str, f: int) -> None:
    """Water spraying out of a split in the pipe, in arcs, onto the floor."""
    lx, ly = LAYOUT[who]["leak"]
    px_, py_ = LAYOUT[who]["puddle"]
    if who == "gummy":  # a jet from the side of the wall pipe, falling to the floor
        p.rect(lx - 3, ly - 1, lx + 3, ly + 2, (60, 64, 90))  # the split
        for k in range(5):
            t = ((f * 0.25 + k * 0.2) % 1.0)
            for j in range(3):
                tt = max(0.0, t - j * 0.04)
                x = lx - 2 - tt * 16
                y = ly + 1 + tt * 10 + tt * tt * 46
                p.px(x, y, WATER if j else WHITE)
        for k in range(3):
            y = ly + 4 + ((f * 4 + k * 13) % 50)
            p.rect(lx - 1, y, lx, y + 2, WATER)
    else:  # from the ceiling pipe, a stream straight down
        p.rect(lx - 3, ly - 3, lx + 3, ly + 3, (70, 70, 90))
        for y in range(ly + 3, py_ - 2, 1):
            wob = (1 if ((y + f) // 3) % 2 else 0)
            p.rect(lx + wob - 1, y, lx + wob + 1, y, WATER)
            p.px(lx + wob + 1, y, WATER_D)
            if (y + f * 3) % 7 == 0:
                p.px(lx + wob - 1, y, WHITE)
        for k in range(4):
            a = math.radians(200 + k * 45)
            r = (f % 4) + 2
            p.px(px_ + math.cos(a) * r * 2, py_ - 3 - abs(math.sin(a)) * r, WATER)
    for k in range(3):  # side spray
        a = (f * 3 + k * 4) % 9
        p.px(lx + (k - 1) * 3, ly - 2 - a // 3, (200, 230, 255))


def puddle(p: Pen, who: str, f: int) -> None:
    x, y = LAYOUT[who]["puddle"]
    p.ell(x, y, 17, 5, WATER_D)
    p.ell(x - 1, y - 0.5, 15, 4, WATER)
    p.ell(x - 4, y - 1.5, 5, 1, (200, 236, 255))
    r = (f % 6) * 2 + 2
    for t in range(0, 360, 24):  # rings
        a = math.radians(t)
        p.px(x + 2 + r * math.cos(a), y + r * 0.3 * math.sin(a), (220, 244, 255))
    if who == "gummy":  # a bucket, too small
        p.box(x + 9, y - 10, x + 17, y - 1, (190, 196, 214), GREY_D, (226, 230, 240), (150, 156, 176))
        p.line([(x + 9, y - 10), (x + 13, y - 14), (x + 17, y - 10)], GREY_D)
        p.rect(x + 10, y - 9, x + 16, y - 8, WATER)


def decor(p: Pen, who: str, n: int, f: int, night: bool) -> None:
    sx0, sx1, sy = LAYOUT[who]["shelf"]
    if n >= 1:  # fairy lights along the ceiling
        cols = (RED, YEL, TEAL, PURPLE, GREEN, PINK)
        prev = None
        for i, x in enumerate(range(2, W, 8)):
            y = 9 + int(3 * math.sin(math.pi * (x % 32) / 32))
            if prev:
                p.line([prev, (x, y)], (70, 90, 80))
            prev = (x, y)
            c = cols[i % 6]
            on = (i + f // 2) % 3 != 0
            p.rect(x, y + 1, x + 1, y + 2, c if on else dark(c, 0.55))
            if on and night:
                p.px(x, y + 3, mix(c, WHITE, 0.4))
    if n >= 2:  # a lava lamp on the shelf
        x = sx0 + 2
        p.poly([(x, sy - 1), (x + 5, sy - 1), (x + 4, sy - 12), (x + 1, sy - 12)], (186, 120, 236), (90, 50, 140))
        b = (f // 2) % 6
        p.rect(x + 2, sy - 3 - b, x + 3, sy - 2 - b, (255, 140, 190))
        p.px(x + 2, sy - 9 + b // 2, (255, 140, 190))
        p.rect(x + 1, sy - 14, x + 4, sy - 13, GREY)
        p.rect(x, sy - 1, x + 5, sy, GREY_D)
    if n >= 3:  # balloons
        bx = 104 if who == "gummy" else 126
        for i, (dx, dy, c) in enumerate(((0, 0, RED), (8, 4, YEL), (-6, 6, TEAL))):
            o = (0, 1, 1, 0)[(f // 2 + i) % 4]
            x, y = bx + dx, 14 + dy + o
            p.line([(x, y + 5), (bx + 2, 46)], (180, 180, 200))
            p.ell(x, y, 4, 5, dark(c, 0.7))
            p.ell(x, y, 3, 4, c)
            p.px(x - 1, y - 2, WHITE)
    if n >= 4:  # a radio, bopping
        x = sx0 + 9
        o = (f // 2) % 2
        p.box(x, sy - 8 - o, x + 11, sy - 1, (236, 120, 92), (120, 50, 40), (255, 170, 140), (180, 80, 60))
        p.ell(x + 3, sy - 4 - o, 2, 2, (70, 50, 60))
        p.rect(x + 7, sy - 6 - o, x + 9, sy - 5 - o, CREAM)
        p.line([(x + 10, sy - 8 - o), (x + 13, sy - 13)], GREY)
        for k in range(2):
            t = (f + k * 4) % 8
            if t < 6:
                nx, ny = x + 6 + k * 6 + t // 2, sy - 12 - t * 2
                p.rect(nx, ny, nx + 1, ny + 1, PURPLE if k else BLUE)
                p.rect(nx + 1, ny - 3, nx + 1, ny, PURPLE if k else BLUE)
    if n >= 5:  # a cactus on the window sill
        x0, y0, x1, y1 = LAYOUT[who]["win"]
        cx = x0 + 6
        p.box(cx - 3, y1 - 1, cx + 3, y1 + 3, (210, 120, 80), (120, 60, 40), (240, 160, 120), (170, 90, 60))
        p.ell(cx, y1 - 5, 2.5, 5, GREEN_D)
        p.ell(cx, y1 - 5, 1.5, 4, GREEN)
        p.rect(cx + 2, y1 - 6, cx + 4, y1 - 5, GREEN)
        p.rect(cx + 4, y1 - 9, cx + 4, y1 - 6, GREEN)
        p.px(cx, y1 - 10, PINK)
    if n >= 6:  # a trophy
        x = sx1 - 9
        p.poly([(x, sy - 12), (x + 8, sy - 12), (x + 6, sy - 6), (x + 2, sy - 6)], YEL, GOLD_D)
        p.rect(x + 3, sy - 5, x + 5, sy - 3, GOLD)
        p.rect(x + 1, sy - 2, x + 7, sy - 1, GOLD_D)
        p.px(x - 1, sy - 11, GOLD_D)
        p.px(x + 9, sy - 11, GOLD_D)
        if f % 6 < 3:
            p.px(x + 2, sy - 11, WHITE)
            p.px(x + 1, sy - 14, WHITE)


def back(im: Image.Image, who: str, st: dict[str, Any], f: int) -> bool:
    """Behind the bear. Returns whether the lamp is lit."""
    p = Pen(im)
    window(p, who, st, f)
    on = lamp(p, who, st, f)
    decor(p, who, st["decor"], f, st["night"])
    if who == "gummy":
        p.px(119, 48 + f % 4, (255, 150, 180))  # the IV drips
    else:
        _telly(p, f, st["night"])
    return on


def _telly(p: Pen, f: int, night: bool) -> None:
    """A cooking show (what else): a pan, a flame, a flipping pancake. Scanlines."""
    p.rect(133, 81, 155, 99, (90, 150, 220))
    p.rect(133, 94, 155, 99, (150, 100, 70))
    p.rect(139, 91, 149, 93, (60, 60, 70))
    p.rect(149, 92, 154, 92, (60, 60, 70))
    p.px(141 + f % 3, 95, ORANGE)
    p.px(145 - f % 2, 95, YEL)
    h = (0, 3, 5, 6, 5, 3, 0, 0)[f % 8]
    p.ell(144, 89 - h, 3, 1.5, (240, 190, 100))
    for y in range(82, 100, 2):
        for x in range(133, 156):
            r, g, b, _ = p.im.getpixel((x, y))
            p.im.putpixel((x, y), (r * 7 // 8, g * 7 // 8, b * 7 // 8, 255))
    p.px(134, 82, WHITE)


# ---------------------------------------------------------------------------------------------------------------- in front of him


def bed_front(im: Image.Image, f: int, sleeping: bool) -> None:
    """GUMMY's blanket (pink with hearts) and the foot of the bed, in front of him."""
    p = Pen(im)
    top = 86 if sleeping else 93
    p.box(46, top, 114, 104, (255, 150, 186), (150, 50, 100), (255, 190, 214), (226, 110, 150), round_=False)
    p.rect(46, top, 114, top + 2, WHITE)
    p.rect(46, top + 3, 114, top + 3, (226, 200, 220))
    for x in range(52, 112, 12):
        for y in range(top + 7, 102, 8):
            xx = x + (6 if (y // 8) % 2 else 0)
            if xx < 112:
                p.px(xx, y, WHITE)
                p.px(xx + 1, y, WHITE)
                p.px(xx, y + 1, (255, 214, 230))
    p.rect(48, 104, 112, 108, (226, 228, 244))
    p.rect(48, 104, 112, 104, WHITE)
    p.rect(48, 108, 112, 108, (150, 150, 186))
    for x in (50, 110):
        p.rect(x - 1, 109, x + 1, 112, GREY_D)
        p.px(x, 113, INK)


def plant(p: Pen, who: str, size: int, thirst: int, f: int) -> None:
    """A pot plant that grows (seedling, leafy, bud, flower) and visibly wilts: drooping, brown, dropping leaves, a dry cracked pot."""
    x, y = LAYOUT[who]["plant"]
    pot, potd = ((240, 140, 110), (150, 70, 60)) if who == "gummy" else ((200, 110, 70), (110, 56, 30))
    p.poly([(x - 7, y - 11), (x + 7, y - 11), (x + 5, y), (x - 5, y)], pot, potd)
    p.rect(x - 8, y - 13, x + 8, y - 11, mix(pot, (255, 255, 255), 0.25))
    p.rect(x - 8, y - 11, x + 8, y - 11, potd)
    soil = (96, 60, 40) if thirst == 0 else (150, 112, 74)
    p.rect(x - 6, y - 14, x + 6, y - 14, soil)
    if thirst:
        p.px(x - 3, y - 14, (190, 150, 100))
        p.px(x + 2, y - 14, (190, 150, 100))
        p.line([(x - 4, y - 8), (x - 2, y - 6), (x - 3, y - 3)], potd)  # a dry crack
    leaf = (80, 190, 90) if thirst == 0 else (170, 180, 70) if thirst == 1 else (150, 110, 60)
    leafd = (40, 120, 60) if thirst == 0 else (120, 120, 40) if thirst == 1 else (100, 70, 40)
    stem = (60, 150, 70) if thirst < 2 else (120, 100, 60)
    h = (8, 14, 18, 22)[size]
    sway = (0, 1, 0, -1)[(f // 3) % 4] if thirst == 0 else 0
    if thirst < 2:
        droop = 0 if thirst == 0 else 3
        tip = (x + sway + droop, y - 14 - h + droop)
        p.line([(x, y - 14), (x + sway // 2, y - 14 - h // 2), tip], stem)
        n = (2, 4, 5, 6)[size]
        for i in range(n):
            ly = y - 16 - (i * h) // max(1, n)
            side = -1 if i % 2 else 1
            dy = 2 + droop if thirst else -1
            p.ell(x + side * 4 + sway // 2, ly + dy, 3.5, 1.8, leafd, ang=side * (35 + droop * 12))
            p.ell(x + side * 4 + sway // 2, ly + dy - 0.5, 2.6, 1.2, leaf, ang=side * (35 + droop * 12))
        if size >= 2:
            fx, fy = tip
            if size == 2:
                p.ell(fx, fy - 1, 2, 3, (255, 150, 190) if not thirst else (200, 140, 150))
                p.px(fx, fy + 2, leafd)
            else:
                pet = (255, 120, 170) if not thirst else (210, 150, 160)
                for k in range(5):
                    a = k * 2 * math.pi / 5 + (f // 4) * 0.1 * (not thirst)
                    p.ell(fx + 3 * math.cos(a), fy + 3 * math.sin(a), 2.2, 2.2, pet)
                p.ell(fx, fy, 1.6, 1.6, YEL)
        if thirst == 1:  # it asks for water
            bx, by = x + 9, y - 26 - (f // 3) % 2
            p.box(bx - 4, by - 5, bx + 5, by + 4, WHITE, INK, None, None)
            p.ell(bx + 1, by, 2, 2.5, WATER)
            p.px(bx + 1, by - 3, WATER)
            p.px(bx - 4, by + 5, INK)
    else:  # wilted: the stem folds over the side of the pot, the leaves are brown and some have fallen off
        p.line([(x, y - 14), (x + 2, y - 20), (x + 6, y - 22), (x + 10, y - 19), (x + 12, y - 14)], stem)
        for dx, dy in ((2, -19), (7, -22), (11, -17)):
            p.ell(x + dx, y + dy + 2, 2.6, 1.3, leafd, ang=60)
            p.ell(x + dx, y + dy + 2, 1.8, 0.8, leaf, ang=60)
        if size >= 2:
            p.ell(x + 12, y - 11, 2.4, 2.4, (170, 110, 110))
            p.px(x + 12, y - 9, (120, 80, 70))
        for k, (dx, dy) in enumerate(((-10, 2), (12, 3), (-4, 4))):  # fallen leaves
            p.ell(x + dx, y + dy - 2, 2.4, 1, (140, 96, 50), ang=20 * (k - 1))
        t = f % 12  # one more leaf drops
        if t < 8:
            p.ell(x + 8 + (t % 3) - 1, y - 16 + t * 2, 2, 1, (160, 110, 60), ang=(t * 40) % 180)


TRASH = (
    # paper ball, banana peel, soda can, pizza box, apple core, sock, chip bag, fish bone, bottle (about 10 x 8 each)
    (["...xxxx...", "..xwxxwx..", ".xxxwxxxx.", "xwxxxxwxxx", "xxxwxxxxwx", ".xxxxwxxx.", "..xxwxxx..", "...xxxx..."],
     {"x": (236, 236, 246), "w": (176, 176, 200)}),
    (["....yy....", "...yyyy...", "..yyYYyy..", ".yy.YY.yy.", "yy..YY..yy", "Y...YY...Y", "....bb...."],
     {"y": (255, 222, 80), "Y": (230, 180, 40), "b": (140, 100, 40)}),
    ([".ggggg.", "rrrrrrr", "rwrrrrr", "rwrrwwr", "rwrrrrr", "rrrrrrr", "rrrrrrr", ".ggggg."], {"r": RED, "w": WHITE, "g": GREY}),
    (["cccccccccccc", "cbbbbbbbbbbc", "cbyyyrryyybc", "cbyrryyyrrbc", "cbyyyyyyyybc", "cbbbbbbbbbbc", "cccccccccccc"],
     {"c": (214, 170, 110), "b": (226, 150, 70), "y": (255, 214, 100), "r": RED}),
    (["...g..", "..bg..", ".rrrr.", "..yy..", "..yy..", "..yy..", ".rrrr.", "..rr.."], {"g": GREEN, "b": BROWN, "r": (226, 60, 70), "y": CREAM}),
    (["wwss...", "wwss...", "..ss...", "..sss..", "..ssss.", "..sssss", "...ssss"], {"w": WHITE, "s": (120, 160, 230)}),
    (["y.y.y.y", "yyyyyyy", "yrrrrry", "yrwwwry", "yrwRwry", "yrrrrry", "yyyyyyy"], {"y": (255, 196, 40), "r": RED, "w": WHITE, "R": (255, 150, 60)}),
    (["w..w.w.w...", "ww.w.w.w.ww", "wwwwwwwwwwk", "ww.w.w.w.ww", "w..w.w.w..."], {"w": (240, 240, 230), "k": INK}),
    (["..gg..", "..gg..", ".gggg.", "ggwggg", "ggwggg", "gggggg", "gggggg", ".gggg."], {"g": (90, 190, 120), "w": (200, 255, 220)}),
)


def rubbish(p: Pen, x: float, y: float, kind: int) -> None:
    rows, pal = TRASH[kind % len(TRASH)]
    s = spr(rows, pal, INK)
    p.paste(s, x - s.width // 2, y - s.height + 1)


def front(im: Image.Image, who: str, st: dict[str, Any], f: int, trash: int | None = None) -> None:
    """In front of the bear: the puddle, the plant, rubbish, flies, a mouse, sparkles on a spotless floor, the leak."""
    p = Pen(im)
    n = st["trash"] if trash is None else trash
    if st["broken"] == "p":
        puddle(p, who, f)
    if st["broken"] == "w":  # rain blowing in makes a puddle under the window
        x0, y0, x1, y1 = LAYOUT[who]["win"]
        cx = (x0 + x1) // 2
        px_, py_ = (cx + 6, 108) if who == "gummy" else (cx - 26, 108)
        p.ell(px_, py_, 11, 3, WATER_D)
        p.ell(px_ - 1, py_ - 0.5, 9, 2, WATER)
        for k in range(4):
            t = (f * 3 + k * 9) % 40
            p.rect(cx - 4 + k * 4 + t // 10, y1 + 2 + t * 1.2, cx - 4 + k * 4 + t // 10, y1 + 4 + t * 1.2, WATER)
    plant(p, who, st["plant"], st["thirst"], f)
    for i in range(n):
        x, y = SPOTS[i % len(SPOTS)]
        jig = 1 if (i % 2 and (f // 3 + i) % 4 == 0) else 0
        rubbish(p, x + jig, y, i + 3 * st["mix"])
    if n >= 4:  # flies, buzzing in loops over the mess
        for i in range(2 + (n - 4)):
            cx, cy = SPOTS[i % n]
            a = f * 0.9 + i * 2.1
            fx, fy = cx + 7 * math.cos(a), cy - 10 + 4 * math.sin(2 * a)
            p.px(fx - 2 * math.cos(a), fy - 2 * math.sin(2 * a), (90, 90, 110))
            p.rect(fx, fy, fx + 1, fy + 1, (30, 30, 40))
            p.px(fx, fy - 1, (220, 236, 255) if f % 2 else (180, 200, 230))
            p.px(fx + 1, fy - 1, (220, 236, 255) if f % 2 == 0 else (180, 200, 230))
    if n >= 5:  # it smells
        for i in range(3):
            x, y = SPOTS[i]
            o = (f // 2 + i) % 3
            p.line([(x - 1, y - 8 - o), (x + 1, y - 11 - o), (x - 1, y - 14 - o), (x + 1, y - 17 - o)], (150, 190, 80))
    if st["mouse"]:
        _mouse(p, f)
    if n == 0 and st["broken"] == "-" and st["thirst"] == 0 and not st["night"]:  # spotless: the floor gleams
        for i, (x, y) in enumerate(((30, 118), (126, 128), (70, 132), (100, 110))):
            if (f // 2 + i) % 4 == 0:
                p.px(x, y, WHITE)
                p.px(x - 1, y, (255, 250, 230))
                p.px(x + 1, y, (255, 250, 230))
                p.px(x, y - 1, (255, 250, 230))
                p.px(x, y + 1, (255, 250, 230))
    if st["broken"] == "p":
        pipe_leak(p, who, f)
    alert(p, who, st["broken"], f)


ALERT_AT = {("gummy", "w"): (46, 20), ("gummy", "l"): (36, 52), ("gummy", "p"): (142, 52), ("baked", "w"): (112, 16), ("baked", "l"): (48, 18),
            ("baked", "p"): (114, 14)}


def alert(p: Pen, who: str, broken: str, f: int) -> None:
    """A bouncing red '!' next to whatever is broken, so nobody misses it."""
    if (who, broken) not in ALERT_AT:
        return
    x, y = ALERT_AT[(who, broken)]
    y -= (0, 1, 2, 1)[f % 4]
    p.ell(x, y, 5, 5, (120, 10, 30))
    p.ell(x, y, 4, 4, (236, 48, 60))
    p.rect(x - 0.5, y - 3, x + 0.5, y + 0.5, WHITE)
    p.rect(x - 0.5, y + 2, x + 0.5, y + 2, WHITE)
    p.px(x - 2, y - 3, (255, 150, 160))


def _mouse(p: Pen, f: int) -> None:
    """A mouse scurries along the floor, stops to sniff, and scurries on."""
    path = [8, 20, 34, 48, 62, 62, 62, 76, 90, 104, 118, 132, 146, 146]
    x = path[f % len(path)]
    y = 136
    still = path[f % len(path)] == path[(f - 1) % len(path)]
    g, gd = (170, 170, 186), (110, 110, 130)
    p.ell(x, y - 3, 5, 3, gd)
    p.ell(x, y - 3, 4, 2.5, g)
    p.ell(x + 5, y - 4, 3, 2.4, g)
    p.ell(x + 2, y - 7, 2, 2, gd)
    p.ell(x + 2, y - 7, 1.4, 1.4, (255, 170, 190))
    p.px(x + 6, y - 5, INK)
    p.px(x + 8, y - 4 - (1 if still and f % 2 else 0), (255, 120, 150))
    p.line([(x - 5, y - 2), (x - 9, y - 4), (x - 12, y - 2 - (f % 2))], (230, 150, 170))
    if not still:
        p.px(x - 2 + (f % 2) * 2, y, gd)
        p.px(x + 3 - (f % 2) * 2, y, gd)


# ---------------------------------------------------------------------------------------------------------------- light


def lamp_pool(who: str) -> tuple[float, float, float]:
    """(x, y, radius) of the lamp's warm light at night."""
    x, y = LAYOUT[who]["lamp"]
    return x, y, 60 if who == "gummy" else 64
