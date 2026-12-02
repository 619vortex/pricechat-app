"""The Telegram Ads onboarding's pictures in retro pixel art (owner, 2026-12-02: "simple retro pixel-art game visuals"): the bears of sprite.py on a
96 x 48 screen. One first screen per advertisement, then the chosen bear with his real hearts, before and after the first care."""

from __future__ import annotations

import io
from functools import lru_cache

from app.gummy_game import sprite

W, H, SCALE = 96, 48, 7
P = [*sprite.PALETTE, (24, 20, 37), (44, 39, 66), (155, 188, 15), (139, 172, 15), (48, 98, 48), (15, 56, 15), (255, 236, 214), (90, 66, 120)]
BLACK, DUSK, LCD, LCD2, LCD3, LCD4, CREAM, PLUM = range(len(sprite.PALETTE), len(sprite.PALETTE) + 8)
GREEN_AT = len(P)  # BAKED's colours sit after the shared ones
P += [sprite.BAKED_COLORS.get(i, c) for i, c in enumerate(sprite.PALETTE)]
Grid = list[list[int]]

FONT = {"F": "111100110100100", "A": "010101111101101", "B": "110101110101110", "C": "011100100100011", "D": "110101101101110", "E": "111100110100111", "G": "011100101101011",
        "H": "101101111101101", "I": "111010010010111", "K": "101101110101101", "L": "100100100100111", "M": "101111111101101", "N": "110101101101101",
        "O": "010101101101010", "P": "110101110100100", "R": "110101110101101", "S": "011100010001110", "T": "111010010010010", "U": "101101101101111",
        "V": "101101101101010", "W": "101101111111101", "Y": "101101010010010", "!": "010010010000010", " ": "000000000000000"}
HEART = [".xx.xx.", "xxxxxxx", "xxxxxxx", ".xxxxx.", "..xxx..", "...x..."]


def _grid(c: int) -> Grid:
    return [[c] * W for _ in range(H)]


def _rect(g: Grid, x0: int, y0: int, x1: int, y1: int, c: int) -> None:
    for y in range(max(0, y0), min(H, y1 + 1)):
        for x in range(max(0, x0), min(W, x1 + 1)):
            g[y][x] = c


def _dots(g: Grid, ox: int, oy: int, rows: list[str], c: int) -> None:
    for dy, row in enumerate(rows):
        for dx, ch in enumerate(row):
            if ch != "." and 0 <= oy + dy < H and 0 <= ox + dx < W:
                g[oy + dy][ox + dx] = c


def _text(g: Grid, x: int, y: int, s: str, c: int, k: int = 1) -> None:
    for i, ch in enumerate(s):
        for n, b in enumerate(FONT[ch]):
            if b == "1":
                _rect(g, x + (i * 4 + n % 3) * k, y + n // 3 * k, x + (i * 4 + n % 3) * k + k - 1, y + n // 3 * k + k - 1, c)


def _width(s: str, k: int = 1) -> int:
    return (len(s) * 4 - 1) * k


def _bear(g: Grid, ox: int, who: str, stage: int, cond: str, f: int) -> None:
    off = GREEN_AT if who == "baked" else 0
    for y, row in enumerate(sprite.frame(stage, cond, f, who=who)):
        for x, c in enumerate(row):
            if 0 <= ox + x < W:
                g[y][ox + x] = c + off


def _encode(grids: list[Grid], ms: int) -> bytes:
    from PIL import Image

    flat = [v for rgb in P for v in rgb] + [0] * (768 - 3 * len(P))
    ims = []
    for g in grids:
        im = Image.new("P", (W, H))
        im.putpalette(flat)
        im.putdata([v for row in g for v in row])
        ims.append(im.resize((W * SCALE, H * SCALE), Image.Resampling.NEAREST))
    out = io.BytesIO()
    ims[0].save(out, "GIF", save_all=True, append_images=ims[1:], duration=ms, loop=0, disposal=1)
    return out.getvalue()


def _vs(f: int) -> Grid:
    g = _grid(BLACK)
    _bear(g, 0, "gummy", 1, "happy", f)
    _bear(g, 48, "baked", 1, "happy", 1 - f)
    _rect(g, 47, 0, 48, H - 1, BLACK)
    _rect(g, 38, 17, 57, 30, BLACK)
    _rect(g, 39, 18, 56, 29, sprite.YELLOW if f else sprite.WHITE)
    _text(g, 41, 19, "VS", sprite.RED, 2)
    return g


def _save(f: int) -> Grid:
    g = _grid(BLACK)
    _bear(g, 0, "gummy", 0, "sick", f)
    _rect(g, 48, 0, W - 1, H - 1, DUSK)
    _text(g, 54, 8, "GUMMY", sprite.PINK, 2)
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
    _bear(g, 0, who, stage, "happy" if cared and cond not in ("dead", "sleeping", "boss") else cond, f)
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
    return _encode([draw(0), draw(1)], 500)


@lru_cache(maxsize=256)
def _bear_gif(who: str, stage: int, cond: str, hearts: tuple[int, int, int], cared: bool) -> bytes:
    return _encode([_scene(who, stage, cond, hearts, cared, f) for f in (0, 1)], 450)


def bear(who: str, g: dict, now: float, cared: bool = False) -> bytes:  # type: ignore[type-arg]
    """The chosen bear as he really is: his condition and three of his bars."""
    from app.gummy_game import engine

    st = g["stats"]
    h = tuple(max(0, min(5, engine.r0(float(st[k]) / 20))) for k in ("health", "food", "happy"))
    return _bear_gif(who, int(g["stage"]), engine.condition(g, now), h, cared)  # type: ignore[arg-type]
