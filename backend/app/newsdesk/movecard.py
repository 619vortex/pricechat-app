"""The market-move card (owner, 2026-12-04, approved from previews): the move is the largest thing on the card, a large recognisable logo,
a clean high-contrast chart without grid or tags, and one readable footer naming the instrument and where the price is from. Several assets
moving together get a row each (logo, own line, own number), never a footer mention.

Logos (owner, 2026-12-04: "recognizable asset and company logos where permitted"): the marks in assets/marks are rasterised from Simple
Icons (assets/marks/SOURCES.md), which drops a brand when its owner objects; a market without a permitted mark (Amazon, Microsoft, the S&P 500,
currencies) shows its name on its tile. Metals and energy have drawn icons (a bar of bullion, a drop, a flame), never a brand.
Only the picture changes here: what is detected, checked and when it is sent are untouched (marketlane)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ASSETS = Path(__file__).resolve().parent / "assets"
MARKS = ASSETS / "marks"
S = 2  # drawn at twice the size and scaled down: smooth edges
W, H = 1280, 720
BG = (8, 10, 13)
TEXT = (244, 246, 248)
MUTED = (132, 140, 150)
FAINT = (52, 58, 66)
RULE = (26, 30, 36)
GREEN = (22, 214, 120)
RED = (255, 64, 82)

# tile colour per instrument, and what goes on it: a mark file (white), a drawn icon, or the name
TILES: dict[str, tuple[tuple[int, int, int], str]] = {
    "BTC": ((247, 147, 26), "mark"), "ETH": ((98, 126, 234), "mark"), "SOL": ((112, 64, 220), "mark"), "XRP": ((35, 41, 47), "mark"),
    "NVDA": ((118, 185, 0), "mark"), "TSLA": ((204, 0, 0), "mark"), "AAPL": ((29, 29, 31), "mark"), "META": ((4, 103, 223), "mark"),
    "GOOGL": ((66, 133, 244), "mark"), "AMD": ((237, 28, 36), "mark"), "COIN": ((0, 82, 255), "mark"), "MSTR": ((217, 35, 46), "mark"),
    "AMZN": ((35, 47, 62), "text:amazon"), "MSFT": ((36, 36, 40), "text:MSFT"), "SPX": ((28, 64, 140), "text:S&P"),
    "GOLD": ((40, 32, 10), "ingot:gold"), "SILVER": ((34, 38, 44), "ingot:silver"), "COPPER": ((46, 26, 16), "ingot:copper"),
    "WTI": ((24, 24, 26), "drop"), "BRENT": ((24, 24, 26), "drop"), "NATGAS": ((20, 34, 60), "flame"),
    "EURUSD": ((0, 51, 153), "text:€"), "USDJPY": ((188, 0, 45), "text:¥"), "GBPUSD": ((1, 33, 105), "text:£"),
}
INGOTS = {"gold": ((255, 214, 92), (214, 160, 32)), "silver": ((232, 236, 242), (160, 168, 180)), "copper": ((236, 150, 96), (184, 96, 52))}
MARK_SCALE = {"BTC": 0.74, "AMD": 0.80, "COIN": 0.80, "NVDA": 0.70, "TSLA": 0.60, "MSTR": 0.50}


@dataclass
class Row:
    """One asset on a card: its key (marketlane.INSTRUMENTS), name, ticker line, move %, price now, price shown at the start, chart points
    ((unix seconds, price), oldest first; [] for none) and how its price is written."""
    key: str
    name: str
    ticker: str
    pct: float
    price: str
    start: str
    pts: list[tuple[float, float]]


def anton(px: float) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(ASSETS / "Anton-Regular.ttf"), int(px * S))


def inter(px: float, weight: str = "Bold") -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(ASSETS / "Inter-Variable.ttf"), int(px * S))
    try:
        f.set_variation_by_name(weight)
    except (OSError, ValueError):  # a font without named instances: its default weight
        pass
    return f


def _fit(m: Image.Image, size: int) -> Image.Image:
    box = m.getbbox()
    if box:
        m = m.crop(box)
    r = min(size / m.width, size / m.height)
    m = m.resize((max(1, int(m.width * r)), max(1, int(m.height * r))), Image.LANCZOS)
    out = Image.new("L", (size, size), 0)
    out.paste(m, ((size - m.width) // 2, (size - m.height) // 2))
    return out


def _mark(key: str, size: int) -> Image.Image | None:
    path = MARKS / f"{key}.png"
    if not path.exists():
        return None
    return _fit(Image.open(path).convert("RGBA").getchannel("A"), size)


def _ingot(size: int, metal: str) -> Image.Image:
    light, dark = INGOTS[metal]
    s = size * 4
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.polygon([(0.14 * s, 0.50 * s), (0.86 * s, 0.50 * s), (0.92 * s, 0.72 * s), (0.08 * s, 0.72 * s)], fill=(*dark, 255))
    d.polygon([(0.26 * s, 0.30 * s), (0.74 * s, 0.30 * s), (0.86 * s, 0.50 * s), (0.14 * s, 0.50 * s)], fill=(*light, 255))
    d.line([(0.30 * s, 0.36 * s), (0.62 * s, 0.36 * s)], fill=(255, 255, 255, 150), width=int(0.025 * s))
    return im.resize((size, size), Image.LANCZOS)


def _drop(size: int, flame: bool = False) -> Image.Image:
    s = size * 4
    im = Image.new("L", (s, s), 0)
    d = ImageDraw.Draw(im)
    cx, cy, r = 0.5 * s, 0.60 * s, 0.24 * s
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=255)
    d.polygon([(cx - r * 0.93, cy - r * 0.37), (cx, 0.12 * s), (cx + r * 0.93, cy - r * 0.37)], fill=255)
    if flame:  # a flame: the drop with a bite out of its side
        d.ellipse((cx - r * 0.2, cy - r * 0.2, cx + r * 0.9, cy + r * 0.9), fill=0)
    return im.resize((size, size), Image.LANCZOS)


class Card:
    def __init__(self) -> None:
        self.img = Image.new("RGB", (W * S, H * S), BG)
        self.d = ImageDraw.Draw(self.img)

    def text(self, xy: tuple[float, float], s: str, font: ImageFont.FreeTypeFont, fill: tuple[int, int, int], anchor: str = "la") -> None:
        self.d.text((xy[0] * S, xy[1] * S), s, font=font, fill=fill, anchor=anchor)

    def tw(self, s: str, font: ImageFont.FreeTypeFont) -> float:
        b = self.d.textbbox((0, 0), s, font=font)
        return (b[2] - b[0]) / S

    def fit(self, s: str, width: float, px: float, least: float, weight: str = "Bold") -> ImageFont.FreeTypeFont:
        while px > least and self.tw(s, inter(px, weight)) > width:
            px -= 2
        return inter(px, weight)

    def glow(self, col: tuple[int, int, int], box: tuple[float, float, float, float], radius: float = 150, alpha: int = 34) -> None:
        layer = Image.new("RGB", self.img.size, (0, 0, 0))
        ImageDraw.Draw(layer).ellipse([v * S for v in box], fill=tuple(int(c * alpha / 255) for c in col))
        self.img = ImageChops.add(self.img, layer.filter(ImageFilter.GaussianBlur(radius * S)))
        self.d = ImageDraw.Draw(self.img)

    def tile(self, key: str, x: float, y: float, size: float) -> None:
        col, what = TILES.get(key, ((40, 46, 54), f"text:{key[:4]}"))
        self.d.rounded_rectangle((x * S, y * S, (x + size) * S, (y + size) * S), size * 0.24 * S, fill=col)
        cx, cy = (x + size / 2) * S, (y + size / 2) * S
        if what.startswith("ingot:"):
            im = _ingot(int(size * S * 0.86), what[6:])
            self.img.paste(im, (int(cx - im.width / 2), int(cy - im.height / 2)), im)
            self.d = ImageDraw.Draw(self.img)
            return
        m = None
        if what == "mark":
            m = _mark(key, int(size * S * MARK_SCALE.get(key, 0.58)))
        elif what in ("drop", "flame"):
            m = _drop(int(size * S * 0.56), flame=what == "flame")
        if m is None:  # no permitted mark: the name, fitted to the tile
            word = what[5:] if what.startswith("text:") else key[:4]
            px = size * (0.40 if len(word) <= 3 else 0.30 if len(word) <= 4 else 0.22)
            self.text((x + size / 2, y + size / 2 + 2), word, anton(px), (255, 255, 255), anchor="mm")
            return
        self.img.paste(Image.new("RGB", m.size, (255, 255, 255)), (int(cx - m.width / 2), int(cy - m.height / 2)), m)
        self.d = ImageDraw.Draw(self.img)

    def move(self, x: float, y: float, pct: float, px: float, col: tuple[int, int, int], anchor: str = "l") -> None:
        """The percentage with a drawn sign as wide as a digit (Anton's own minus is a short hyphen). y: the digits' top."""
        f = anton(px)
        digits = f"{abs(pct):.1f}%" if abs(pct) >= 0.95 else f"{abs(pct):.2f}%"
        dw = self.tw(digits, f)
        gh = -self.d.textbbox((0, 0), "0", font=f, anchor="ls")[1] / S
        sw, th, gap = gh * 0.42, max(6.0, gh * 0.12), gh * 0.10
        left = x if anchor == "l" else x - (sw + gap + dw)
        mid = y + gh / 2
        self.d.rectangle((left * S, (mid - th / 2) * S, (left + sw) * S, (mid + th / 2) * S), fill=col)
        if pct > 0:
            c = left + sw / 2
            self.d.rectangle(((c - th / 2) * S, (mid - sw / 2) * S, (c + th / 2) * S, (mid + sw / 2) * S), fill=col)
        self.d.text(((left + sw + gap) * S, (y + gh) * S), digits, font=f, fill=col, anchor="ls")

    def chart(self, box: tuple[float, float, float, float], pts: list[tuple[float, float]], col: tuple[int, int, int], *, width: float = 6,
              dot: bool = True) -> None:
        """One line, a soft fill, a dotted line where the window started, a dot for now. No grid, scale or tags."""
        if len(pts) < 2:
            return
        x0, y0, x1, y1 = box
        vals = [v for _, v in pts]
        lo, hi = min(vals), max(vals)
        pad = (hi - lo) * 0.10 or abs(hi) * 0.002 or 1.0
        lo, hi = lo - pad, hi + pad
        t0, t1 = pts[0][0], pts[-1][0]
        span = (t1 - t0) or 1.0
        xy = [((x0 + (x1 - x0) * (t - t0) / span) * S, (y1 - (y1 - y0) * (v - lo) / (hi - lo)) * S) for t, v in pts]
        by, xx = xy[0][1], x0 * S
        while xx < x1 * S:
            self.d.ellipse((xx - 1.6 * S, by - 1.6 * S, xx + 1.6 * S, by + 1.6 * S), fill=FAINT)
            xx += 12 * S
        mask = Image.new("L", self.img.size, 0)
        ImageDraw.Draw(mask).polygon(xy + [(xy[-1][0], y1 * S), (xy[0][0], y1 * S)], fill=255)
        fade = Image.new("L", self.img.size, 0)
        fd = ImageDraw.Draw(fade)
        top = int(min(p[1] for p in xy))
        for yy in range(top, int(y1 * S), 2):
            fd.line((0, yy, self.img.width, yy), fill=int(95 * (1 - (yy - top) / max(1, y1 * S - top)) ** 1.4))
        self.img.paste(Image.new("RGB", self.img.size, col), (0, 0), ImageChops.multiply(mask, fade))
        self.d = ImageDraw.Draw(self.img)
        ex, ey = xy[-1]
        if dot:
            for rr, a in ((24, 34), (15, 80)):
                halo = tuple(int(BG[i] + (col[i] - BG[i]) * a / 255) for i in range(3))
                self.d.ellipse((ex - rr * S, ey - rr * S, ex + rr * S, ey + rr * S), fill=halo)
        self.d.line(xy, fill=col, width=int(width * S), joint="curve")
        if dot:
            self.d.ellipse((ex - 8 * S, ey - 8 * S, ex + 8 * S, ey + 8 * S), fill=col, outline=TEXT, width=3 * S)

    def footer(self, source: str, now: datetime) -> None:
        self.d.line((56 * S, 664 * S, (W - 56) * S, 664 * S), fill=RULE, width=S)
        self.text((56, 692), "PRICE CHAT", anton(24), TEXT, anchor="lm")
        line = f"{source}  ·  {now:%d %b %H:%M} UTC"
        self.text((W - 56, 692), line, self.fit(line, W - 300, 17, 13, "Medium"), MUTED, anchor="rm")

    def png(self) -> bytes:
        out = BytesIO()
        self.img.resize((W, H), Image.LANCZOS).save(out, "PNG", optimize=True)
        return out.getvalue()


def single(row: Row, window: str, source: str, now: datetime) -> bytes:
    col = GREEN if row.pct > 0 else RED
    c = Card()
    c.glow(col, (700, 120, 1300, 700))
    c.tile(row.key, 56, 52, 112)
    c.text((192, 86), row.name, c.fit(row.name, 760, 50, 30), TEXT, anchor="lm")
    c.text((194, 136), f"{row.ticker}  ·  {window}", inter(24, "Medium"), MUTED, anchor="lm")
    if len(row.pts) >= 2:
        c.move(58, 226, row.pct, 212, col)
        c.chart((672, 150, W - 72, 600), row.pts, col)
    else:  # no price path to draw: the move alone, larger
        c.move(58, 210, row.pct, 260, col)
    c.text((58, 548), row.price, inter(54, "Bold"), TEXT, anchor="lm")
    if row.start:
        c.text((60, 600), f"from {row.start}", inter(24, "Medium"), MUTED, anchor="lm")
    c.footer(source, now)
    return c.png()


def combined(rows: list[Row], title: str, window: str, source: str, now: datetime) -> bytes:
    """Up to four assets moving together, biggest move first: each with its logo, name, price, own chart and own number."""
    rows = rows[:4]
    col = GREEN if rows[0].pct > 0 else RED
    c = Card()
    c.glow(col, (-200, -300, 700, 300), radius=170, alpha=30)
    c.text((56, 72), title, c.fit(title, W - 112, 46, 30), TEXT, anchor="lm")
    c.text((58, 118), window, inter(24, "Medium"), MUTED, anchor="lm")
    rh = 488 / max(len(rows), 1) if len(rows) > 2 else 200
    big = 84 if len(rows) <= 2 else 74
    for n, r in enumerate(rows):
        y = 160 + n * min(rh, 200)
        h = min(rh, 200)
        pc = GREEN if r.pct > 0 else RED
        if n:
            c.d.line((56 * S, (y - 6) * S, (W - 56) * S, (y - 6) * S), fill=RULE, width=S)
        ts = min(88.0, h - 34)
        c.tile(r.key, 56, y + (h - ts) / 2 - 6, ts)
        c.text((80 + ts, y + h / 2 - 22), r.name, c.fit(r.name, 290, 36, 24), TEXT, anchor="lm")
        c.text((82 + ts, y + h / 2 + 18), r.price, inter(22, "Medium"), MUTED, anchor="lm")
        c.chart((470, y + 18, 830, y + h - 22), r.pts, pc, width=4, dot=False)
        px = big if n == 0 else big - 14
        c.move(W - 56, y + h / 2 - 6 - px * 0.42, r.pct, px, pc, anchor="r")
    c.footer(source, now)
    return c.png()
