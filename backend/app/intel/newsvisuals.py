"""The wire's pictures, drawn plainly (owner, 2026-12-19: "Remove oversized typography, full-color posters, dramatic slogans and
unnecessary graphic decoration"). A chart looks like a trading screen, a heatmap like a market board, a photograph is left alone.

Everything is Pillow (production has no browser). The caption carries the news: no headline is ever set on a picture. Every picture is
W x H, with a small Price Chat mark; a photograph also carries its credit. Values are drawn as given: nothing is smoothed or filled in."""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

W, H, SS = 1280, 854, 2
ASSETS = Path(__file__).resolve().parent.parent / "newsdesk" / "assets"
MARKS = ASSETS / "marks"
BG, GRID, INK, DIM = (19, 23, 34), (36, 41, 54), (222, 225, 232), (139, 144, 158)
UP, DOWN = (38, 166, 154), (239, 83, 80)


class VisualError(ValueError):
    """The data can't be drawn honestly."""


@dataclass(frozen=True)
class Candle:
    t: datetime  # the candle's open time, UTC
    o: float
    h: float
    l: float  # noqa: E741 - the market's own letter
    c: float
    v: float = 0.0


@lru_cache(maxsize=64)
def _font(size: int, weight: str = "Medium") -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(ASSETS / "Inter-Variable.ttf"), size * SS)
    f.set_variation_by_name(weight)
    return f


def _png(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.convert("RGB").resize((W, H), Image.LANCZOS).save(out, "PNG", optimize=True)
    return out.getvalue()


class _C:
    """A supersampled canvas in output pixels."""

    def __init__(self, bg: tuple[int, int, int]) -> None:
        self.img = Image.new("RGB", (W * SS, H * SS), bg)
        self.d = ImageDraw.Draw(self.img)

    def rect(self, x0: float, y0: float, x1: float, y1: float, fill: tuple[int, int, int]) -> None:
        a = [round(v * SS) for v in (x0, y0, x1, y1)]
        self.d.rectangle((a[0], a[1], max(a[0], a[2] - 1), max(a[1], a[3] - 1)), fill=fill)

    def text(self, x: float, y: float, s: str, size: int, fill: tuple[int, int, int] = INK, weight: str = "Medium", anchor: str = "ls") -> float:
        f = _font(size, weight)
        self.d.text((x * SS, y * SS), s, font=f, fill=fill, anchor=anchor)
        return f.getlength(s) / SS

    def width(self, s: str, size: int, weight: str = "Medium") -> float:
        return _font(size, weight).getlength(s) / SS


def _kiwi(h: int) -> Image.Image:
    k = Image.open(ASSETS / "kiwi.webp").convert("RGBA")
    return k.resize((round(k.width * h / k.height), h), Image.LANCZOS)


def _brand(img: Image.Image, x1: float, y1: float, ink: tuple[int, int, int], size: int = 22) -> None:
    """The Kiwi on its green disc and the name, right-aligned at (x1, y1 = the baseline)."""
    d = ImageDraw.Draw(img)
    f = _font(size, "Bold")
    w = f.getlength("Price Chat")
    d.text((x1 * SS - w, y1 * SS), "Price Chat", font=f, fill=ink, anchor="ls")
    r = round(size * 0.82) * SS
    cx, cy = x1 * SS - w - r - 8 * SS, y1 * SS - size * 0.36 * SS
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(0, 229, 143))
    k = _kiwi(round(r * 1.25))
    img.paste(k, (round(cx - k.width / 2), round(cy - k.height / 2)), k)


def price(v: float) -> str:
    return f"{v:,.0f}" if abs(v) >= 10_000 else f"{v:,.2f}" if abs(v) >= 1 else f"{v:.4f}"


def _step(span: float, n: int) -> float:
    from app.growth.render import nice_step

    return nice_step(span, n)


def candles(rows: list[Candle], *, name: str, interval: str, venue: str, show_volume: bool = True) -> bytes:
    """A trading-screen candlestick chart of exactly these candles: the price scale hugs their own high and low."""
    if len(rows) < 2:
        raise VisualError("no candles")
    for a, b in zip(rows, rows[1:]):
        if b.t <= a.t:
            raise VisualError("candles out of order")
    for k in rows:
        if not (0 < k.l <= min(k.o, k.c) and max(k.o, k.c) <= k.h) or k.v < 0:
            raise VisualError(f"impossible candle at {k.t:%Y-%m-%d %H:%M}")
    c = _C(BG)
    x0, x1, y0, y1 = 0.0, W - 128.0, 118.0, H - 58.0
    lo, hi = min(k.l for k in rows), max(k.h for k in rows)
    vol_h = 92.0 if show_volume and any(k.v for k in rows) else 0.0
    pad = (hi - lo) * 0.05
    top, bot = hi + pad, lo - pad
    yb = y1 - vol_h - 8

    def y(p: float) -> float:
        return y0 + (top - p) / (top - bot) * (yb - y0)

    step = _step(top - bot, 7)
    p = (int(bot / step) + 1) * step
    while p < top:
        c.rect(x0, y(p), x1, y(p) + 1, GRID)
        if abs(y(p) - y(rows[-1].c)) > 32:  # the last price's own tag sits here
            c.text(x1 + 14, y(p) + 8, price(p), 21, DIM)
        p += step
    cw = (x1 - 12 - x0) / len(rows)
    last_day, last_x = None, -999.0
    mins = (rows[1].t - rows[0].t).total_seconds() / 60
    every = next(m for m in (15, 30, 60, 120, 240, 720, 1440, 10080) if m / mins * cw >= 118 or m == 10080)
    for i, k in enumerate(rows):
        cx = x0 + cw * (i + 0.5)
        if (k.t.hour * 60 + k.t.minute) % min(every, 1440) == 0 and cx - last_x > 100 and 40 < cx < x1 - 40:
            c.rect(cx, y0, cx + 1, y1, GRID)
            new = last_day is not None and k.t.date() != last_day
            c.text(cx, y1 + 32, f"{k.t.day} {k.t:%b}" if new or every >= 1440 else f"{k.t:%H:%M}", 21, INK if new else DIM, anchor="ms")
            last_x = cx
        last_day = k.t.date()
    vmax = max((k.v for k in rows), default=0) or 1
    for i, k in enumerate(rows):
        cx = x0 + cw * (i + 0.5)
        col = UP if k.c >= k.o else DOWN
        if vol_h:
            c.rect(cx - cw * 0.38, y1 - k.v / vmax * vol_h, cx + cw * 0.38, y1, tuple(round(a * 0.45 + b * 0.55) for a, b in zip(col, BG)))
        wick = max(1.5, min(3.0, cw * 0.09))
        c.rect(cx - wick / 2, y(k.h), cx + wick / 2, y(k.l), col)
        a, b = y(max(k.o, k.c)), y(min(k.o, k.c))
        c.rect(cx - cw * 0.38, a, cx + cw * 0.38, max(b, a + 2), col)
    c.rect(x1, y0, x1 + 1, y1, GRID)
    c.rect(x0, y1, W, y1 + 1, GRID)
    last = rows[-1]
    col = UP if last.c >= last.o else DOWN
    yl = y(last.c)
    for k in range(int(x0), int(x1), 10):
        c.rect(k, yl, k + 5, yl + 1.5, col)
    c.rect(x1 + 1, yl - 18, W, yl + 18, col)
    c.text(x1 + 14, yl + 8, price(last.c), 21, (255, 255, 255), "Bold")
    w = c.text(28, 50, name, 30, INK, "Bold")
    c.text(28 + w + 16, 50, f"{interval}  {venue}", 23, DIM)
    ch = (last.c / rows[0].o - 1) * 100
    x = 28.0
    for lab, v in (("O", rows[0].o), ("H", hi), ("L", lo), ("C", last.c)):
        x += c.text(x, 88, lab, 22, DIM) + 6
        x += c.text(x, 88, price(v), 22, INK) + 18
    c.text(x, 88, f"{'+' if ch >= 0 else '−'}{abs(ch):.2f}%", 22, UP if ch >= 0 else DOWN, "Bold")
    _brand(c.img, W - 28, 52, INK)
    return _png(c.img)


def _treemap(vals: list[float], x: float, y: float, w: float, h: float) -> list[tuple[float, float, float, float]]:
    """Squarified treemap: areas proportional to vals (largest first), as square as they go."""
    out: list[tuple[float, float, float, float]] = []
    total = sum(vals)
    rest = [v * w * h / total for v in vals]
    while rest:
        side = min(w, h)
        row: list[float] = []

        def worst(r: list[float]) -> float:
            s = sum(r)
            return max(max(side * side * a / (s * s), s * s / (side * side * a)) for a in r)

        while rest and (not row or worst(row + [rest[0]]) <= worst(row)):
            row.append(rest.pop(0))
        thick = sum(row) / side
        at = 0.0
        for a in row:
            ln = a / thick
            out.append((x, y + at, thick, ln) if w >= h else (x + at, y, ln, thick))
            at += ln
        if w >= h:
            x, w = x + thick, w - thick
        else:
            y, h = y + thick, h - thick
    return out


def heat(pct: float, full: float) -> tuple[int, int, int]:
    """Red to neutral to green; `full` per cent is full strength."""
    k = max(-1.0, min(1.0, pct / full))
    mid, end = (58, 63, 78), (22, 150, 92) if k >= 0 else (214, 48, 49)
    t = abs(k) ** 0.75
    return tuple(round(a + (b - a) * t) for a, b in zip(mid, end))


def logo(key: str) -> Image.Image | None:
    p = MARKS / f"{key}.png"
    return Image.open(p).convert("RGBA") if p.exists() else None


def heatmap(tiles: list[tuple[str, float, float]], *, title: str, note: str, full: float | None = None) -> bytes:
    """tiles = (symbol, size weight > 0, per cent change). Area follows the weight, colour the change, and the note says what the area is."""
    if len(tiles) < 2 or any(w <= 0 for _, w, _ in tiles):
        raise VisualError("heatmap needs at least two tiles with a positive size")
    tiles = sorted(tiles, key=lambda t: -t[1])
    top = sorted(abs(t[2]) for t in tiles)
    full = full or max(1.0, top[int(len(top) * 0.8)])
    c = _C(BG)
    c.text(24, 50, title, 28, INK, "Bold")
    for (sym, _, pct), (x, y, w, h) in zip(tiles, _treemap([t[1] for t in tiles], 14, 76, W - 28, H - 76 - 52)):
        c.rect(x + 1.5, y + 1.5, x + w - 1.5, y + h - 1.5, heat(pct, full))
        val = f"{'+' if pct >= 0 else '−'}{abs(pct):.1f}%"
        size = int(max(15, min(46, min(w / 4.4, h / 4.6))))
        mark = logo(sym) if min(w, h) >= 62 else None
        m = min(h * 0.34, w * 0.42, 130.0) if mark else 0.0
        gap = size * 0.35 if mark else 0.0
        while size > 12 and max(c.width(sym, size, "Bold"), c.width(val, size)) > w - 10:
            size -= 1
        block = m + gap + size * 2.15
        if block > h - 8:
            mark, m, gap, block = None, 0.0, 0.0, size * 2.15
        cy = y + (h - block) / 2
        if mark:
            mk = ImageOps.contain(mark, (round(m * 1.6 * SS), round(m * SS)), Image.LANCZOS)
            c.img.paste(mk, (round((x + w / 2) * SS - mk.width / 2), round(cy * SS + (m * SS - mk.height) / 2)), mk)
        if block <= h - 4:
            c.text(x + w / 2, cy + m + gap + size * 0.85, sym, size, (255, 255, 255), "Bold", "ms")
            c.text(x + w / 2, cy + m + gap + size * 1.98, val, size, (255, 255, 255), "Medium", "ms")
    c.text(24, H - 20, note, 20, DIM)
    _brand(c.img, W - 24, 50, INK)
    return _png(c.img)


def liquidations(bars: list[tuple[datetime, float, float]], *, title: str, note: str) -> bytes:
    """bars = (minute, longs closed, shorts closed) in dollars: shorts above the line, longs below, on one scale."""
    if len(bars) < 2 or any(a < 0 or b < 0 for _, a, b in bars):
        raise VisualError("liquidation bars need two or more non-negative rows")
    c = _C(BG)
    x0, x1, y0, y1 = 28.0, W - 118.0, 176.0, H - 98.0
    up, dn = max(b for *_, b in bars), max(a for _, a, _ in bars)
    if up + dn <= 0:
        raise VisualError("nothing was liquidated")
    k = (y1 - y0) / ((up + dn) * 1.04)
    zero = y0 + up * 1.02 * k
    step = _step(up + dn, 6)
    v = -int(dn / step) * step
    while v <= up:
        c.rect(x0, zero - v * k, x1, zero - v * k + 1, GRID if v else DIM)
        c.text(x1 + 12, zero - v * k + 7, f"${abs(v) / 1e6:g}M" if v else "0", 21, DIM)
        v += step
    cw = (x1 - x0) / len(bars)
    for i, (t, a, b) in enumerate(bars):
        x = x0 + cw * i
        c.rect(x + cw * 0.12, zero - b * k, x + cw * 0.88, zero, UP)
        c.rect(x + cw * 0.12, zero, x + cw * 0.88, zero + a * k, DOWN)
        if t.minute % 15 == 0:
            c.text(x + cw / 2, y1 + 34, f"{t:%H:%M}", 21, DIM, anchor="ms")
    c.text(28, 50, title, 28, INK, "Bold")
    x = 28.0
    for lab, tot, col in (("Shorts", sum(b for *_, b in bars), UP), ("Longs", sum(a for _, a, _ in bars), DOWN)):
        c.rect(x, 102, x + 20, 122, col)
        x += 30 + c.text(x + 30, 121, f"{lab} ${tot / 1e6:.1f}M", 26, INK, "SemiBold") + 36
    c.text(28, H - 20, note, 20, DIM)
    _brand(c.img, W - 28, 52, INK)
    return _png(c.img)


def amount(v: float, unit: str) -> str:
    a, sign = abs(v), "−" if v < 0 else ""
    n = f"{a / 1e9:.3g}B" if a >= 1e9 else f"{a / 1e6:.3g}M" if a >= 1e6 else f"{a / 1e3:.3g}K" if a >= 1e3 else f"{a:g}"
    return f"{sign}{'$' if unit == '$' else ''}{n}"


def series(rows: list[Any], *, form: str, title: str, unit: str, note: str) -> bytes:
    """A company's or an institution's own figures over time. rows = (ISO date, value), oldest first. Bars stand on zero, one per report, the newest
    bright; a line sits on its dates. The newest value is written on the picture."""
    pts = [(datetime.fromisoformat(str(r[0])), float(r[1])) for r in rows]
    if len(pts) < 2 or any(b[0] <= a[0] for a, b in zip(pts, pts[1:])):
        raise VisualError("a series needs two or more rows in order")
    vals = [v for _, v in pts]
    bars = form == "bars"
    lo, hi = min(0.0, *vals) if bars or min(vals) < 0 else min(vals), max(0.0, *vals) if bars or max(vals) < 0 else max(vals)
    if hi <= lo:
        raise VisualError("a flat series")
    pad = (hi - lo) * 0.09
    top, bot = hi + pad, lo - (pad if lo < 0 or not bars else 0)
    c = _C(BG)
    x0, x1, y0, y1 = 28.0, W - 128.0, 118.0, H - 98.0
    y = lambda v: y0 + (top - v) / (top - bot) * (y1 - y0)  # noqa: E731
    step = _step(top - bot, 6)
    v = -int(-bot / step) * step if bot < 0 else (int(bot / step) + (0 if bot == 0 else 1)) * step
    last, newest = y(vals[-1]), vals[-1]
    while v <= top:
        c.rect(x0, y(v), x1, y(v) + 1, DIM if abs(v) < step / 1e6 else GRID)
        if abs(y(v) - last) > 32:
            c.text(x1 + 14, y(v) + 8, amount(round(v, 9), unit), 21, DIM)
        v += step
    n = len(pts)
    if bars:
        cw = (x1 - x0) / n
        xs = [x0 + cw * (i + 0.5) for i in range(n)]
        half = min(cw * 0.39, 38)
        for i, (_, v) in enumerate(pts):
            col = UP if v >= 0 else DOWN
            if i < n - 1:
                col = tuple(round(a * 0.55 + b * 0.45) for a, b in zip(col, BG))
            c.rect(xs[i] - half, min(y(v), y(0)), xs[i] + half, max(y(v), y(0), min(y(v), y(0)) + 2), col)
    else:
        span = (pts[-1][0] - pts[0][0]).total_seconds()
        xs = [x0 + (x1 - x0) * (t - pts[0][0]).total_seconds() / span for t, _ in pts]
        c.d.line([(x * SS, y(v) * SS) for x, (_, v) in zip(xs, pts)], fill=UP if newest >= 0 else DOWN, width=3 * SS, joint="curve")
        c.d.ellipse([(xs[-1] - 6) * SS, (last - 6) * SS, (xs[-1] + 6) * SS, (last + 6) * SS], fill=UP if newest >= 0 else DOWN)
    long, lx, seen = (pts[-1][0] - pts[0][0]).days > 900, -999.0, None
    for x, (t, _) in zip(xs, pts):
        lab = f"{t:%Y}" if long else f"{t:%b %y}"
        if lab != seen and x - lx > (90 if long else 118) and 40 < x < x1 - 20:
            c.text(x, y1 + 34, lab, 21, DIM, anchor="ms")
            lx = x
        seen = lab
    c.rect(x1 + 1, last - 18, W, last + 18, UP if newest >= 0 else DOWN)
    c.text(x1 + 12, last + 8, amount(newest, unit), 21, (255, 255, 255), "Bold")
    size = next((s for s in (28, 25, 22, 19) if c.width(title, s, "Bold") < W - 260), 19)
    c.text(28, 52, title, size, INK, "Bold")
    if unit != "$":
        c.text(28, 88, unit, 21, DIM)
    c.text(28, H - 20, note, 20, DIM)
    _brand(c.img, W - 28, 52, INK)
    return _png(c.img)


def photo(img: Image.Image, credit: str) -> bytes:
    """The photograph, cropped to the frame and otherwise untouched, with its credit and the mark in the bottom corners."""
    from app.newsdesk import photos

    out, _ = photos.smart_crop(img.convert("RGB"), (W, H))
    c = _C(BG)
    c.img = out.resize((W * SS, H * SS), Image.LANCZOS)
    shade = Image.new("L", (1, 120), 0)
    for i in range(120):
        shade.putpixel((0, i), round(150 * (i / 119) ** 1.4))
    strip = shade.resize((W * SS, 120 * SS))
    c.img.paste((0, 0, 0), (0, (H - 120) * SS), strip)
    c.d = ImageDraw.Draw(c.img)
    c.text(24, H - 24, credit, 18, (235, 235, 235))
    _brand(c.img, W - 24, H - 24, (255, 255, 255))
    return _png(c.img)


def logo_card(mark: Image.Image, *, bg: tuple[int, int, int], credit: str = "") -> bytes:
    """A company's logo, whole, centred on a plain ground."""
    c = _C(bg)
    m = ImageOps.contain(mark.convert("RGBA"), (round(W * 0.52 * SS), round(H * 0.40 * SS)), Image.LANCZOS)
    c.img.paste(m, ((W * SS - m.width) // 2, (H * SS - m.height) // 2), m)
    ink = (20, 22, 28) if sum(bg) > 380 else (255, 255, 255)
    if credit:
        c.text(24, H - 24, credit, 18, ink)
    _brand(c.img, W - 24, H - 24, ink)
    return _png(c.img)
