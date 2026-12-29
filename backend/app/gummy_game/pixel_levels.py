"""The shared levels in the pixel picture (levels.py, owner 2026-12-05): the gold level strip at the top, a sparkle of its own for every care
menu choice, the level-up and evolution banner, and what levels put in his room and on him. Drawn by pixel_art.render_frame."""

from __future__ import annotations

import math
from typing import Any

from PIL import Image

from app.gummy_game.pixel_kit import GOLD, INK, WHITE, Col, Pen, mix, word

G = 160
STRIP: Col = (26, 16, 38)
BAR: Col = (255, 196, 40)
CONF: tuple[Col, ...] = ((255, 95, 143), (255, 210, 64), (90, 184, 255), (80, 200, 110), (197, 139, 255))


def _rnd(i: int) -> float:
    return ((i * 16807 + 11) % 2147483647) % 1000 / 1000


def strip(im: Image.Image, lv: dict[str, Any], f: int) -> None:
    """LV n and a bar of this level's progress (in tenths), across the top of the picture."""
    p = Pen(im)
    p.rect(0, 0, G - 1, 9, STRIP)
    p.rect(0, 10, G - 1, 10, (60, 40, 80))
    label = word(f"LV{lv['lv']}", (58, 37, 0))
    w = label.width + 4
    p.rect(2, 1, 2 + w, 8, (255, 214, 72))
    p.rect(2, 8, 2 + w, 8, (214, 150, 20))
    p.paste(label, 4, 2)
    x0, x1 = 8 + w, G - 4
    p.rect(x0, 2, x1, 7, (12, 6, 18))
    p.rect(x0 + 1, 3, x1 - 1, 6, (64, 46, 86))
    n = round((x1 - x0 - 2) * lv["tenth"] / 10)
    if n > 0:
        p.rect(x0 + 1, 3, x0 + n, 6, BAR)
        p.rect(x0 + 1, 3, x0 + n, 3, mix(BAR, WHITE, 0.55))
        gx = x0 + 1 + (f * 7) % max(1, n)  # a glint running along the bar
        p.rect(gx, 3, gx + 1, 5, WHITE)
    for q in range(1, 10):
        p.px(x0 + round((x1 - x0) * q / 10), 6, (12, 6, 18))


# --- what levels put in his room (behind him) and on him (in front) ---------------------------------------------------------------------


def room(p: Pen, who: str, lv: int, f: int) -> None:
    g = who == "gummy"
    if lv >= 2:  # a rug
        if g:
            p.ell(80, 137, 26, 4.5, (255, 120, 160))
            p.ell(80, 137, 22, 3.2, (255, 170, 200))
            for dx in (-12, 0, 12):
                _heart(p, 80 + dx, 136, (230, 60, 110))
        else:
            for dx, dy in ((-14, 1), (-4, -2), (8, 2), (16, -1), (2, 3)):
                p.ell(80 + dx, 127 + dy, 2.2, 1.3, (196, 50, 50))
    if lv >= 8:  # furniture
        if g:  # a star podium
            p.rect(14, 124, 36, 136, (255, 196, 40))
            p.rect(14, 124, 36, 125, (255, 236, 140))
            p.rect(14, 135, 36, 136, (190, 120, 10))
            _star(p, 25, 130, (255, 255, 255))
        else:  # a beanbag
            p.ell(56, 128, 10, 6, (90, 70, 170))
            p.ell(55, 126, 8, 4, (130, 110, 210))
            p.ell(52, 125, 3, 1.5, (170, 150, 240))
    if lv >= 12:  # a neon sign
        on = f % 6 != 5
        c = ((255, 90, 170) if g else (90, 230, 255)) if on else (110, 70, 110)
        s = word("STAR" if g else "ZZZ", c, None)
        x, y = (72, 37) if g else (88, 18)
        p.rect(x - 2, y - 2, x + s.width + 1, y + 6, (40, 20, 50))
        p.paste(s, x, y)
    if lv >= 15:  # stars on the wall
        for i in range(9):
            x, y = 8 + _rnd(i * 3 + 1) * 144, 13 + _rnd(i * 5 + 2) * 30
            if (g and 10 <= x <= 46 and y < 56) or (not g and 112 <= x <= 152 and y < 54):
                continue
            tw = (f + i) % 4
            c = (255, 250, 200) if tw else (255, 200, 90)
            p.px(x, y, c)
            if tw == 1:
                p.px(x - 1, y, c), p.px(x + 1, y, c), p.px(x, y - 1, c), p.px(x, y + 1, c)
    trinkets(p, who, lv, f)
    if lv >= 17:
        if g:  # an arcade machine
            p.rect(100, 112, 112, 138, (60, 40, 120))
            p.rect(101, 113, 111, 113, (120, 90, 200))
            p.rect(102, 116, 110, 123, (20, 20, 30))
            p.rect(103, 117, 109, 122, CONF[f % 5])
            p.px(104, 127, (255, 60, 60)), p.px(108, 127, (60, 200, 255))
        else:  # a hammock
            p.poly([(5, 64), (14, 73), (30, 75), (45, 66), (44, 69), (30, 79), (14, 77), (6, 67)], (236, 190, 110), (170, 120, 60))
            for x in (14, 22, 30, 38):
                p.px(x, 75, (200, 80, 80))
            p.rect(3, 62, 4, 66, (120, 80, 40)), p.rect(46, 64, 47, 68, (120, 80, 40))


TRINKETS = (((255, 210, 64), "cup"), ((255, 95, 143), "heart"), ((90, 184, 255), "gem"), ((80, 200, 110), "plant"), ((197, 139, 255), "star"),
            ((255, 150, 60), "ball"), ((240, 240, 255), "shell"), ((255, 230, 120), "medal"))


def trinkets(p: Pen, who: str, lv: int, f: int) -> None:
    """Levels 21 and on: one more little trinket on his shelf each level (up to TRINKETS, then they glow brighter)."""
    from app.gummy_game import pixel_room as R

    n = lv - 20
    if n <= 0:
        return
    x0, x1, y = R.LAYOUT[who]["shelf"]
    for i in range(min(n, len(TRINKETS))):
        c, kind = TRINKETS[i]
        x = x0 + 2 + i * ((x1 - x0 - 4) / max(1, len(TRINKETS) - 1))
        if kind in ("cup", "medal"):
            p.rect(x - 1, y - 4, x + 1, y - 2, c), p.px(x, y - 1, c)
        elif kind == "heart":
            _heart(p, x, y - 3, c)
        elif kind == "plant":
            p.rect(x - 1, y - 2, x + 1, y - 1, (180, 100, 60)), p.px(x, y - 3, c), p.px(x - 1, y - 4, c), p.px(x + 1, y - 4, c)
        elif kind == "star":
            _star(p, x, y - 3, c)
        else:
            p.rect(x - 1, y - 3, x + 1, y - 1, c)
        if n > len(TRINKETS) and (f + i) % 4 == 0:
            p.px(x, y - 5, (255, 255, 255))


def on_bear(p: Pen, who: str, lv: int, f: int, pts: dict[str, Any], ox: float, oy: float) -> None:
    """Glitter / a crumb halo (10), a shimmer (14), the Legendary aura (20)."""
    if "head" not in pts:
        return
    hx, hy = pts["head"][0] + ox, pts["head"][1] + oy
    bx, by = pts.get("belly", pts["head"])[0] + ox, pts.get("belly", pts["head"])[1] + oy
    g = who == "gummy"
    if lv >= 20:
        for k in range(16):
            a = k * math.pi / 8 + f * 0.25
            x, y = bx + 30 * math.cos(a), by - 6 + 26 * math.sin(a)
            p.px(x, y, (255, 220, 80) if k % 2 else (255, 255, 200))
    if lv >= 14:
        for k in range(3):
            a = f * 0.6 + k * 2.1
            x, y = bx + 18 * math.cos(a), by + 12 * math.sin(a)
            c = CONF[(f + k) % 5] if g else ((255, 210, 80), (240, 170, 60), (255, 240, 160))[k]
            p.rect(x, y, x + 1, y + 1, c)
    if lv >= 10:
        if g:
            for k in range(5):
                x, y = hx - 16 + _rnd(k * 7 + f) * 32, hy - 14 + _rnd(k * 11 + f) * 30
                p.px(x, y, WHITE if (f + k) % 2 else (255, 200, 240))
        else:
            for k in range(6):
                a = k * math.pi / 3 + f * 0.2
                p.px(hx + 11 * math.cos(a), hy - 16 + 3 * math.sin(a), (226, 170, 90))


# --- a sparkle for every care menu choice --------------------------------------------------------------------------------------------------

KIND = {"snack": "star", "meal": "steam", "healthy": "cloud", "treat": "sugar", "fav": "heart", "feast": "confetti", "cuddle": "heart",
        "ball": "star", "puzzle": "query", "dance": "note", "special": "spot", "adventure": "confetti", "wipe": "bubble", "bath": "bubble",
        "teeth": "ding", "spa": "steam"}


def sparkle(p: Pen, key: str, f: int, pts: dict[str, Any], ox: float, oy: float) -> None:
    kind = KIND.get(key)
    if not kind or "head" not in pts:
        return
    hx, hy = pts["head"][0] + ox, pts["head"][1] + oy
    for k in range(5):
        t = (f * 2 + k * 3) % 12
        x = hx - 22 + _rnd(k * 13 + 5) * 44
        y = hy + 10 - t * 2.5
        if kind == "star":
            _star(p, x, y, (255, 230, 90))
        elif kind == "heart":
            _heart(p, x, y, (255, 80, 140))
        elif kind == "steam":
            p.line([(x, y), (x + 1, y - 2), (x, y - 4)], (240, 240, 255))
        elif kind == "cloud" and k == 0:
            p.ell(hx, hy - 22, 8, 3, (110, 110, 140))
            if f % 3 == 0:
                p.line([(hx, hy - 19), (hx - 2, hy - 15), (hx + 1, hy - 13)], (255, 240, 90))
        elif kind == "sugar":
            p.px(x, y, (255, 130, 210)), p.px(x + 1, y + 1, WHITE)
        elif kind == "confetti":
            p.rect(x, hy - 30 + t * 4, x + 1, hy - 29 + t * 4, CONF[(k + f) % 5])
        elif kind == "query":
            p.paste(word("?", (255, 240, 120)), x, y)
        elif kind == "note":
            p.rect(x, y, x, y + 4, WHITE), p.rect(x - 2, y + 3, x, y + 4, WHITE)
        elif kind == "bubble":
            r = 1.5 + k % 3
            p.ell(x, y + 6, r, r, (186, 228, 255))
            p.px(x - 1, y + 5, WHITE)
            p.px(x, y + 6 - r, (200, 240, 255)), p.px(x - r, y + 6, (200, 240, 255)), p.px(x + r, y + 6, (150, 210, 255))
        elif kind == "ding" and k < 2:
            _star(p, hx + (6 if k else -6), hy + 6 - (f % 2), WHITE)
        elif kind == "spot" and k == 0:
            for dy in range(0, 36, 3):
                p.line([(hx - 4 - dy // 3, hy - 40 + dy), (hx + 4 + dy // 3, hy - 40 + dy)], (255, 250, 200))


# --- the level-up moment -----------------------------------------------------------------------------------------------------------------


def banner(im: Image.Image, kind: str, n: int, f: int, fireworks: bool) -> None:
    p = Pen(im)
    for k in range(18):  # confetti rain
        x = _rnd(k * 17 + 3) * G
        y = 12 + ((f * 9 + _rnd(k * 29) * 120) % 120)
        p.rect(x, y, x + 1, y + 1, CONF[k % 5])
    if fireworks:
        for j, (cx, cy) in enumerate(((34, 36), (126, 30))):
            r = (f + j * 3) % 6 * 3
            for a in range(10):
                t = a * math.pi / 5
                p.px(cx + r * math.cos(t), cy + r * math.sin(t), CONF[(a + j) % 5])
    text = "EVOLVED!" if kind == "e" else f"LEVEL {n}!"
    s = word(text, WHITE, None)
    s = s.resize((s.width * 2, s.height * 2), Image.NEAREST)
    x, y = (G - s.width) // 2, 15
    pulse = (255, 95, 143) if f % 2 else (197, 90, 255)
    p.rect(x - 5, y - 4, x + s.width + 4, y + s.height + 3, INK)
    p.rect(x - 4, y - 3, x + s.width + 3, y + s.height + 2, pulse)
    p.rect(x - 3, y - 2, x + s.width + 2, y + s.height + 1, (40, 18, 60))
    p.paste(s, x, y)
    if kind == "e":
        p.rect(x - 3, y + s.height + 4, x + s.width + 2, y + s.height + 5, GOLD)


def _star(p: Pen, x: float, y: float, c: Col) -> None:
    p.px(x, y, c), p.px(x - 1, y, c), p.px(x + 1, y, c), p.px(x, y - 1, c), p.px(x, y + 1, c)


def _heart(p: Pen, x: float, y: float, c: Col) -> None:
    p.px(x - 1, y - 1, c), p.px(x + 1, y - 1, c), p.rect(x - 1, y, x + 1, y, c), p.px(x, y + 1, c)
