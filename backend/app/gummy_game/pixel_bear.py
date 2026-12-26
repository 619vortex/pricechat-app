"""GUMMY and BAKED as pixel-art characters (preview: pixel_art.py). Two separate rigs on purpose:

- GUMMY stands tall: a round head with big sparkly eyes (two shine pixels), expressive brows, long arms for big gestures, an upright jelly
  body. Stages: a baby with a huge head, a curl and a dummy; a toddler with a tuft and a tooth; a teenager with a gold chain; a grown star
  with a gold emblem and sharp brows; a galaxy bear full of stars with a halo of them.
- BAKED slumps: a pear-shaped body with a belly, heavy half-closed lids, a lopsided smirk, droopy ears and short arms. Stages: raw dough
  (pale, no ears, flour, on a baking tray), half-baked (pale patches), properly baked (green, a folded ear, crumbs on the belly),
  twice-baked (a double chin, a bigger belly) and cosmic (speckles and a ring of crumbs orbiting him like a planet).

draw(who, stage, branch, pose, f) returns the sprite (BW x BH, his feet on GY) and the points other drawings attach to (mouth, hands, head).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from PIL import Image

from app.gummy_game.pixel_kit import (BLUE, CREAM, GOLD, GOLD_D, GREEN, GREY_D, INK, PINK, PURPLE, RED, WHITE, YEL, Col, Pen, mix, new, spr)

BW, BH = 120, 120
CX, GY = 60, 112
K = 1.55  # every size in GEOM, scaled

BASE: dict[str, tuple[Col, Col, Col]] = {"gummy": ((255, 86, 120), (190, 24, 78), (255, 178, 190)), "baked": ((104, 200, 92), (38, 120, 60), (190, 240, 160))}
BRANCH: dict[str, dict[str, tuple[Col, Col, Col]]] = {
    "gummy": {"foodie": ((255, 138, 76), (206, 72, 24), (255, 208, 160)), "scholar": ((172, 112, 255), (100, 44, 190), (222, 196, 255)),
              "athlete": ((246, 66, 70), (160, 14, 36), (255, 168, 156)), "rascal": ((232, 52, 168), (132, 4, 96), (255, 160, 224)),
              "sweetheart": ((255, 146, 196), (220, 76, 140), (255, 222, 236)), "dreamer": ((122, 146, 255), (58, 70, 184), (206, 218, 255))},
    "baked": {"foodie": ((206, 184, 66), (132, 108, 22), (244, 232, 150)), "scholar": ((62, 186, 170), (16, 108, 100), (170, 236, 222)),
              "athlete": ((158, 222, 46), (84, 142, 10), (220, 250, 150)), "rascal": ((84, 146, 70), (30, 78, 34), (160, 206, 136)),
              "sweetheart": ((140, 226, 172), (58, 154, 102), (216, 252, 230)), "dreamer": ((96, 160, 158), (40, 90, 100), (180, 222, 216))},
}
BRANCHES = tuple(BRANCH["gummy"])
GHOST: tuple[Col, Col, Col] = ((214, 218, 236), (140, 146, 176), (246, 248, 255))
GHOST_BAKED: tuple[Col, Col, Col] = ((180, 232, 206), (88, 156, 132), (232, 255, 244))  # a minty, see-through couch ghost
DOUGH: Col = (238, 226, 184)

# per stage: head rx, ry; body rx, ry; ear r; arm length, arm width; foot rx, ry
GEOM: dict[str, list[tuple[float, ...]]] = {
    "gummy": [(10, 9, 6.5, 6.5, 3.2, 5, 2.0, 3.4, 2.4), (11.5, 10, 8.5, 8.5, 3.6, 7.5, 2.4, 3.8, 2.6), (12.5, 11, 10.5, 11.5, 4.0, 10, 2.8, 4.4, 2.9),
              (13.5, 11.5, 12.5, 13.5, 4.4, 12, 3.2, 5.0, 3.1), (14.5, 12.5, 14, 15.5, 4.8, 13.5, 3.6, 5.4, 3.3)],
    "baked": [(10.5, 8.5, 9.5, 6.5, 0, 4, 2.2, 3.4, 2.2), (11, 9.2, 10.5, 8.5, 3.0, 6, 2.5, 3.8, 2.5), (12, 10, 13, 11, 3.4, 7.5, 2.9, 4.4, 2.8),
              (12.5, 10.5, 15, 12.5, 3.8, 8.5, 3.2, 4.8, 3.0), (13.5, 11, 16.5, 14, 4.2, 9.5, 3.5, 5.2, 3.2)],
}


@dataclass
class Pose:
    eyes: str = "open"
    mouth: str = "smile"
    brows: str = ""
    arms: tuple[Any, Any] = (12.0, 12.0)  # left, right (as seen): degrees out from hanging down, or ("mouth"|"chest"|"head"|"belly"|"eye"|"hip", dx, dy)
    hx: float = 0  # the head, moved from where it sits
    hy: float = 0
    lift: float = 0  # the whole bear up
    sx: float = 1.0  # squash and stretch
    sy: float = 1.0
    belly: float = 1.0  # a full belly
    look: int = 0  # pupils -1 left .. 1 right
    blush: int = 1
    tears: int = 0  # 1 a tear, 2 streams
    sweat: bool = False
    flush: bool = False  # fever
    ears: tuple[float, float] = (0, 0)  # an ear down (tilt)
    legs: str = "sit"  # sit | stand | wide
    extra: tuple[str, ...] = ()
    lie: int = 0  # 90: lying with his head to the left
    dead: bool = False
    tint: Col | None = None
    tilt: float = 0  # the body leans (degrees, + to his left as seen: a slump)
    shake: float = 0
    pale: bool = False  # seriously ill: washed out, but still himself


def ramp(who: str, stage: int, branch: str, dead: bool) -> dict[str, Col]:
    if dead:
        base, dk, lt = GHOST if who == "gummy" else GHOST_BAKED
    else:
        base, dk, lt = BRANCH[who].get(branch, BASE[who]) if stage >= 2 else BASE[who]
        if who == "baked" and stage <= 1:  # dough, still baking
            k = 0.72 if stage == 0 else 0.34
            base, dk, lt = mix(base, DOUGH, k), mix(dk, (176, 150, 100), k), mix(lt, (255, 250, 230), k)
    return {"line": mix(dk, (20, 10, 24), 0.5), "shade": mix(base, dk, 0.55), "base": base, "light": mix(base, lt, 0.7), "hi": mix(lt, WHITE, 0.55),
            "dk": dk}


# ---------------------------------------------------------------------------------------------------------------- faces

E, W_, S_ = "e", "w", "s"
GUMMY_EYES: dict[str, tuple[str, ...]] = {
    "open": (".eee.", "ewwee", "ewwee", "eeeee", "eeewe", ".eee."),
    "sparkle": ("..y..", ".yyy.", "yyyyy", ".yyy.", "..y.."),
    "happy": (".....", ".eee.", "e...e", "....."),
    "closed": (".....", ".....", "e...e", ".eee."),
    "teary": (".eee.", "ewwee", "ewwee", "eeeee", "bbbbb", ".bbb."),
    "wide": (".ooo.", "owwwo", "owewo", "owwwo", ".ooo."),
    "x": ("e...e", ".e.e.", "..e..", ".e.e.", "e...e"),
    "spiral": ("eeeee", "....e", "eee.e", "e...e", "eeeee"),
    "heart": (".r.r.", "rrrrr", "rrrrr", ".rrr.", "..r.."),
    "half": (".....", "ooooo", "eeeee", "ewwee", ".eee."),
    "strain": ("e....", ".ee..", "...e.", ".ee..", "e...."),
    "side": (".eee.", "eeeww", "eeeww", "eeeee", "eweee", ".eee."),
    "mask": (),
}
BAKED_EYES: dict[str, tuple[str, ...]] = {
    "open": ("ooooo", "eeeee", "eweee", ".eee."),
    "side": ("ooooo", "wwwee", "wwwee", ".www."),
    "roll": ("ooooo", "weeew", "wwwww", ".www."),
    "closed": (".....", "eeeee"),
    "happy": (".eee.", "e...e"),
    "wide": ("ooooo", "eeeee", "ewwee", "eeeee", ".eee."),
    "x": GUMMY_EYES["x"], "spiral": GUMMY_EYES["spiral"], "heart": ("ooooo", "rr.rr", "rrrrr", ".rrr.", "..r.."),
    "half": ("ooooo", "ooooo", "eeeee", ".eee."), "teary": ("ooooo", "eeeee", "eweee", "bbbbb"), "sparkle": ("ooooo", "yyyyy", ".yyy.", "..y.."),
    "strain": GUMMY_EYES["strain"], "mask": (),
}
# grown-up heads get bigger eyes (a baby's small sprite on a small head already reads as huge)
BIG_EYES: dict[tuple[str, str], tuple[str, ...]] = {
    ("gummy", "open"): (".eeee.", "ewweee", "ewweee", "eeeeee", "eeeewe", "eeeeee", ".eeee."),
    ("gummy", "teary"): (".eeee.", "ewweee", "ewweee", "eeeeee", "eeeewe", "bbbbbb", ".bbbb."),
    ("gummy", "wide"): (".oooo.", "owwwwo", "owweoo", "owwwwo", ".oooo."),
    ("gummy", "half"): ("......", "oooooo", "eeeeee", "ewweee", "eeeeee", ".eeee."),
    ("gummy", "happy"): ("......", ".eeee.", "e....e", "......"),
    ("gummy", "closed"): ("......", "......", "e....e", ".eeee."),
    ("gummy", "sparkle"): ("...y...", "..yyy..", "yyyyyyy", ".yyyyy.", ".yy.yy.", "y.....y"),
    ("gummy", "heart"): (".rr.rr.", "rwrrrrr", "rrrrrrr", ".rrrrr.", "..rrr..", "...r..."),
    ("baked", "open"): ("oooooo", "oooooo", "eeeeee", "ewweee", ".eeee."),
    ("baked", "side"): ("oooooo", "oooooo", "wwwwee", "wwwwee", ".wwww."),
    ("baked", "roll"): ("oooooo", "oooooo", "weeeew", "wwwwww", ".wwww."),
    ("baked", "half"): ("oooooo", "oooooo", "oooooo", "eeeeee", ".eeee."),
    ("baked", "closed"): ("......", "......", "......", "eeeeee"),
    ("baked", "happy"): ("......", "......", ".eeee.", "e....e"),
}
NO_MIRROR = {"side", "roll", "strain"}
MOUTHS: dict[str, tuple[str, ...]] = {
    "smile": ("e...e", ".eee."),
    "small": (".e.e.", "..e.."),
    "grin": ("eeeeeee", "emmmmme", ".ettte.", "..eee.."),
    "o": (".ee.", "emme", ".ee."),
    "big": (".eee.", "emmme", "emtme", ".eee."),
    "wail": ("..eee..", ".emmme.", "emmmmme", "emttme.", ".eeeee."),
    "chew": ("eeeee", ".e.e."),
    "puff": (".eee.", "e...e"),
    "frown": (".eee.", "e...e"),
    "wavy": (".e.e.e", "e.e.e."),
    "pout": (".e.", "e.e"),
    "tongue": ("eeeee", ".ett.", "..t.."),
    "smirk": (".....e", "eeeee."),
    "flat": ("eeee",),
    "yawn": (".eee.", "emmme", "emmme", "emtme", ".eee."),
    "open": (".eee.", "emmme", ".eee."),
    "drool": ("eeee.", "...b.", "...b."),
    "burp": (".ee.", "emme", "emme", ".ee."),
    "kiss": ("..e", ".e.", "..e"),
    "tooth": ("e...e", ".eWe."),
    "dummy": (),
}


def _face(p: Pen, who: str, r: dict[str, Col], hx: float, hy: float, hrx: float, hry: float, pose: Pose, stage: int, f: int) -> dict[str, tuple[float, float]]:
    pal = {"e": INK, "w": WHITE, "o": r["line"], "s": r["shade"], "m": (120, 20, 50), "t": (255, 110, 136), "y": YEL, "r": RED,
           "b": (150, 210, 255), "W": WHITE}
    ex = round(hrx * 0.46)
    ey = round(hy - 1)
    # the muzzle
    mz = (hx, hy + hry * 0.42)
    p.ell(mz[0], mz[1] + 0.5, hrx * 0.42 + 0.5, hry * 0.32 + 0.5, r["shade"] if not pose.dead else r["light"])
    p.ell(mz[0], mz[1], hrx * 0.42, hry * 0.32, r["hi"] if who == "gummy" else mix(r["hi"], CREAM, 0.3))
    # cheeks
    cheek = (255, 70, 110) if who == "gummy" else (236, 150, 120)
    if pose.flush:  # a fever: a hot red forehead and burning cheeks with heat lines
        hot = (236, 34, 64)
        if who == "baked" and stage == 3:  # the crust stays golden; the fever is a red band under it, from temple to temple
            yb = hy - hry * 0.36
            p.ell(hx, yb, hrx * 0.72, 1.6, mix(r["base"], hot, 0.8))
        else:  # pinkish red, never the brown a green bear plus red makes
            p.ell(hx, hy - hry * 0.55, hrx * 0.62, hry * 0.26, mix(r["base"], (255, 50, 90), 0.75))
        for s in (-1, 1):
            cx = hx + s * (ex + 3)
            p.ell(cx, ey + 4, 4.2, 2.8, (140, 16, 40))
            p.ell(cx, ey + 4, 3.4, 2.1, hot)
            for k in (-2, 0, 2):  # the manga hatching that says "hot"
                p.px(cx + k, ey + 3, (255, 170, 180))
                p.px(cx + k - 1, ey + 4, (255, 170, 180))
    if pose.blush and not pose.dead:
        for s in (-1, 1):
            cx = hx + s * (ex + 3)
            p.rect(cx - 1, ey + 3, cx + 1, ey + 3, cheek)
            if pose.blush > 1:
                p.rect(cx - 2, ey + 4, cx + 2, ey + 4, cheek)
    eyes = GUMMY_EYES if who == "gummy" else BAKED_EYES
    kind = pose.eyes if pose.eyes in eyes else "open"
    rows = eyes[kind]
    if stage >= 2 and (who, kind) in BIG_EYES:
        rows = BIG_EYES[(who, kind)]
    if rows:
        w = len(rows[0])
        h = len(rows)
        top = ey - h // 2 - (1 if who == "gummy" and h >= 5 else 0)
        lx = hx - ex - w // 2 + pose.look
        rx = hx + ex - w // 2 + pose.look
        p.sprite(rows, pal, lx, top)
        if kind in NO_MIRROR:
            p.sprite(rows, pal, rx, top)
        else:
            p.sprite(rows, pal, rx, top, mirror=True)
            if "w" in "".join(rows) and who == "gummy":  # the shine stays top-left on both eyes
                p.sprite(rows, {k: v for k, v in pal.items() if k == "e"}, rx, top, mirror=True)
                p.sprite(rows, {k: v for k, v in pal.items() if k in "w"}, rx, top)
        if pose.tears:
            for s in (-1, 1):
                x = hx + s * ex + (1 if s > 0 else -1)
                for k in range(3 if pose.tears == 1 else 6):
                    yy = top + h + k + (f % 3 if pose.tears == 2 else 0)
                    p.px(x, yy, (130, 200, 255) if k % 2 == 0 else (190, 230, 255))
                if pose.tears == 2:  # streams, flying sideways (drama)
                    for k in range(3):
                        p.px(x + s * (2 + k + f % 2), top + h - 1 + k, (150, 210, 255))
        brow = pose.brows
        if not brow and who == "gummy" and stage >= 3 and kind in ("open", "half", "sparkle"):
            brow = "raised"  # grown-up GUMMY always looks a little pleased with himself
        if brow and who == "gummy":
            by = top - 2
            for s in (-1, 1):
                cx = hx + s * ex
                if brow == "up":  # worried: the inner ends up
                    p.line([(cx - s * 2, by - 1), (cx + s * 2, by + 1)], r["line"])
                elif brow == "down":  # determined
                    p.line([(cx - s * 2, by + 1), (cx + s * 2, by - 1)], r["line"])
                elif brow == "raised":
                    p.line([(cx - 2, by - 1), (cx + 2, by - 1)], r["line"])
        elif brow and who == "baked":
            by = top - 1
            if brow == "one":  # one eyebrow up: sarcasm
                p.line([(hx - ex - 2, by), (hx - ex + 2, by)], r["line"])
                p.line([(hx + ex - 2, by - 2), (hx + ex + 2, by - 3)], r["line"])
            elif brow == "flat":
                for s in (-1, 1):
                    p.line([(hx + s * ex - 2, by), (hx + s * ex + 2, by)], r["line"])
            elif brow == "up":
                for s in (-1, 1):
                    p.line([(hx + s * ex - s * 2, by - 1), (hx + s * ex + s * 2, by)], r["line"])
    elif kind == "mask":  # GUMMY's satin sleep mask, with eyelashes printed on it
        p.rect(hx - hrx + 1, ey - 3, hx + hrx - 1, ey + 2, (255, 160, 200))
        p.rect(hx - hrx + 1, ey - 3, hx + hrx - 1, ey - 3, (255, 210, 230))
        p.rect(hx - hrx + 1, ey + 2, hx + hrx - 1, ey + 2, (200, 90, 140))
        for s in (-1, 1):
            cx = hx + s * ex
            p.line([(cx - 2, ey), (cx - 1, ey + 1), (cx + 1, ey + 1), (cx + 2, ey)], INK)
            for k in (-2, 0, 2):
                p.px(cx + k, ey + 2, INK)
    # nose
    ny = round(mz[1] - hry * 0.22)
    if pose.extra and "rednose" in pose.extra:
        p.ell(hx, ny + 0.5, 2, 1.6, (255, 60, 70))
        p.px(hx - 1, ny, (255, 170, 170))
    else:
        p.rect(hx - 1, ny, hx + 1, ny, INK)
        p.px(hx, ny + 1, INK)
    # mouth
    m = pose.mouth
    if who == "gummy" and stage == 0 and m in ("smile", "small") and not pose.dead:
        m = "dummy"  # the baby has a dummy
    elif who == "gummy" and stage == 1 and m == "smile":
        m = "tooth"
    if m == "chew":
        m = "chew" if (f // 2) % 2 == 0 else "puff"
    my = ny + 2
    mouth_at = (hx, my + 1)
    if m == "dummy":  # the baby's dummy
        p.ell(hx, my + 1.5, 3, 2, (100, 200, 210))
        p.ell(hx, my + 1.5, 1.5, 1, (180, 240, 246))
        p.ell(hx, my + 4, 1.6, 1.6, (255, 150, 190))
        p.px(hx, my + 4, WHITE)
    elif m in MOUTHS:
        rows = MOUTHS[m]
        mw = len(rows[0])
        x0 = hx - mw // 2 + (1 if m == "smirk" else 0)
        if who == "baked" and m in ("smile", "frown", "flat"):  # his mouth sits a little lopsided
            x0 += 1
        p.sprite(rows, pal, x0, my)
        mouth_at = (hx, my + len(rows) / 2)
    if pose.sweat:
        sx = hx + hrx - 2
        p.sprite((".b.", "bbb", "bwb", ".b."), {"b": (150, 210, 255), "w": WHITE}, sx, hy - hry + 2)
    return {"mouth": mouth_at, "eye": (hx, ey)}


# ---------------------------------------------------------------------------------------------------------------- the body


def _arm_dir(side: int, spec: Any, sh: tuple[float, float], pts: dict[str, tuple[float, float]], length: float) -> tuple[float, float, float]:
    """(dx, dy, length) of an arm from the shoulder."""
    if isinstance(spec, (int, float)):
        a = math.radians(spec)
        return side * math.sin(a), math.cos(a), length
    name, dx, dy = spec
    tx, ty = pts[name]
    tx, ty = tx + dx * side * -1 if name == "hip" else tx + dx, ty + dy
    vx, vy = tx - sh[0], ty - sh[1]
    d = math.hypot(vx, vy) or 1.0
    return vx / d, vy / d, max(3.0, min(d, length * 1.5))


def draw(who: str, stage: int, branch: str, pose: Pose, f: int, outfit: str = "", crown: bool = False) -> tuple[Image.Image, dict[str, Any]]:
    """The bear on a BW x BH sprite (feet on GY) and the points things attach to. Three layers: the body, the head, the arms; lying down,
    the body and arms turn on their side and the head stays upright on top (propped on the armrest)."""
    stage = max(0, min(4, stage))
    branch = branch if stage >= 2 else ""
    r = ramp(who, stage, branch, pose.dead)
    hrx, hry, brx, bry, er, al, aw, frx, fry = (v * K for v in GEOM[who][stage])
    brx, bry = brx * pose.sx, bry * pose.sy
    belly = pose.belly
    body, head, arms = new(BW, BH), new(BW, BH), new(BW, BH)
    p, ph, pa = Pen(body), Pen(head), Pen(arms)
    gy = GY - pose.lift
    by = gy - fry - bry * 0.78
    if who == "baked":
        by += 1
    hx, hy = CX + pose.hx + pose.shake, by - bry - hry * (0.52 if who == "gummy" else 0.42) + pose.hy
    bx = CX + pose.shake * 0.5
    pts: dict[str, Any] = {"head": (hx, hy), "chest": (bx, by - bry * 0.4), "belly": (bx, by + bry * 0.25), "hip": (bx, by + bry * 0.1)}
    orbit = stage == 4 and not pose.dead
    if orbit:
        _orbit(p, who, bx, by, brx, bry, hx, hy, hrx, hry, f, back=True)
    _outfit(p, outfit, "back", hx, hy, hrx, hry, bx, by, brx, bry, f)
    if who == "gummy" and stage == 3 and not pose.dead and OUTFIT_LAYER.get(outfit) != "back":  # grown up: a star's cape, gold edged
        _cape(p, bx, by, brx, bry, f)
    shoulders = [(bx - brx * 0.78, by - bry * 0.5), (bx + brx * 0.78, by - bry * 0.5)]
    # the body
    p.blob(bx, by, brx, bry, r["base"], r["shade"], r["light"], r["line"], ang=pose.tilt)
    if who == "gummy":
        p.ell(bx, by + bry * 0.22, brx * 0.6 * belly, bry * 0.55, r["light"])
        p.ell(bx - 1, by + bry * 0.1, brx * 0.3, bry * 0.25, r["hi"])
    else:
        p.blob(bx, by + bry * 0.32, brx * 1.06 * belly, bry * 0.72 * min(belly, 1.25), r["base"], r["shade"], r["light"], r["line"], shine=None, lit=0)
        p.ell(bx + 0.5, by + bry * 0.3, brx * 0.72 * belly, bry * 0.58 * min(belly, 1.25), mix(r["light"], CREAM, 0.15))
        if stage >= 3:  # a belly button
            p.px(bx, by + bry * 0.45, r["shade"])
        if stage >= 2 and not pose.dead:  # crumbs on the belly
            for dx, dy in ((-4, 0.1), (3, 0.3), (5, -0.05)):
                p.rect(bx + dx, by + bry * dy, bx + dx + 1, by + bry * dy, (196, 150, 80))
    if pose.legs != "none":
        spread = brx * (0.62 if pose.legs == "sit" else 0.4 if pose.legs == "stand" else 0.85)
        for s in (-1, 1):
            fx, fy = bx + s * spread, gy - fry
            p.blob(fx, fy, frx, fry, r["base"], r["shade"], r["light"], r["line"], shine=None)
            if pose.legs == "sit" and frx >= 4:
                p.ell(fx, fy + 0.3, frx * 0.5, fry * 0.5, r["hi"])
    if stage == 0 and who == "baked" and not pose.dead:  # the baking tray he sits on
        p.rect(bx - brx - 7, gy, bx + brx + 7, gy + 1, (176, 180, 200))
        p.rect(bx - brx - 7, gy + 2, bx + brx + 7, gy + 2, (100, 104, 130))
        p.rect(bx - brx - 8, gy - 1, bx - brx - 7, gy + 1, (176, 180, 200))
        p.rect(bx + brx + 7, gy - 1, bx + brx + 8, gy + 1, (176, 180, 200))
    _stage_body(p, who, stage, bx, by, brx, bry, hx, hy, hrx, hry, f, r, pose)
    _branch_body(p, who, branch, stage, bx, by, brx, bry, f, r)  # over the stage marks, so a galaxy belly never hides the medal
    # the head (on its own layer)
    if er:
        for i, s in enumerate((-1, 1)):
            drop = pose.ears[i]
            if who == "gummy":
                ex, ey = hx + s * hrx * 0.72, hy - hry * 0.78 + drop
                ph.blob(ex, ey, er, er, r["base"], r["shade"], r["light"], r["line"], shine=None)
                ph.ell(ex, ey + 0.5, er * 0.5, er * 0.5, r["hi"])
            else:  # BAKED's ears flop: from stage 2 one is folded, from stage 3 both
                folded = stage >= 3 or (stage == 2 and s > 0)
                ex, ey = hx + s * hrx * 0.82, hy - hry * 0.62 + drop + (1.5 if folded else 0)
                if folded:
                    ph.blob(ex, ey, er + 0.5, er * 0.72, r["base"], r["shade"], r["light"], r["line"], ang=s * 30, shine=None)
                    ph.line([(ex - s * er * 0.6, ey - 0.5), (ex + s * er * 0.5, ey + er * 0.4)], r["shade"])
                else:
                    ph.blob(ex, ey, er, er, r["base"], r["shade"], r["light"], r["line"], shine=None)
                    ph.ell(ex, ey + 0.5, er * 0.5, er * 0.5, r["hi"])
                if stage >= 3 and not pose.dead:  # twice-baked: toasted ear tips
                    ph.ell(ex + s * 1, ey - 1, er * 0.55, er * 0.4, CRUST)
    if who == "baked" and stage >= 3 and not pose.dead:  # a double chin
        ph.ell(hx, hy + hry * 0.86, hrx * 0.62, 2.8, r["line"])
        ph.ell(hx, hy + hry * 0.86, hrx * 0.6, 2.0, r["shade"])
    ph.blob(hx, hy, hrx, hry, r["base"], r["shade"], r["light"], r["line"])
    if who == "baked" and stage == 0 and not pose.dead:  # raw dough is lumpy
        for dx, dy, rr in ((-hrx * 0.62, -hry * 0.62, 3.5), (hrx * 0.45, -hry * 0.8, 3), (hrx * 0.85, -hry * 0.1, 2.5)):
            ph.ell(hx + dx, hy + dy, rr + 1, rr * 0.8 + 1, r["line"])
            ph.ell(hx + dx, hy + dy, rr, rr * 0.8, r["base"])
            ph.px(hx + dx - 1, hy + dy - 1, r["light"])
        ph.ell(hx, hy, hrx - 1, hry - 1, r["base"])
        ph.ell(hx - hrx * 0.36, hy - hry * 0.42, hrx * 0.34, hry * 0.26, r["light"])
    if who == "baked" and stage == 3 and not pose.dead:  # a toasted top
        _crust(ph, hx, hy, hrx, hry)
    pts.update(_face(ph, who, r, hx, hy, hrx, hry, pose, stage, f))
    _stage_head(ph, who, stage, hx, hy, hrx, hry, f, r, pose)
    _branch_head(ph, who, branch, stage, hx, hy, hrx, hry, f, r)
    _outfit(ph, outfit, "head", hx, hy, hrx, hry, bx, by, brx, bry, f)
    _outfit(ph, outfit, "body", hx, hy, hrx, hry, bx, by, brx, bry, f)  # what's worn round the neck sits over the chin
    if crown:
        _crown(ph, hx, hy - hry - 2, f)
    # the arms
    hands = []
    for i, s in enumerate((-1, 1)):
        spec = pose.arms[i]
        if spec is None:
            hands.append(shoulders[i])
            continue
        if isinstance(spec, tuple) and spec[0] == "hip":  # a hand on the hip: the elbow sticks out (two segments)
            sx, sy = shoulders[i]
            ex, ey = sx + s * al * 0.5, sy + al * 0.42
            hx2, hy2 = bx + s * brx * 0.92, by + bry * 0.18
            for (x0, y0), (x1, y1) in (((sx, sy), (ex, ey)), ((ex, ey), (hx2, hy2))):
                ln = math.hypot(x1 - x0, y1 - y0)
                ang = math.degrees(math.atan2(y1 - y0, x1 - x0))
                pa.blob((x0 + x1) / 2, (y0 + y1) / 2, ln / 2 + aw * 0.5, aw, r["base"], r["shade"], r["light"], r["line"], ang=ang, shine=None)
            hands.append((hx2, hy2))
            continue
        dx, dy, ln = _arm_dir(s, spec, shoulders[i], pts, al)
        sx, sy = shoulders[i]
        cx, cy = sx + dx * ln / 2, sy + dy * ln / 2
        ang = math.degrees(math.atan2(dy, dx))
        pa.blob(cx, cy, ln / 2 + aw * 0.5, aw, r["base"], r["shade"], r["light"], r["line"], ang=ang, shine=None)
        hx2, hy2 = sx + dx * ln, sy + dy * ln
        if aw >= 2.6:
            pa.ell(hx2, hy2, aw * 0.75, aw * 0.75, r["light"])
        hands.append((hx2, hy2))
    pts["hands"] = hands
    pts["top"] = (hx, hy - hry - (er if who == "gummy" else 0))
    if orbit:
        _orbit(pa, who, bx, by, brx, bry, hx, hy, hrx, hry, f, back=False)
    for lay in (body, head, arms):
        if pose.tint:
            _tint(lay, pose.tint)
        if pose.pale:
            _pale(lay)
    if pose.lie and who == "baked":
        out = _lie_baked(head, pts, r, pose, stage, f, hx, hy, hrx, hry)
    elif pose.lie:
        out = _lie_compose(body, head, arms, pts, pose.lie, hx, hy, hrx, hry)
    else:
        out = body
        out.alpha_composite(head)
        out.alpha_composite(arms)
    if stage == 4 and not pose.dead:  # an aura
        out = _aura(out, (255, 236, 160) if who == "gummy" else (200, 186, 255), f)
    return out, pts


CRUST: Col = (214, 156, 78)


def _crust(p: Pen, hx: float, hy: float, hrx: float, hry: float) -> None:
    """Twice-baked: a golden-brown crust on the top of his head."""
    top = hy - hry
    for y in range(int(top), int(hy - hry * 0.45)):
        t = (y - hy) / hry
        half = hrx * math.sqrt(max(0.0, 1 - t * t)) - 1
        if half > 0:
            p.rect(hx - half, y, hx + half, y, CRUST if y > top + 1 else (236, 190, 110))
    for dx in (-hrx * 0.4, 0, hrx * 0.35):
        p.px(hx + dx, hy - hry * 0.65, (170, 110, 50))
    p.rect(hx - hrx * 0.5, hy - hry * 0.45, hx + hrx * 0.5, hy - hry * 0.45, (190, 130, 60))


def _tint(im: Image.Image, c: Col) -> None:
    """Queasy, shocked or frozen: the whole layer takes on a colour."""
    a = im.split()[3]
    rgb = im.convert("RGB")
    solid = Image.new("RGB", im.size, c)
    from PIL import ImageChops

    mixed = Image.blend(rgb, ImageChops.multiply(rgb, solid), 0.6)
    mixed.putalpha(a)
    im.paste(mixed, (0, 0))


def _pale(im: Image.Image) -> None:
    """Seriously ill: the colour drains towards a soft grey-lilac; the outlines and the face stay readable."""
    from PIL import ImageOps

    a = im.split()[3]
    rgb = im.convert("RGB")
    soft = Image.blend(ImageOps.grayscale(rgb).convert("RGB"), Image.new("RGB", im.size, (236, 230, 244)), 0.3)
    mixed = Image.blend(rgb, soft, 0.55)
    mixed.putalpha(a)
    im.paste(mixed, (0, 0))


def _aura(im: Image.Image, c: Col, f: int) -> Image.Image:
    from app.gummy_game.pixel_kit import outline

    o = outline(im, c if f % 4 < 2 else mix(c, WHITE, 0.4))
    return o.crop((1, 1, 1 + im.width, 1 + im.height))


def _orbit(p: Pen, who: str, bx: float, by: float, brx: float, bry: float, hx: float, hy: float, hrx: float, hry: float, f: int, back: bool) -> None:
    """Stage 4: GUMMY has a halo of stars round his head; BAKED a ring of crumbs round his middle, like a planet."""
    n = 7 if who == "gummy" else 12
    for k in range(n):
        a = 2 * math.pi * k / n + f * 0.25
        front = math.sin(a) > 0
        if front == back:
            continue
        if who == "gummy":
            x, y = hx + (hrx + 6) * math.cos(a), hy - hry - 2 + 3.5 * math.sin(a)
            _star(p, x, y, 2.4, YEL if k % 2 else WHITE, GOLD_D)
        else:
            x, y = bx + (brx + 10) * math.cos(a), by + 2 + 5 * math.sin(a)
            c = (226, 166, 84) if k % 3 else (255, 226, 150)
            p.ell(x, y, 2.4, 1.8, (130, 80, 40))
            p.ell(x, y, 1.6, 1.2, c)


SCENE: tuple[int, int] = (160, 140)  # BAKED lying down is drawn straight onto the scene (pts["scene"]): stretched along his couch


def _limb(p: Pen, a: tuple[float, float], b: tuple[float, float], w: float, r: dict[str, Col], paw: bool = True) -> None:
    ln = math.hypot(b[0] - a[0], b[1] - a[1])
    ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
    p.blob((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, ln / 2 + w * 0.5, w, r["base"], r["shade"], r["light"], r["line"], ang=ang, shine=None)
    if paw and w >= 2.6:
        p.ell(b[0], b[1], w * 0.75, w * 0.75, r["light"])


def _lie_baked(head: Image.Image, pts: dict[str, Any], r: dict[str, Col], pose: Pose, stage: int, f: int, hx: float, hy: float, hrx: float,
               hry: float) -> Image.Image:
    """BAKED flat out on the couch, side on: his head propped on a cushion on the left armrest, his body long along the seat with the belly
    a round hill on top, one arm dangling off the front, a paw on the belly and his feet crossed up on the far armrest. As a ghost the
    same lounge floats above the couch with a wisp for legs."""
    g = GEOM["baked"][stage]
    brx, bry, aw, frx, fry = g[2] * K, g[3] * K, g[6] * K, g[7] * K, g[8] * K
    ln, th = brx * 1.25, bry * 0.7  # half length, half thickness
    ghost = pose.dead
    seat = 95 - (18 + pose.lift if ghost else 0)
    bx = 80 + (hrx * 1.15 - (frx * 2 if not ghost else th * 1.4)) / 2
    by = seat - th
    nhx, nhy = bx - ln - hrx * 0.15, by - th * 0.4 - hry * 0.35
    out = new(*SCENE)
    p = Pen(out)
    if not ghost:  # a cushion under his head
        cx, cy = nhx - hrx * 0.2, seat - 4
        p.ell(cx, cy, hrx * 0.95 + 1, 6.5, (150, 96, 40))
        p.ell(cx, cy, hrx * 0.95, 5.5, (246, 204, 104))
        p.ell(cx - 2, cy - 2, hrx * 0.55, 2, (255, 232, 160))
        p.rect(cx - hrx * 0.6, cy + 1, cx + hrx * 0.6, cy + 1, (226, 170, 70))
    if ghost:  # a wisp instead of legs, curling up at the end
        w = (0, 1, 1, 0, -1, -1)[f % 6]
        for k, (dx, dy, rr) in enumerate(((ln * 0.9, 0, 0.75), (ln + th * 0.55, -th * 0.3 + w, 0.5), (ln + th * 1.0, -th * 0.75 + w, 0.32))):
            p.blob(bx + dx, by + dy, th * rr * 1.1, th * rr, r["base"], r["shade"], r["light"], r["line"], shine=None)
    else:  # the far leg lies along the seat, its foot on the armrest
        _limb(p, (bx + ln * 0.6, by + th * 0.35), (bx + ln + frx * 0.6, by + th * 0.3), fry * 1.15, r, paw=False)
        p.blob(bx + ln + frx * 0.8, by + th * 0.1, fry * 1.05, frx * 1.05, r["base"], r["shade"], r["light"], r["line"], shine=None)
    p.blob(bx, by, ln, th, r["base"], r["shade"], r["light"], r["line"])
    # the belly: a hill on top of him
    bcx, bcy = bx + ln * 0.12, by - th * 0.45
    brx2, bry2 = ln * 0.62 * pose.belly, th * 1.15 * min(pose.belly, 1.25)
    p.blob(bcx, bcy, brx2, bry2, r["base"], r["shade"], r["light"], r["line"], shine=None, lit=0)
    p.ell(bcx + 0.5, bcy - 0.5, brx2 * 0.76, bry2 * 0.7, mix(r["light"], CREAM, 0.15))
    if not ghost:
        if stage >= 3:
            p.px(bcx, bcy - 1, r["shade"])
        if stage >= 2:
            for dx, dy in ((-5, -0.3), (3, -0.55), (7, -0.1)):
                p.rect(bcx + dx, bcy + bry2 * dy, bcx + dx + 1, bcy + bry2 * dy, (196, 150, 80))
        # the near leg, crossed over and up on the armrest: a foot with its sole to us
        hip = (bx + ln * 0.6, by - th * 0.1)
        foot = (bx + ln + frx * 0.9, by - th * 0.95)
        _limb(p, hip, foot, fry * 1.15, r, paw=False)
        p.blob(foot[0], foot[1], fry * 1.15, frx * 1.1, r["base"], r["shade"], r["light"], r["line"], shine=None)
        p.ell(foot[0] + 0.5, foot[1] + 0.5, fry * 0.6, frx * 0.55, r["hi"])
        for k in (-1, 0, 1):
            p.px(foot[0] + fry * 0.75, foot[1] + k * frx * 0.55, r["hi"])
    belly_top = (bcx, bcy - bry2 * 0.55)
    hand = [(bx - ln * 0.3 - 2, seat + (10 if not ghost else 8)), belly_top]
    for i in (0, 1):
        spec = pose.arms[i]
        if isinstance(spec, tuple) and spec[0] == "belly":
            hand[i] = (belly_top[0] + spec[1] - 3, belly_top[1] + spec[2] + 2)
        elif i == 1 and isinstance(spec, (int, float)):
            hand[i] = (bx - ln * 0.05, by - th * 0.35)
    # the paw on his belly goes behind his head; the dangling arm is in front of everything
    _limb(p, (bx - ln * 0.55, by - th * 0.55), hand[1], aw, r)
    dx, dy = int(round(nhx - hx)), int(round(nhy - hy))
    lay = new(*SCENE)
    lay.paste(head, (dx, dy))
    out.alpha_composite(lay)
    _limb(p, (bx - ln * 0.3, by + th * 0.1), hand[0], aw, r)
    if pose.tint:
        _tint(out, pose.tint)
    if pose.pale:
        _pale(out)
    for k in ("head", "mouth", "eye", "top"):
        if k in pts:
            pts[k] = (pts[k][0] + dx, pts[k][1] + dy)
    pts.update({"belly": belly_top, "chest": (bx - ln * 0.4, by - th), "hip": (bx + ln * 0.6, by), "hands": hand, "scene": True})
    return out


def _lie_compose(body: Image.Image, head: Image.Image, arms: Image.Image, pts: dict[str, Any], ang: int, hx: float, hy: float, hrx: float,
                 hry: float) -> Image.Image:
    w, h = body.size
    if ang == 90:  # the head to the left
        rot = Image.Transpose.ROTATE_90
        f = lambda x, y: (y, w - 1 - x)  # noqa: E731
    else:
        rot = Image.Transpose.ROTATE_270
        f = lambda x, y: (h - 1 - y, x)  # noqa: E731
    out = body.transpose(rot)
    out.alpha_composite(arms.transpose(rot))
    nhx, nhy = f(hx, hy)
    # the head stays upright, propped up where his neck now is
    dx = int(round(nhx - hx + (hrx * 0.35 if ang == 90 else -hrx * 0.35)))
    dy = int(round(nhy - hy - hry * 0.55))
    big = new(max(out.width, head.width) + abs(dx) + 4, max(out.height, head.height) + abs(dy) + 4)
    ox, oy = max(0, -dx), max(0, -dy)
    big.alpha_composite(out, (ox, oy))
    big.alpha_composite(head, (ox + dx, oy + dy))
    for k, v in list(pts.items()):
        if k in ("head", "mouth", "eye", "top"):
            pts[k] = (v[0] + dx + ox, v[1] + dy + oy)
        elif k == "hands":
            pts[k] = [(lambda q: (q[0] + ox, q[1] + oy))(f(*q)) for q in v]
        elif isinstance(v, tuple) and len(v) == 2:
            q = f(*v)
            pts[k] = (q[0] + ox, q[1] + oy)
    return big


def _stage_body(p: Pen, who: str, stage: int, bx: float, by: float, brx: float, bry: float, hx: float, hy: float, hrx: float, hry: float, f: int,
                r: dict[str, Col], pose: Pose) -> None:
    if pose.dead:
        return
    if who == "gummy":
        if stage == 0:  # a bib
            p.ell(bx, by - bry * 0.45, brx * 0.75, bry * 0.5, (255, 150, 190))
            p.ell(bx, by - bry * 0.48, brx * 0.65, bry * 0.4, WHITE)
            p.px(bx, by - bry * 0.4, (255, 150, 190))
        elif stage == 2:  # a gold chain with a coin
            for k in range(-6, 7):
                x, y = bx + k * brx / 8, by - bry * 0.7 + (36 - k * k) * 0.16
                p.rect(x, y, x + 1, y + 1, GOLD if k % 2 else YEL)
            p.ell(bx, by - bry * 0.7 + 8, 3.2, 3.2, GOLD_D)
            p.ell(bx, by - bry * 0.7 + 8, 2.4, 2.4, YEL)
            p.px(bx, by - bry * 0.7 + 8, GOLD_D)
        elif stage == 3:  # a gold star on his chest
            _star(p, bx, by - bry * 0.1, 4, YEL, GOLD_D)
        elif stage == 4:  # full of stars
            p.ell(bx, by + bry * 0.15, brx * 0.62, bry * 0.6, mix(r["base"], (60, 30, 120), 0.55))
            for i, (dx, dy) in enumerate(((-0.3, -0.1), (0.25, 0.1), (-0.05, 0.4), (0.35, 0.45), (-0.4, 0.4), (0.0, -0.05))):
                c = WHITE if (f // 2 + i) % 3 else YEL
                p.px(bx + dx * brx, by + dy * bry, c)
            _star(p, bx + 2, by + bry * 0.2, 2, YEL, None)
    else:
        if stage == 0:  # flour
            for i, (dx, dy) in enumerate(((-12, -8), (11, -4), (-14, 6), (13, 8), (-6, -16))):
                if (f // 3 + i) % 3:
                    p.px(bx + dx, by + dy, WHITE)
        elif stage == 1:  # pale, not-quite-baked patches
            p.ell(bx - brx * 0.4, by - bry * 0.1, 2.5, 2, mix(r["base"], DOUGH, 0.6))
            p.ell(bx + brx * 0.45, by + bry * 0.2, 2, 1.6, mix(r["base"], DOUGH, 0.6))
        elif stage == 4:  # cosmic: speckles
            for i, (dx, dy) in enumerate(((-0.4, 0.0), (0.3, -0.2), (0.1, 0.5), (-0.2, 0.55), (0.5, 0.35))):
                p.px(bx + dx * brx, by + dy * bry, WHITE if (f + i) % 3 else (200, 180, 255))


def _cape(p: Pen, bx: float, by: float, brx: float, bry: float, f: int) -> None:
    """Stage 3 GUMMY: a short royal-purple cape with a gold edge, flaring out either side of him."""
    sw = (0, 1, 1, 0)[(f // 2) % 4]
    neck = by - bry * 0.8
    for s in (-1, 1):
        pts = [(bx + s * brx * 0.3, neck), (bx + s * brx * 0.95, neck + 1), (bx + s * (brx * 1.45 + sw), by + bry + 1), (bx + s * brx * 0.5, by + bry)]
        p.poly(pts, (126, 60, 200), (60, 20, 110))
        p.line([pts[1], pts[2]], GOLD)


def _stage_head(p: Pen, who: str, stage: int, hx: float, hy: float, hrx: float, hry: float, f: int, r: dict[str, Col], pose: Pose) -> None:
    if pose.dead:
        return
    top = hy - hry
    if who == "gummy":
        if stage == 0:  # a single jelly curl
            p.line([(hx, top + 1), (hx, top - 2), (hx + 2, top - 3), (hx + 3, top - 1), (hx + 1, top)], r["line"])
            p.px(hx + 1, top - 2, r["light"])
            p.px(hx + 2, top - 2, r["base"])
        elif stage == 1:  # a toddler's tuft, three jelly spikes, and a plaster from walking into things
            for i, dx in enumerate((-3, 0, 3)):
                h = 6 if i == 1 else 4
                p.poly([(hx + dx - 2, top + 2), (hx + dx + (i - 1), top - h), (hx + dx + 2, top + 2)], r["base"], r["line"])
                p.px(hx + dx, top - h + 2, r["light"])
            x, y = hx + hrx * 0.55, top + hry * 0.45
            p.rect(x - 3, y - 1, x + 3, y + 1, (255, 214, 170))
            p.rect(x - 1, y - 1, x + 1, y + 1, (236, 180, 140))
            p.px(x - 3, y - 1, (200, 150, 120))
        elif stage == 4:  # stars in the head too
            for i, (dx, dy) in enumerate(((-0.55, -0.3), (0.6, -0.5), (0.2, -0.75))):
                p.px(hx + dx * hrx, hy + dy * hry, WHITE if (f + i) % 3 else YEL)
    else:
        if stage == 1 and not pose.lie:  # half-baked: still warm from the oven, steam curling off his head (not lying down: it would rise sideways)
            for k, dx in enumerate((-4, 3)):
                o = (f + k * 2) % 4
                p.line([(hx + dx, top - 2 - o), (hx + dx + 1, top - 4 - o), (hx + dx, top - 6 - o), (hx + dx + 1, top - 8 - o)], (250, 246, 236))
        if stage == 4:
            for i, (dx, dy) in enumerate(((-0.6, -0.4), (0.55, -0.55))):
                p.px(hx + dx * hrx, hy + dy * hry, WHITE if (f + i) % 3 else (200, 180, 255))


def _star(p: Pen, x: float, y: float, s: float, c: Col, line: Col | None) -> None:
    pts = []
    for i in range(10):
        a = -math.pi / 2 + i * math.pi / 5
        rr = s if i % 2 == 0 else s * 0.45
        pts.append((x + rr * math.cos(a), y + rr * math.sin(a)))
    p.poly(pts, c, line)


def _heart(p: Pen, x: float, y: float, s: float, c: Col) -> None:
    """A heart s pixels across each lobe, centred on (x, y)."""
    r = s * 0.5
    p.ell(x - r * 0.95, y - r * 0.4, r, r, c)
    p.ell(x + r * 0.95, y - r * 0.4, r, r, c)
    p.poly([(x - s * 0.97, y - r * 0.2), (x + s * 0.97, y - r * 0.2), (x, y + s)], c)


def _crown(p: Pen, x: float, y: float, f: int) -> None:
    rows = ("y...y...y", "yy.yWy.yy", "yyyyyyyyy", "yyyyyyyyy", "yryybyyry", "YYYYYYYYY")
    p.paste(spr(rows, {"y": YEL, "Y": GOLD_D, "r": RED, "b": BLUE, "W": WHITE}, (110, 66, 20)), x - 5, y - 6)
    if f % 6 < 3:
        p.px(x + 6, y - 7, WHITE)
        p.px(x + 7, y - 8, (255, 250, 200))


# ---------------------------------------------------------------------------------------------------------------- branches (stage 2+)


def _branch_body(p: Pen, who: str, branch: str, stage: int, bx: float, by: float, brx: float, bry: float, f: int, r: dict[str, Col]) -> None:
    if branch == "foodie":  # an apron with a fork and spoon
        p.poly([(bx - brx * 0.55, by - bry * 0.55), (bx + brx * 0.55, by - bry * 0.55), (bx + brx * 0.7, by + bry * 0.75), (bx - brx * 0.7, by + bry * 0.75)],
               WHITE, (200, 150, 150))
        p.line([(bx - 2, by - bry * 0.2), (bx - 2, by + bry * 0.4)], GREY_D)
        p.px(bx - 3, by - bry * 0.2, GREY_D)
        p.px(bx - 1, by - bry * 0.2, GREY_D)
        p.line([(bx + 2, by - bry * 0.1), (bx + 2, by + bry * 0.4)], GREY_D)
        p.ell(bx + 2, by - bry * 0.18, 1.5, 2, GREY_D)
    elif branch == "athlete":  # a big gold medal with a star, on a red-white-blue ribbon
        for s in (-1, 1):
            p.poly([(bx + s * brx * 0.45, by - bry * 0.75), (bx + s * brx * 0.45 + s * 3, by - bry * 0.7), (bx + s * 2, by - 1), (bx + s * 0.5 - s * 1.5, by - 2)],
                   BLUE if s < 0 else RED, INK)
        p.ell(bx, by + 3, 6, 6, (110, 66, 20))
        p.ell(bx, by + 3, 5, 5, GOLD_D)
        p.ell(bx, by + 3, 4, 4, YEL)
        _star(p, bx, by + 3, 2.8, WHITE, None)
        p.px(bx - 3, by + 1, (255, 250, 210))
    elif branch == "rascal":  # a chunky studded collar
        y = by - bry * 0.8
        p.rect(bx - brx * 0.64, y - 1, bx + brx * 0.64, y + 3, INK)
        p.rect(bx - brx * 0.62, y, bx + brx * 0.62, y + 2, (60, 50, 80))
        for k in range(-2, 3):
            sx = bx + k * brx * 0.24
            p.rect(sx - 1, y, sx, y + 1, (236, 240, 250))
            p.px(sx, y + 1, (150, 156, 176))
    elif branch == "sweetheart":  # a big beating heart on the belly
        k = 1 if f % 4 < 2 else 0
        _heart(p, bx, by + 1, 6 + k, (150, 10, 40))
        _heart(p, bx, by + 1, 5 + k, RED)
        p.rect(bx - 4, by - 2, bx - 3, by - 1, (255, 200, 210))
    elif branch == "dreamer":  # a crescent moon on the belly, and a twinkle
        p.ell(bx, by + 1, 6.5, 6.5, (110, 80, 30))
        p.ell(bx, by + 1, 5.5, 5.5, (255, 226, 120))
        p.ell(bx + 3, by - 1, 5, 5, (110, 80, 30))
        p.ell(bx + 3.5, by - 1.5, 4.5, 4.5, r["light"])
        if f % 6 < 4:
            _star(p, bx + 6, by + 6, 2.4, WHITE, None)


def _branch_head(p: Pen, who: str, branch: str, stage: int, hx: float, hy: float, hrx: float, hry: float, f: int, r: dict[str, Col]) -> None:
    top = hy - hry
    if branch == "scholar":  # round glasses and a mortarboard with a swinging tassel
        for s in (-1, 1):
            cx = hx + s * round(hrx * 0.46)
            for t in range(0, 360, 20):
                a = math.radians(t)
                p.px(cx + 4.6 * math.cos(a), hy - 1 + 4.2 * math.sin(a), INK)
        p.line([(hx - 1, hy - 2), (hx + 1, hy - 2)], INK)
        p.poly([(hx - 11, top - 1), (hx, top - 6), (hx + 11, top - 1), (hx, top + 3)], (54, 46, 92), INK)
        p.rect(hx - 6, top, hx + 6, top + 3, (70, 60, 116))
        sw = (0, 1, 0, -1)[(f // 2) % 4]
        p.line([(hx + 9, top - 1), (hx + 10 + sw, top + 7)], YEL)
        p.rect(hx + 9 + sw, top + 7, hx + 11 + sw, top + 9, YEL)
    elif branch == "athlete":  # a sweatband
        p.rect(hx - hrx + 2, top + 3, hx + hrx - 2, top + 5, WHITE)
        p.rect(hx - hrx + 2, top + 4, hx + hrx - 2, top + 4, RED)
    elif branch == "rascal":  # a purple mohawk and a fang
        for i, dx in enumerate((-4, 0, 4)):
            h = 7 if i == 1 else 5
            p.poly([(hx + dx - 3, top + 3), (hx + dx + (i - 1) * 2, top - h + (f // 3) % 2), (hx + dx + 3, top + 3)], (130, 70, 220), (70, 30, 140))
        p.px(hx - 2, hy + hry * 0.62, WHITE)
        p.px(hx - 2, hy + hry * 0.62 + 1, WHITE)
    elif branch == "sweetheart":  # a big bow on the ear
        x, y = hx + hrx * 0.7, top + 1
        for s in (-1, 1):
            p.poly([(x, y), (x + s * 7, y - 5), (x + s * 8, y), (x + s * 7, y + 5)], (255, 90, 160), (120, 20, 70))
            p.px(x + s * 5, y - 2, (255, 200, 226))
        p.ell(x, y, 2.5, 2.5, (120, 20, 70))
        p.ell(x, y, 1.6, 1.6, (255, 150, 200))
    elif branch == "dreamer":  # a sleepy star on a string, bobbing over him
        o = (0, 1, 1, 0)[(f // 2) % 4]
        p.line([(hx + hrx - 2, top - 2), (hx + hrx + 3, top - 8 + o)], (230, 230, 250))
        _star(p, hx + hrx + 5, top - 12 + o, 6.2, (90, 60, 20), None)
        _star(p, hx + hrx + 5, top - 12 + o, 5, (255, 236, 130), (210, 150, 30))
        p.px(hx + hrx + 4, top - 13 + o, WHITE)
    elif branch == "foodie":  # a little chef's toque
        for dx in (-4, 0, 4):
            p.ell(hx + dx, top - 4, 3.5, 3.5, (220, 216, 226))
            p.ell(hx + dx, top - 4, 2.8, 2.8, WHITE)
        p.rect(hx - 6, top - 3, hx + 6, top + 2, WHITE)
        p.rect(hx - 6, top + 2, hx + 6, top + 2, (220, 216, 226))


# ---------------------------------------------------------------------------------------------------------------- outfits (every one the live game has)

OUTFIT_LAYER = {"cape": "back", "champ_robe": "back", "scarf": "body", "whistle": "body", "apron": "body", "champ_belt": "body", "champ_medal": "body",
                "tie": "body"}
OUTFITS = ("flower", "scarf", "nightcap", "moustache", "headphones", "whistle", "apron", "shades", "cape", "chefhat", "party", "wizard", "crown",
           "champ_belt", "champ_laurel", "champ_medal", "champ_robe", "tie")


def _outfit(p: Pen, name: str, layer: str, hx: float, hy: float, hrx: float, hry: float, bx: float, by: float, brx: float, bry: float, f: int) -> None:
    if name == "champ_robe" and layer == "body":  # the robe's front edges, white with ermine spots, over his chest
        neck = by - bry * 0.8
        for s in (-1, 1):
            x = bx + s * brx * 0.55
            p.poly([(x - 2, neck + 2), (x + 2, neck + 2), (x + 2 + s * 2, by + bry), (x - 2 + s * 2, by + bry)], WHITE, (180, 180, 200))
            for k in range(3):
                p.px(x + s, neck + 6 + k * 6, INK)
        p.ell(bx, neck + 3, 2.5, 2.5, YEL)
        return
    if not name or OUTFIT_LAYER.get(name, "head") != layer:
        return
    top = hy - hry
    sw = (0, 1, 0, -1)[(f // 2) % 4]
    neck = by - bry * 0.8
    if name == "cape":
        for s in (-1, 1):
            p.poly([(bx + s * brx * 0.5, neck), (bx + s * brx * 0.9, neck), (bx + s * (brx * 1.5 + sw), by + bry + 2), (bx + s * brx * 0.6, by + bry)],
                   RED, (130, 20, 40))
    elif name == "champ_robe":
        for s in (-1, 1):
            p.poly([(bx + s * brx * 0.2, neck), (bx + s * brx * 1.0, neck), (bx + s * (brx * 1.35 + sw), by + bry + 2), (bx + s * brx * 0.5, by + bry + 2)],
                   (122, 40, 140), (70, 16, 90))
            p.rect(bx + s * brx * 0.95 - 1, neck, bx + s * brx * 0.95 + 1, by + bry, WHITE)
            for k in range(3):
                p.px(bx + s * brx * 0.95, neck + 3 + k * 5, INK)
    elif name == "scarf":
        p.rect(bx - brx * 0.7, neck - 1, bx + brx * 0.7, neck + 2, RED)
        for x in range(int(bx - brx * 0.7), int(bx + brx * 0.7), 4):
            p.rect(x, neck - 1, x + 1, neck + 2, (255, 226, 230))
        p.rect(bx + brx * 0.3, neck + 2, bx + brx * 0.3 + 3, neck + 10 + sw, RED)
        p.rect(bx + brx * 0.3, neck + 5, bx + brx * 0.3 + 3, neck + 6, (255, 226, 230))
        p.rect(bx - brx * 0.7 - 1, neck - 2, bx + brx * 0.7 + 1, neck - 2, (150, 20, 40))
    elif name == "whistle":
        p.line([(bx - brx * 0.45, neck), (bx, by - bry * 0.2), (bx + brx * 0.45, neck)], YEL)
        p.box(bx - 1, by - bry * 0.25, bx + 4, by - bry * 0.25 + 3, (226, 230, 240), GREY_D)
    elif name == "apron":
        p.poly([(bx - brx * 0.5, neck + 2), (bx + brx * 0.5, neck + 2), (bx + brx * 0.7, by + bry * 0.8), (bx - brx * 0.7, by + bry * 0.8)], WHITE, (210, 180, 200))
        p.ell(bx - 1.5, by, 1.8, 1.8, RED)
        p.ell(bx + 1.5, by, 1.8, 1.8, RED)
        p.poly([(bx - 3.3, by + 0.5), (bx + 3.3, by + 0.5), (bx, by + 4)], RED)
    elif name == "champ_belt":
        y = by + bry * 0.35
        p.rect(bx - brx - 1, y - 2, bx + brx + 1, y + 2, (44, 36, 60))
        p.ell(bx, y, 5, 4, GOLD_D)
        p.ell(bx, y, 4, 3, YEL)
        _star(p, bx, y, 2.5, WHITE, None)
        for s in (-1, 1):
            p.ell(bx + s * brx * 0.65, y, 2, 2, YEL)
    elif name == "champ_medal":
        p.line([(bx - brx * 0.5, neck), (bx, by)], RED)
        p.line([(bx + brx * 0.5, neck), (bx, by)], BLUE)
        p.ell(bx, by + 3, 5, 5, GOLD_D)
        p.ell(bx, by + 3, 4, 4, YEL)
        _star(p, bx, by + 3, 2.5, GOLD_D, None)
    elif name == "tie":
        p.poly([(bx - 2, neck), (bx + 2, neck), (bx + 3, by + 4), (bx, by + 7), (bx - 3, by + 4)], RED, (130, 20, 40))
    elif name == "flower":  # a crown of flowers
        for i in range(6):
            a = math.radians(196 + i * 30)
            x, y = hx + hrx * 0.92 * math.cos(a), hy - 1 + hry * 0.92 * math.sin(a)
            c = (PINK, WHITE, (255, 190, 90))[i % 3]
            p.ell(x + 2, y + 2, 2, 1.2, GREEN)
            for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2)):
                p.ell(x + dx, y + dy, 1.6, 1.6, c)
            p.ell(x, y, 1.2, 1.2, YEL)
    elif name == "nightcap":
        pts = [(hx - hrx, top + 4), (hx - 2, top - 8), (hx + hrx + 6 + sw, top - 3), (hx + hrx, top + 4)]
        p.poly(pts, (110, 120, 230), (50, 50, 130))
        p.rect(hx - hrx - 1, top + 2, hx + hrx + 1, top + 5, (238, 236, 255))
        p.ell(hx + hrx + 7 + sw, top - 2, 2.5, 2.5, (238, 236, 255))
    elif name == "wizard":
        p.poly([(hx - hrx + 1, top + 3), (hx + 2 + sw, top - 20), (hx + hrx - 1, top + 3)], (74, 60, 170), (40, 30, 100))
        p.ell(hx, top + 3, hrx + 2, 2.5, (74, 60, 170))
        p.rect(hx - hrx - 1, top + 3, hx + hrx + 1, top + 3, (40, 30, 100))
        _star(p, hx - 2, top - 5, 2.5, YEL, None)
        p.px(hx + 3, top - 11, YEL)
        p.px(hx + 4, top - 2, YEL)
    elif name == "crown":
        _crown(p, hx, top - 1, f)
    elif name == "party":
        p.poly([(hx - 6, top + 2), (hx + 3, top - 19), (hx + 11, top + 2)], (40, 60, 120))
        for row in range(20):
            y = top - 18 + row
            half = row * 0.4
            for x in range(-9, 10):
                if abs(x) <= half:
                    p.px(hx + 3 + x * 0.95, y, (96, 176, 255) if ((x + row) // 3) % 2 else (255, 214, 84))
        p.ell(hx + 3, top - 20, 2.6, 2.6, PINK)
        p.px(hx + 2, top - 21, WHITE)
        p.rect(hx - 6, top + 1, hx + 12, top + 2, (255, 110, 150))
    elif name == "chefhat":
        for dx in (-5, 0, 5):
            p.ell(hx + dx, top - 6, 4.5, 4.5, (220, 216, 226))
            p.ell(hx + dx, top - 6, 3.8, 3.8, WHITE)
        p.rect(hx - 7, top - 5, hx + 7, top + 2, WHITE)
        p.rect(hx - 7, top + 1, hx + 7, top + 2, (220, 216, 226))
    elif name == "headphones":
        for t in range(190, 351, 8):
            a = math.radians(t)
            p.rect(hx + (hrx + 1) * math.cos(a), hy - 1 + (hry + 2) * math.sin(a), hx + (hrx + 1) * math.cos(a), hy + (hry + 2) * math.sin(a),
                   (48, 44, 66))
        for s in (-1, 1):
            p.box(hx + s * hrx - 3, hy - 4, hx + s * hrx + 2, hy + 3, PURPLE, (48, 44, 66))
        if f % 4 < 2:
            p.rect(hx + hrx + 5, top - 2, hx + hrx + 6, top - 1, (48, 44, 66))
            p.rect(hx + hrx + 6, top - 6, hx + hrx + 6, top - 2, (48, 44, 66))
    elif name == "shades":
        for s in (-1, 1):
            cx = hx + s * round(hrx * 0.46)
            p.rect(cx - 3, hy - 4, cx + 3, hy, (26, 22, 38))
            p.px(cx - 2, hy - 3, (130, 130, 170))
            p.px(cx - 1, hy - 4, (130, 130, 170))
        p.rect(hx - 2, hy - 4, hx + 2, hy - 3, (26, 22, 38))
    elif name == "moustache":
        my = hy + hry * 0.42 + 1
        for s in (-1, 1):
            p.poly([(hx, my), (hx + s * 3, my - 1), (hx + s * 6, my + 1), (hx + s * 7, my - 1), (hx + s * 6, my + 3), (hx + s * 2, my + 2)], (90, 50, 30))
    elif name == "champ_laurel":
        for s in (-1, 1):
            for i in range(5):
                a = math.radians(-90 + s * (30 + i * 26))
                x, y = hx + (hrx + 1) * math.cos(a), hy - 1 + (hry + 1) * math.sin(a)
                p.ell(x, y, 2, 1.2, (246, 196, 60), ang=s * (60 + i * 26))
                p.px(x, y, (190, 136, 20))
        _star(p, hx, top - 3, 2.5, (255, 250, 214), None)
