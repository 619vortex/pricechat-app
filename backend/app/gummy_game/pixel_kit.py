"""Small drawing kit for the pixel-art preview (pixel_art.py): everything is drawn on a tiny true-pixel canvas with Pillow, no
anti-aliasing, and only ever scaled up with nearest neighbour. Colours, text sprites and a 1 px outline."""

from __future__ import annotations

import math
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw

Col = tuple[int, int, int]

INK: Col = (58, 30, 52)
WHITE: Col = (255, 255, 255)
BLACK: Col = (30, 20, 34)
RED: Col = (236, 64, 82)
PINK: Col = (255, 140, 190)
YEL: Col = (255, 210, 72)
GOLD: Col = (236, 170, 40)
GOLD_D: Col = (170, 104, 22)
ORANGE: Col = (255, 150, 60)
GREEN: Col = (86, 186, 96)
GREEN_D: Col = (44, 116, 64)
TEAL: Col = (72, 196, 206)
BLUE: Col = (90, 160, 250)
BLUE_D: Col = (40, 84, 170)
PURPLE: Col = (124, 88, 206)
PURPLE_D: Col = (74, 50, 140)
GREY: Col = (150, 156, 176)
GREY_D: Col = (92, 96, 120)
BROWN: Col = (140, 84, 40)
BROWN_D: Col = (86, 48, 26)
CREAM: Col = (255, 244, 220)
WATER: Col = (120, 196, 255)
WATER_D: Col = (54, 120, 210)


def mix(c: Col, d: Col, t: float) -> Col:
    return (round(c[0] + (d[0] - c[0]) * t), round(c[1] + (d[1] - c[1]) * t), round(c[2] + (d[2] - c[2]) * t))


def dark(c: Col, k: float = 0.7) -> Col:
    return (round(c[0] * k), round(c[1] * k * 0.96), round(c[2] * k * 1.02 if c[2] * k * 1.02 < 255 else 255))


def new(w: int, h: int) -> Image.Image:
    return Image.new("RGBA", (w, h), (0, 0, 0, 0))


class Pen:
    """ImageDraw with pixel-art helpers. Coordinates are pixel centres; every shape is hard-edged."""

    def __init__(self, im: Image.Image) -> None:
        self.im = im
        self.d = ImageDraw.Draw(im)

    def px(self, x: float, y: float, c: Col) -> None:
        x, y = int(round(x)), int(round(y))
        if 0 <= x < self.im.width and 0 <= y < self.im.height:
            self.im.putpixel((x, y), (*c, 255))

    def rect(self, x0: float, y0: float, x1: float, y1: float, c: Col) -> None:
        """Inclusive corners."""
        x0, y0, x1, y1 = int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))
        if x1 >= x0 and y1 >= y0:
            self.d.rectangle([x0, y0, x1, y1], fill=(*c, 255))

    def box(self, x0: float, y0: float, x1: float, y1: float, base: Col, line: Col, light: Col | None = None, shade: Col | None = None,
            round_: bool = True) -> None:
        """A filled box with an outline, a light top edge and a shaded bottom edge."""
        c = 1 if round_ else 0  # rounded: the corner pixel is left as it was
        self.rect(x0 + c, y0, x1 - c, y0, line)
        self.rect(x0 + c, y1, x1 - c, y1, line)
        self.rect(x0, y0 + c, x0, y1 - c, line)
        self.rect(x1, y0 + c, x1, y1 - c, line)
        self.rect(x0 + 1, y0 + 1, x1 - 1, y1 - 1, base)
        if light:
            self.rect(x0 + 1, y0 + 1, x1 - 1, y0 + 1, light)
        if shade:
            self.rect(x0 + 1, y1 - 1, x1 - 1, y1 - 1, shade)

    def clear(self, x: float, y: float) -> None:
        x, y = int(round(x)), int(round(y))
        if 0 <= x < self.im.width and 0 <= y < self.im.height:
            self.im.putpixel((x, y), (0, 0, 0, 0))

    def ell(self, cx: float, cy: float, rx: float, ry: float, c: Col | None, ang: float = 0.0) -> None:
        if c is None or rx <= 0 or ry <= 0:
            return
        if ang:
            self.d.polygon(ell_pts(cx, cy, rx, ry, ang), fill=(*c, 255))
        else:
            self.d.ellipse([cx - rx, cy - ry, cx + rx - 1, cy + ry - 1], fill=(*c, 255))

    def poly(self, pts: list[tuple[float, float]], c: Col, line: Col | None = None) -> None:
        self.d.polygon([(round(x), round(y)) for x, y in pts], fill=(*c, 255), outline=(*line, 255) if line else None)

    def line(self, pts: list[tuple[float, float]], c: Col, w: int = 1) -> None:
        if w == 1:
            for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                n = int(max(abs(x1 - x0), abs(y1 - y0), 1))
                for i in range(n + 1):
                    self.px(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n, c)
        else:
            self.d.line([(round(x), round(y)) for x, y in pts], fill=(*c, 255), width=w)

    def blob(self, cx: float, cy: float, rx: float, ry: float, base: Col, shade: Col, light: Col, line: Col, ang: float = 0.0,
             shine: Col | None = WHITE, lit: float = 1.0) -> None:
        """A shaded jelly ellipse: outline, shadow tone, base offset up-left, a highlight and a shine pixel."""
        self.ell(cx, cy, rx + 1, ry + 1, line, ang)
        self.ell(cx, cy, rx, ry, shade, ang)
        k = max(0.6, min(1.6, min(rx, ry) / 6))
        self.ell(cx - 0.7 * k, cy - 0.9 * k, rx - 1.0 * k, ry - 1.1 * k, base, ang)
        if lit and min(rx, ry) >= 3:
            self.ell(cx - rx * 0.36, cy - ry * 0.42, max(1.0, rx * 0.34), max(1.0, ry * 0.26), light, ang)
            if shine and min(rx, ry) >= 4:
                self.px(cx - rx * 0.5, cy - ry * 0.5, shine)

    def sprite(self, rows: tuple[str, ...], pal: dict[str, Col], x: float, y: float, mirror: bool = False) -> None:
        w = max(len(r) for r in rows)
        for j, r in enumerate(rows):
            for i, ch in enumerate(r):
                if ch in pal:
                    self.px(x + (w - 1 - i if mirror else i), y + j, pal[ch])

    def paste(self, s: Image.Image, x: float, y: float) -> None:
        self.im.paste(s, (int(round(x)), int(round(y))), s)


def ell_pts(cx: float, cy: float, rx: float, ry: float, ang: float, n: int = 22) -> list[tuple[float, float]]:
    c, s = math.cos(math.radians(ang)), math.sin(math.radians(ang))
    out = []
    for i in range(n):
        t = 2 * math.pi * i / n
        x, y = rx * math.cos(t), ry * math.sin(t)
        out.append((cx + x * c - y * s - 0.5, cy + x * s + y * c - 0.5))
    return out


def outline(im: Image.Image, c: Col, pad: int = 1) -> Image.Image:
    """The sprite with a 1 px (4-neighbour) outline around its opaque pixels."""
    w, h = im.size
    out = new(w + 2 * pad, h + 2 * pad)
    out.paste(im, (pad, pad))
    a = out.getchannel("A")
    grown = a.copy()
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        grown = ImageChops.lighter(grown, ImageChops.offset(a, dx, dy))
    ring = ImageChops.subtract(grown, a)
    solid = Image.new("RGBA", out.size, (*c, 255))
    out.paste(solid, (0, 0), ring)
    return out


@lru_cache(maxsize=512)
def art(rows: tuple[str, ...], pal_items: tuple[tuple[str, Col], ...], line: Col | None = None) -> Image.Image:
    """A sprite from text, one character per pixel; '.' is clear. With line: a 1 px outline around it (and 1 px larger)."""
    pal = dict(pal_items)
    w = max(len(r) for r in rows)
    im = new(w, len(rows))
    for y, r in enumerate(rows):
        for x, ch in enumerate(r):
            if ch in pal:
                im.putpixel((x, y), (*pal[ch], 255))
    return outline(im, line) if line else im


def spr(rows: list[str] | tuple[str, ...], pal: dict[str, Col], line: Col | None = None) -> Image.Image:
    return art(tuple(rows), tuple(sorted(pal.items())), line)


# a 3x5 pixel font for the few words drawn into the picture (ACHOO, HIC, NO)
FONT: dict[str, tuple[str, ...]] = {
    "A": (".x.", "x.x", "xxx", "x.x", "x.x"), "C": (".xx", "x..", "x..", "x..", ".xx"), "H": ("x.x", "x.x", "xxx", "x.x", "x.x"),
    "I": ("xxx", ".x.", ".x.", ".x.", "xxx"), "O": (".x.", "x.x", "x.x", "x.x", ".x."), "N": ("x.x", "xxx", "xxx", "x.x", "x.x"),
    "!": ("x", "x", "x", ".", "x"), "Z": ("xxx", "..x", ".x.", "x..", "xxx"), "M": ("x.x", "xxx", "xxx", "x.x", "x.x"),
    "E": ("xxx", "x..", "xx.", "x..", "xxx"), "H2": (), "W": ("x.x", "x.x", "xxx", "xxx", "x.x"), "U": ("x.x", "x.x", "x.x", "x.x", "xxx"),
    "R": ("xx.", "x.x", "xx.", "x.x", "x.x"), "P": ("xx.", "x.x", "xx.", "x..", "x.."), "B": ("xx.", "x.x", "xx.", "x.x", "xx."),
    "Y": ("x.x", "x.x", ".x.", ".x.", ".x."), "T": ("xxx", ".x.", ".x.", ".x.", ".x."), "L": ("x..", "x..", "x..", "x..", "xxx"),
    "S": (".xx", "x..", ".x.", "..x", "xx."), "G": (".xx", "x..", "x.x", "x.x", ".xx"), "K": ("x.x", "x.x", "xx.", "x.x", "x.x"),
    "D": ("xx.", "x.x", "x.x", "x.x", "xx."), "F": ("xxx", "x..", "xx.", "x..", "x.."), "V": ("x.x", "x.x", "x.x", "x.x", ".x."),
    "X": ("x.x", "x.x", ".x.", "x.x", "x.x"), "J": ("..x", "..x", "..x", "x.x", ".x."), "Q": (".x.", "x.x", "x.x", "x.x", ".xx"),
    ".": (".", ".", ".", ".", "x"), " ": ("..", "..", "..", "..", ".."), "?": ("xx.", "..x", ".x.", "...", ".x."),
    # digits and + for the shared level strip (levels.py)
    "0": ("xxx", "x.x", "x.x", "x.x", "xxx"), "1": (".x.", "xx.", ".x.", ".x.", "xxx"), "2": ("xxx", "..x", "xxx", "x..", "xxx"),
    "3": ("xxx", "..x", ".xx", "..x", "xxx"), "4": ("x.x", "x.x", "xxx", "..x", "..x"), "5": ("xxx", "x..", "xxx", "..x", "xxx"),
    "6": ("xxx", "x..", "xxx", "x.x", "xxx"), "7": ("xxx", "..x", ".x.", ".x.", ".x."), "8": ("xxx", "x.x", "xxx", "x.x", "xxx"),
    "9": ("xxx", "x.x", "xxx", "..x", "xxx"), "+": ("...", ".x.", "xxx", ".x.", "..."),
}


def word(text: str, c: Col, line: Col | None = None) -> Image.Image:
    rows = ["", "", "", "", ""]
    for ch in text:
        g = FONT.get(ch, FONT[" "])
        for i in range(5):
            rows[i] += g[i] + "."
    return spr([r.replace("x", "x") for r in rows], {"x": c}, line)
