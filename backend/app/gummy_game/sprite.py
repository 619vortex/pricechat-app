"""GUMMY in pixel art: the same pink gummy bear as pricechat.live/earn/gummy (still in the ward, IV pole beside him), drawn on a
48 x 48 grid from simple shapes, with a face for each condition and an outfit for each evolution stage. Two frames per look
(a little bounce, a blink) make the animated GIF the Telegram game message shows. frames() is also exported to JSON for the
interactive preview, so the preview shows exactly these pixels."""

from __future__ import annotations

import io
from functools import lru_cache

N = 48
SCALE = 7  # 336 px GIF
PALETTE = [
    (233, 251, 255),  # 0 wall
    (205, 228, 236),  # 1 floor
    (40, 30, 40),     # 2 outline / ink
    (255, 79, 126),   # 3 gummy
    (200, 18, 74),    # 4 gummy deep
    (255, 170, 196),  # 5 gummy light
    (255, 255, 255),  # 6 white
    (120, 120, 130),  # 7 metal
    (59, 224, 201),   # 8 iv fluid / teal
    (255, 217, 59),   # 9 yellow
    (155, 107, 255),  # 10 purple
    (60, 200, 90),    # 11 green
    (255, 122, 168),  # 12 blush
    (30, 30, 60),     # 13 night blue
    (170, 170, 180),  # 14 ghost grey
    (255, 79, 58),    # 15 red
    (255, 79, 126),   # 16 GUMMY pink, whoever's picture it is (the visitor)
]
# BAKED: the same bear in green, on his couch instead of beside an IV pole, with half-closed eyes
BAKED_COLORS = {0: (238, 246, 228), 1: (214, 226, 196), 3: (96, 196, 84), 4: (38, 120, 52), 5: (186, 236, 160), 12: (150, 214, 120)}
WALL, FLOOR, INK, BODY, DEEP, LIGHT, WHITE, METAL, TEAL, YELLOW, PURPLE, GREEN, BLUSH, NIGHT, GHOST, RED, PINK = range(17)


def palette(who: str = "gummy") -> list[tuple[int, int, int]]:
    return [BAKED_COLORS.get(i, c) for i, c in enumerate(PALETTE)] if who == "baked" else PALETTE


def _blank(night: bool) -> list[list[int]]:
    g = [[NIGHT if night else WALL] * N for _ in range(N)]
    for y in range(40, N):
        g[y] = [FLOOR] * N
    return g


def _put(g: list[list[int]], x: int, y: int, c: int) -> None:
    if 0 <= x < N and 0 <= y < N:
        g[y][x] = c


def _ellipse(g: list[list[int]], cx: float, cy: float, rx: float, ry: float, c: int, mask: set | None = None) -> None:
    for y in range(int(cy - ry) - 1, int(cy + ry) + 2):
        for x in range(int(cx - rx) - 1, int(cx + rx) + 2):
            if ((x + 0.5 - cx) / rx) ** 2 + ((y + 0.5 - cy) / ry) ** 2 <= 1:
                _put(g, x, y, c)
                if mask is not None:
                    mask.add((x, y))


def _rect(g: list[list[int]], x0: int, y0: int, x1: int, y1: int, c: int) -> None:
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            _put(g, x, y, c)


def _pixels(g: list[list[int]], ox: int, oy: int, rows: list[str], colors: dict[str, int]) -> None:
    for dy, row in enumerate(rows):
        for dx, ch in enumerate(row):
            if ch in colors:
                _put(g, ox + dx, oy + dy, colors[ch])


def frame(stage: int, cond: str, f: int, kiwi: bool = False, outfit: str = "", who: str = "gummy", visitor: bool = False) -> list[list[int]]:
    """One 48 x 48 frame as palette indices. kiwi: a Passport member's kiwi sticker in the corner (a cosmetic, 30 minutes). visitor: the other
    character has come round (a little bear in his colour)."""
    night = cond == "sleeping"
    g = _blank(night)
    if who == "baked":  # the couch he lives on
        _rect(g, 3, 24, 42, 40, PURPLE)
        _rect(g, 1, 29, 5, 43, PURPLE)
        _rect(g, 40, 29, 44, 43, PURPLE)
        for x in (3, 42):
            _rect(g, x, 43, x + 1, 45, INK)
        _rect(g, 22, 25, 22, 39, NIGHT)
    else:  # the IV pole (he's still on life support)
        _rect(g, 41, 8, 41, 39, METAL)
        _rect(g, 38, 39, 44, 39, METAL)
        _rect(g, 38, 8, 44, 8, METAL)
        _rect(g, 39, 10, 43, 15, WHITE)
        _rect(g, 40, 12, 42, 15, TEAL)
        _rect(g, 39, 10, 43, 10, METAL)
    dead = cond == "dead"
    lift = 1 if (f == 1 and cond not in ("dead", "sleeping", "sick")) else 0
    dy = -lift + (4 if dead else 0) + (2 if night else 0)
    body = WHITE if dead else (PURPLE if stage == 4 and who == "gummy" else BODY)
    deep = GHOST if dead else (NIGHT if stage == 4 and who == "gummy" else DEEP)
    light = WHITE if dead else LIGHT
    mask: set = set()
    cx = 22
    # ears, head, body, arms, feet
    for ex in (cx - 9, cx + 9):
        _ellipse(g, ex, 9 + dy, 4, 4, body, mask)
        _ellipse(g, ex, 9 + dy, 2, 2, deep)
    _ellipse(g, cx, 29 + dy, 11, 11, body, mask)
    if not dead:
        arm = -2 if (cond == "boss" and f == 1) else 0
        _ellipse(g, cx - 11, 27 + dy + arm, 3, 6, body, mask)
        _ellipse(g, cx + 11, 27 + dy - arm, 3, 6, body, mask)
    _ellipse(g, cx - 6, 39 + min(dy, 1), 5, 3, body, mask)
    _ellipse(g, cx + 6, 39 + min(dy, 1), 5, 3, body, mask)
    _ellipse(g, cx, 16 + dy, 11, 9, body, mask)
    # gummy shine and shade
    for (x, y) in mask:
        if (x, y + 1) not in mask or (x + 1, y) not in mask:
            g[y][x] = deep
    _ellipse(g, cx - 5, 12 + dy, 2, 1.5, light)
    _ellipse(g, cx - 6, 25 + dy, 2, 3, light)
    if stage == 4 and not dead:  # Galaxy GUMMY: stars in the gummy
        for (x, y) in ((cx - 3, 30 + dy), (cx + 5, 27 + dy), (cx + 2, 34 + dy), (cx - 7, 32 + dy), (cx + 6, 14 + dy)):
            _put(g, x, y, YELLOW if f == 0 else WHITE)
    # outline
    for (x, y) in list(mask):
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if (nx, ny) not in mask and 0 <= nx < N and 0 <= ny < N and g[ny][nx] in (WALL, FLOOR, NIGHT, PURPLE) and (who == "baked" or g[ny][nx] != PURPLE):
                g[ny][nx] = INK
    _face(g, cx, 16 + dy, cond, f, stage)
    if who == "baked" and cond in ("ok", "happy", "hungry", "sad") and stage != 3:  # permanently half asleep: heavy eyelids
        for ox in (cx - 5, cx + 2):
            _rect(g, ox, 13 + dy, ox + 2, 14 + dy, deep)
            _rect(g, ox, 15 + dy, ox + 2, 15 + dy, INK)
    _outfit(g, cx, dy, stage, cond, f)
    _overlay(g, cx, dy, cond, f)
    if outfit and cond != "dead":
        _job_outfit(g, cx, dy, outfit, f)
    if kiwi:  # a little kiwi bird (Kiwi Passport) on the floor, bottom left
        _pixels(g, 1, 38 - f, ["...xx.....", "..xxxx....", ".xxxxxxx..", "xxxxwxxxxx", ".xxxxxxx.x", "..x..x....", "..x..x...."],
                {"x": INK, "w": GREEN})
    if visitor and cond != "dead":
        _visitor(g, GREEN if who == "gummy" else PINK, f)
    return g


def _visitor(g: list[list[int]], color: int, f: int) -> None:
    """The other bear, standing at the right, waving."""
    y = 33 - f
    rows = [".ii....ii..", "icci..icci.", "iccciiccci.", ".icccccci..", ".icoccoci.i", ".icccccciic" if f else ".icccccci..",
            ".iccooccicc" if f else ".iccoocci..", "iccccccccci" if f else "icccccccci.", "icccccccci.", ".icccccci..", ".icci.icci.", "..ii...ii.."]
    _pixels(g, 36, y, rows, {"i": INK, "c": color, "o": INK})


def _face(g: list[list[int]], cx: int, cy: int, cond: str, f: int, stage: int) -> None:
    ink = {"x": INK, "w": WHITE, "b": BLUSH, "r": RED, "t": TEAL, "g": GREEN}
    lx, rx, ey = cx - 4, cx + 3, cy - 1
    blink = f == 1 and cond in ("ok", "happy", "hungry")
    if cond == "dead":
        for ox in (lx, rx):
            _pixels(g, ox - 1, ey - 1, ["x.x", ".x.", "x.x"], ink)
        _pixels(g, cx - 2, cy + 4, ["xxxx"], ink)
        _pixels(g, cx + 1, cy + 5, ["rr"], ink)  # tongue out
        return
    if cond == "sleeping" or blink:
        for ox in (lx, rx):
            _pixels(g, ox - 1, ey, ["xxx"], ink)
    elif cond == "happy":
        for ox in (lx, rx):
            _pixels(g, ox - 1, ey - 1, [".x.", "x.x"], ink)
    elif cond == "boss":
        _pixels(g, lx - 2, ey - 2, ["xx..", "..x."], ink)
        _pixels(g, rx - 1, ey - 2, ["..xx", ".x.."], ink)
        for ox in (lx, rx):
            _pixels(g, ox, ey, ["xx"], ink)
    elif cond == "sick":
        for ox in (lx, rx):
            _pixels(g, ox - 1, ey - 1, ["xxx", "x.x", "xx."] if f == 0 else ["xxx", "x.x", ".xx"], ink)  # dizzy spirals
    else:
        for ox in (lx, rx):
            _pixels(g, ox - 1, ey - 1, ["xx.", "xw.", "..."] if stage != 3 else ["xx", "xw"], ink)
            _put(g, ox, ey, INK)
        if cond == "sad":
            _pixels(g, lx - 1, ey + 2, ["t", "t"], ink)  # a tear
    # mouth
    if cond == "happy":
        _pixels(g, cx - 3, cy + 3, ["x....x", ".xxxx."], ink)
        _pixels(g, cx - 8, cy + 2, ["bb"], ink)
        _pixels(g, cx + 6, cy + 2, ["bb"], ink)
    elif cond in ("sad", "sick"):
        _pixels(g, cx - 2, cy + 4, [".xx.", "x..x"], ink)
    elif cond == "hungry":
        _pixels(g, cx - 2, cy + 3, ["xxxx", "x..x", "xxxx"], ink)
        if f == 0:
            _pixels(g, cx + 1, cy + 6, ["t"], ink)  # drool
    elif cond == "boss":
        _pixels(g, cx - 2, cy + 4, ["xxxx"], ink)
    elif cond == "sleeping":
        _pixels(g, cx - 1, cy + 4, ["xx"], ink)
    else:
        _pixels(g, cx - 2, cy + 3, ["x..x", ".xx."], ink)


def _outfit(g: list[list[int]], cx: int, dy: int, stage: int, cond: str, f: int) -> None:
    top = 7 + dy
    c = {"y": YELLOW, "x": INK, "p": PURPLE, "r": RED, "t": TEAL, "w": WHITE, "m": METAL, "g": GREEN}
    if stage == 0:  # Baby: a pacifier
        _pixels(g, cx - 2, 20 + dy, [".tt.", "tttt", ".tt."], c)
    elif stage == 1:  # Toddler: propeller cap
        _pixels(g, cx - 5, top - 1, ["...yy...", ".rrrrrr.", "rrrrrrrr"], c)
        _pixels(g, cx - 3 if f == 0 else cx - 1, top - 3, ["tttt" if f == 0 else "tt"], c)
    elif stage == 2:  # Degen: backwards cap and a gold chain
        _pixels(g, cx - 6, top, [".gggggg..", "ggggggggg", "......ggg"], c)
        _pixels(g, cx - 5, 21 + dy, ["y.y.y.y.y.y"], c)
    elif stage == 3:  # Gigabrain: glasses and an extra brain
        _pixels(g, cx - 7, 14 + dy, ["xxxxx.xxxxx", "x...xxx...x", "xxxxx.xxxxx"], c)
        _pixels(g, cx - 4, top - 3, [".pppppp.", "pppppppp", "pp.pp.pp"], c)
    elif stage == 4:  # Galaxy: a crown
        _pixels(g, cx - 5, top - 3, ["y..y..y..y", "yyyyyyyyyy", "yrryyyyrry"], c)


def _overlay(g: list[list[int]], cx: int, dy: int, cond: str, f: int) -> None:
    c = {"y": YELLOW, "x": INK, "w": WHITE, "r": RED, "g": GREEN, "t": TEAL, "m": METAL, "h": GHOST}
    if cond == "dead":
        _pixels(g, cx - 5, 1 + (f if f else 0), [".yyyyyyyy.", "y........y", ".yyyyyyyy."], c)  # halo
    elif cond == "sleeping":
        for i, (x, y) in enumerate(((cx + 9, 6), (cx + 12, 3), (cx + 15, 0))):
            if (i + f) % 2 == 0 or i == 0:
                _pixels(g, x, y + dy, ["www", "..w", ".w.", "www"], c)
    elif cond == "sick":
        _pixels(g, cx + 4, 19 + dy, ["rrrrw"], c)  # thermometer
        _pixels(g, cx - 10, 10 + dy, ["wwwww", "wrwrw", "wwwww"], c)  # band-aid
    elif cond == "hungry":
        _pixels(g, cx + 13, 29 + dy, ["x.x", ".x.", "x.x"] if f == 0 else [".x.", "x.x", ".x."], c)  # growl
    elif cond == "boss":
        _pixels(g, cx - 10, 11 + dy, ["rrrrrrrrrrrrrrrrrrrr"], c)  # headband
        _pixels(g, cx + 14, 20 + dy - f, ["..m", ".m.", "y..", "x.."], c)  # tiny sword
    elif cond == "happy" and f == 1:
        for x, y in ((3, 6), (8, 2), (35, 4), (30, 1)):
            _put(g, x, y, YELLOW)


def _job_outfit(g: list[list[int]], cx: int, dy: int, outfit: str, f: int) -> None:
    """GUMMY's work clothes for the day's job (app/gummy_game/story.py JOBS)."""
    c = {"w": WHITE, "x": INK, "y": YELLOW, "r": RED, "t": TEAL, "m": METAL, "p": PURPLE, "g": GREEN}
    if outfit == "apron":
        _pixels(g, cx - 6, 25 + dy, ["w..........w", ".w........w.", "..wwwwwwww..", "..wwwwwwww..", "..wwwttwww..", "..wwwwwwww.."], c)
    elif outfit == "headphones":
        _pixels(g, cx - 11, 8 + dy, [".xxxxxxxxxxxxxxxxxxxx.", "x....................x"], c)
        for ox in (cx - 12, cx + 10):
            _pixels(g, ox, 13 + dy, ["pp", "pp", "pp"], c)
    elif outfit == "tie":
        _pixels(g, cx - 1, 22 + dy, ["rr", "rr", ".r", "rr", "rr"], c)
    elif outfit == "whistle":
        _pixels(g, cx - 4, 21 + dy, ["y.......", ".y......", "..mmm...", "..mmm..."], c)
    elif outfit == "shades":
        _pixels(g, cx - 7, 14 + dy, ["xxxxxx..xxxxxx", "xwxxxxxxxxwxxx", ".xxxx....xxxx."], c)
    elif outfit == "cape":
        _pixels(g, cx - 15, 22 + dy, ["..rr......................rr..", ".rrr......................rrr.", ".rrr......................rrr.", "rrr........................rrr",
                                      "rrr........................rrr", "rr..........................rr"] if f == 0 else
                ["..rr......................rr..", "..rr......................rr..", ".rrr......................rrr.", ".rrr......................rrr.",
                 "rrr........................rrr", "rrr........................rrr"], c)
    elif outfit == "party":
        _pixels(g, cx - 4, 1 + dy, ["...yy...", "...pp...", "..pttp..", "..pppp..", ".pprrpp.", ".pppppp."], c)
    elif outfit == "moustache":
        _pixels(g, cx - 5, 19 + dy, [".xxx..xxx.", "xxxxxxxxxx", "xx......xx"], c)
    elif outfit == "chefhat":
        _pixels(g, cx - 5, 1 + dy - f, [".wwwwwwww.", "wwwwwwwwww", "wwwwwwwwww", ".wwwwwwww.", ".xxxxxxxx."], c)


STAGES = range(5)
CONDITIONS = ("dead", "sleeping", "boss", "sick", "hungry", "sad", "happy", "ok")


def frames(stage: int, cond: str, kiwi: bool = False, outfit: str = "", who: str = "gummy", visitor: bool = False) -> list[list[list[int]]]:
    return [frame(stage, cond, 0, kiwi, outfit, who, visitor), frame(stage, cond, 1, kiwi, outfit, who, visitor)]


@lru_cache(maxsize=256)
def gif(stage: int, cond: str, kiwi: bool = False, outfit: str = "", who: str = "gummy", visitor: bool = False) -> bytes:
    """The animated GIF for one look: two frames, 600 ms each, looping."""
    from PIL import Image

    flat = [v for rgb in palette(who) for v in rgb] + [0] * (768 - 3 * len(PALETTE))
    imgs = []
    for fr in frames(stage, cond, kiwi, outfit, who, visitor):
        im = Image.new("P", (N, N))
        im.putpalette(flat)
        im.putdata([v for row in fr for v in row])
        imgs.append(im.resize((N * SCALE, N * SCALE), Image.NEAREST))
    buf = io.BytesIO()
    imgs[0].save(buf, "GIF", save_all=True, append_images=imgs[1:], duration=600, loop=0, disposal=1)
    return buf.getvalue()


def png(stage: int, cond: str) -> bytes:
    from PIL import Image

    flat = [v for rgb in PALETTE for v in rgb] + [0] * (768 - 3 * len(PALETTE))
    im = Image.new("P", (N, N))
    im.putpalette(flat)
    im.putdata([v for row in frame(stage, cond, 0) for v in row])
    buf = io.BytesIO()
    im.resize((N * SCALE, N * SCALE), Image.NEAREST).save(buf, "PNG")
    return buf.getvalue()


def export() -> dict:
    """Everything the preview needs to draw GUMMY: the palette and every frame of every look."""
    return {"n": N, "palette": ["#%02x%02x%02x" % c for c in PALETTE],
            "looks": {f"{s}:{c}": frames(s, c) for s in STAGES for c in CONDITIONS}}
