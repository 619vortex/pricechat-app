"""The Telegram Ads onboarding's pictures in retro pixel art (owner, 2026-12-02: "simple retro pixel-art game visuals"): the bears of sprite.py on a
96 x 48 screen. One first screen per advertisement, then the chosen bear with his real hearts, before and after the first care."""

from __future__ import annotations

import io
import math
from functools import lru_cache

from app.gummy_game import sprite

W, H, SCALE = 96, 48, 7
P = [*sprite.PALETTE, (24, 20, 37), (44, 39, 66), (155, 188, 15), (139, 172, 15), (48, 98, 48), (15, 56, 15), (255, 236, 214), (90, 66, 120)]
BLACK, DUSK, LCD, LCD2, LCD3, LCD4, CREAM, PLUM = range(len(sprite.PALETTE), len(sprite.PALETTE) + 8)
GREEN_AT = len(P)  # BAKED's colours sit after the shared ones
P += [sprite.BAKED_COLORS.get(i, c) for i, c in enumerate(sprite.PALETTE)]
PINK_A, PINK_B, PINK_C, GRN_A, GRN_B, GRN_C = range(len(P), len(P) + 6)  # the two corners of the choose screen: ray, ray, floor
P += [(255, 178, 200), (255, 154, 184), (214, 74, 120), (196, 232, 168), (172, 216, 144), (84, 146, 74)]
Grid = list[list[int]]
SELECT_H = 72  # the choose screen is taller: a banner above the bears, their names below

FONT = {"F": "111100110100100", "A": "010101111101101", "B": "110101110101110", "C": "011100100100011", "D": "110101101101110", "E": "111100110100111", "G": "011100101101011",
        "H": "101101111101101", "I": "111010010010111", "K": "101101110101101", "L": "100100100100111", "M": "101111111101101", "N": "110101101101101",
        "O": "010101101101010", "P": "110101110100100", "R": "110101110101101", "S": "011100010001110", "T": "111010010010010", "U": "101101101101111",
        "V": "101101101101010", "W": "101101111111101", "Y": "101101010010010", "!": "010010010000010", " ": "000000000000000"}
# letters that need more than three columns
WIDE = {"M": ["10001", "11011", "10101", "10001", "10001"], "W": ["10001", "10001", "10101", "11011", "10001"], "V": ["10001", "10001", "10001", "01010", "00100"],
        "N": ["1001", "1101", "1011", "1001", "1001"]}
HEART = [".xx.xx.", "xxxxxxx", "xxxxxxx", ".xxxxx.", "..xxx..", "...x..."]


def _grid(c: int, h: int = H) -> Grid:
    return [[c] * W for _ in range(h)]


def _rect(g: Grid, x0: int, y0: int, x1: int, y1: int, c: int) -> None:
    for y in range(max(0, y0), min(len(g), y1 + 1)):
        for x in range(max(0, x0), min(W, x1 + 1)):
            g[y][x] = c


def _dots(g: Grid, ox: int, oy: int, rows: list[str], c: int) -> None:
    for dy, row in enumerate(rows):
        for dx, ch in enumerate(row):
            if ch != "." and 0 <= oy + dy < len(g) and 0 <= ox + dx < W:
                g[oy + dy][ox + dx] = c


def _text(g: Grid, x: int, y: int, s: str, c: int, k: int = 1) -> None:
    for ch in s:
        rows = _glyph(ch)
        for dy, row in enumerate(rows):
            for dx, b in enumerate(row):
                if b == "1":
                    _rect(g, x + dx * k, y + dy * k, x + dx * k + k - 1, y + dy * k + k - 1, c)
        x += (len(rows[0]) + 1) * k


def _glyph(ch: str) -> list[str]:
    return WIDE.get(ch) or [FONT[ch][i:i + 3] for i in range(0, 15, 3)]


def _width(s: str, k: int = 1) -> int:
    return (sum(len(_glyph(ch)[0]) + 1 for ch in s) - 1) * k


def _bear(g: Grid, ox: int, who: str, stage: int, cond: str, f: int, oy: int = 0, field: tuple[int, int, int] | None = None) -> None:
    """field: (ray, ray, floor) instead of his room's wall and floor."""
    off = GREEN_AT if who == "baked" else 0
    for y, row in enumerate(sprite.frame(stage, cond, f, who=who)):
        for x, c in enumerate(row):
            if 0 <= ox + x < W:
                if field and c in (sprite.WALL, sprite.FLOOR):
                    ray = int((math.atan2(y - 24, x - 22) + math.pi) / (math.pi / 8) + f * 0.5) % 2
                    g[oy + y][ox + x] = field[2] if c == sprite.FLOOR else field[ray]
                else:
                    g[oy + y][ox + x] = c + off


def _encode(grids: list[Grid], ms: int) -> bytes:
    from PIL import Image

    flat = [v for rgb in P for v in rgb] + [0] * (768 - 3 * len(P))
    ims = []
    h = len(grids[0])
    for g in grids:
        im = Image.new("P", (W, h))
        im.putpalette(flat)
        im.putdata([v for row in g for v in row])
        ims.append(im.resize((W * SCALE, h * SCALE), Image.Resampling.NEAREST))
    out = io.BytesIO()
    ims[0].save(out, "GIF", save_all=True, append_images=ims[1:], duration=ms, loop=0, disposal=1)
    return out.getvalue()


def _vs(f: int) -> Grid:
    """The choose screen of an arcade game: two corners, VS between them, the light goes from one name to the other."""
    g = _grid(BLACK, SELECT_H)
    b = f % 2
    _bear(g, 0, "gummy", 0, "happy" if f < 2 else "ok", b, 11, (PINK_A, PINK_B, PINK_C))
    _bear(g, 48, "baked", 0, "happy" if f >= 2 else "ok", 1 - b, 11, (GRN_A, GRN_B, GRN_C))
    _text(g, (W - _width("CHOOSE YOUR BEAR")) // 2, 3, "CHOOSE YOUR BEAR", sprite.YELLOW if b else sprite.WHITE)
    _rect(g, 0, 10, W - 1, 10, sprite.YELLOW)
    for y in range(11, 59):  # a jagged line between the corners
        x = 47 + ((y // 4) % 2) * 2 - 1
        _rect(g, x, y, x + 1, y, BLACK)
    _rect(g, 37, 25, 59, 42, BLACK)  # VS
    _rect(g, 35, 28, 61, 39, BLACK)
    _rect(g, 38, 26, 58, 41, sprite.YELLOW if b else sprite.WHITE)
    _rect(g, 36, 29, 60, 38, sprite.YELLOW if b else sprite.WHITE)
    _text(g, 40, 29, "V", sprite.RED, 2)
    _text(g, 51, 29, "S", sprite.RED, 2)
    for who, x0, lit, c in (("GUMMY", 1, f < 2, sprite.PINK), ("BAKED", 49, f >= 2, sprite.GREEN)):
        _rect(g, x0, 60, x0 + 45, 70, c if lit else PLUM)
        if lit:
            _rect(g, x0 + 1, 61, x0 + 44, 69, BLACK)
            _rect(g, x0 + 2, 62, x0 + 43, 68, c)
            for i in range(3):  # the arrow
                _rect(g, x0 + 4 + i + b, 63 + i, x0 + 4 + i + b, 67 - i, sprite.WHITE)
        _text(g, x0 + 23 - _width(who) // 2 + 1, 63, who, sprite.WHITE)
    return g


def _save(f: int) -> Grid:
    g = _grid(BLACK)
    _bear(g, 0, "gummy", 0, "sick", f)
    _rect(g, 48, 0, W - 1, H - 1, DUSK)
    _text(g, 72 - _width("GUMMY", 2) // 2, 8, "GUMMY", sprite.PINK, 2)
    for i in range(4):  # hearts left: one, and it blinks
        _dots(g, 53 + i * 10, 22, HEART, sprite.RED if i == 0 and f == 0 else PLUM)
    _rect(g, 53, 34, 91, 43, sprite.GREEN if f else sprite.YELLOW)
    _text(g, 72 - _width("HELP HIM") // 2, 37, "HELP HIM", BLACK)
    return g


def _retro(f: int) -> Grid:
    """A pocket toy shaped like a gummy bear's head; the two bears take turns on its screen."""
    g = _grid(CREAM)
    for y in range(0, H, 6):
        _rect(g, 0, y, W - 1, y, sprite.LIGHT if (y // 6) % 2 else CREAM)
    for ex in (27, 68):
        sprite_ellipse(g, ex, 9, 9, 9, BLACK)
        sprite_ellipse(g, ex, 9, 8, 8, sprite.PINK)
        sprite_ellipse(g, ex, 8, 4, 4, sprite.DEEP)
    for d, c in ((0, BLACK), (1, sprite.PINK)):  # a bear's head with a screen: our own toy
        _rect(g, 23 + d, 7 + d, 72 - d, 47 - d, c)
        _rect(g, 21 + d, 9 + d, 74 - d, 45 - d, c)
    _rect(g, 31, 8, 64, 36, BLACK)
    _rect(g, 32, 9, 63, 35, LCD)
    who, beat = ("gummy", "baked")[f // 2], f % 2
    _little(g, 48, 12 - beat, who)
    _rect(g, 35, 33, 60, 33, LCD3)
    _rect(g, 30, 39, 43, 43, BLACK)  # two wide keys
    _rect(g, 31, 40, 42, 42, sprite.YELLOW if f % 2 else sprite.WHITE)
    _rect(g, 52, 39, 65, 43, BLACK)
    _rect(g, 53, 40, 64, 42, sprite.WHITE if f % 2 else sprite.YELLOW)
    _text(g, 3, 24, "FEED", sprite.DEEP)
    _text(g, W - 3 - _width("PLAY"), 24, "PLAY", sprite.DEEP)
    return g


def sprite_ellipse(g: Grid, cx: float, cy: float, rx: float, ry: float, c: int) -> None:
    for y in range(H):
        for x in range(W):
            if ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1:
                g[y][x] = c


def _little(g: Grid, cx: int, y: int, who: str) -> None:
    """The bear in four shades of green, half size."""
    rows = ["..xx......xx..", ".xxxx....xxxx.", ".xxxxxxxxxxxx.", "..xxxxxxxxxx..", ".xxxxxxxxxxxx.", ".xxooxxxxooxx.", ".xxooxxxxooxx.", ".xxxxxooxxxxx.", "..xxxxxxxxxx..",
            "...xxxxxxxx...", ".xxxxxxxxxxxx.", "xxxxxxxxxxxxxx", "xx.xxxxxxxx.xx", "xx.xxxxxxxx.xx", "...xxxxxxxx...", "..xxxx..xxxx..", "..xxxx..xxxx.."]
    if who == "baked":
        rows[5] = ".xxxxxxxxxxxx."
    _dots(g, cx - 7, y, [r.replace("o", ".") for r in rows], LCD4)
    for dy, r in enumerate(rows):
        for dx, ch in enumerate(r):
            if ch == "o":
                g[y + dy][cx - 7 + dx] = LCD


def _scene(who: str, stage: int, cond: str, hearts: tuple[int, int, int], cared: bool, f: int) -> Grid:
    g = _grid(BLACK)
    _bear(g, 0, who, stage, "happy" if cared and cond not in ("dead", "sleeping") else cond, f)
    _rect(g, 48, 0, W - 1, H - 1, DUSK)
    c = sprite.PINK if who == "gummy" else GREEN_AT + sprite.BODY
    name = who.upper()
    _text(g, 72 - _width(name, 2) // 2, 4, name, c, 2)
    for i, (n, col) in enumerate(zip(hearts, (sprite.RED, sprite.YELLOW, sprite.TEAL), strict=True)):  # health, food, happiness
        y = 18 + i * 7
        _dots(g, 51, y, [HEART, [".yyy.", "yyyyy", "yyyyy", ".yyy.", "..y.."], [".yyy.", "y.y.y", "yyyyy", "y...y", ".yyy."]][i], col)
        for k in range(5):
            _rect(g, 61 + k * 6, y + 1, 65 + k * 6, y + 4, col if k < n else PLUM)
    if cared:
        _rect(g, 53, 40, 91, 47, sprite.GREEN)
        _text(g, 72 - _width("GOOD!") // 2, 41, "GOOD!", BLACK)
        for i, (x, y) in enumerate(((4, 8), (39, 4), (2, 26))):
            _dots(g, x, y - (2 if (f + i) % 2 else 0), HEART, sprite.RED)
    return g


@lru_cache(maxsize=8)
def first(concept: str) -> bytes:
    if concept == "retro":
        return _encode([_retro(f) for f in range(4)], 550)
    draw = _save if concept == "save" else _vs
    return _encode([draw(f) for f in range(4 if concept == "vs" or draw is _vs else 2)], 450)


@lru_cache(maxsize=256)
def _bear_gif(who: str, stage: int, cond: str, hearts: tuple[int, int, int], cared: bool) -> bytes:
    return _encode([_scene(who, stage, cond, hearts, cared, f) for f in (0, 1)], 450)


def bear(who: str, g: dict, now: float, cared: bool = False) -> bytes:  # type: ignore[type-arg]
    """The chosen bear as he really is: his condition and three of his bars."""
    from app.gummy_game import engine

    st = g["stats"]
    h = tuple(max(0, min(5, engine.r0(float(st[k]) / 20))) for k in ("health", "food", "happy"))
    return _bear_gif(who, int(g["stage"]), engine.condition(g, now), h, cared)  # type: ignore[arg-type]
