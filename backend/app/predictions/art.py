"""Asset artwork for the Predictions cards (2026-11-29, owner: "attractive asset-specific imagery, minimal text, premium visuals").

Drawn here with Pillow, never fetched: a deep background tinted by the asset, a soft glow, the asset's emblem (Bitcoin coin, Ether
diamond, Solana bars, gold / silver / copper ingots, a candlestick tile for stocks and indices, an oil drop for crude, a flame for
natural gas), and, when available, the asset's real last-30-days Hyperliquid daily closes as a thin line with a faint fill. No axes or
numbers on the line: it is the market's recent shape, labelled "30 days" in small type.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from PIL import Image, ImageDraw, ImageFilter

# asset -> (main colour, light highlight, background tint)
PALETTE: dict[str, tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]] = {
    "BTC": ((247, 147, 26), (255, 200, 120), (40, 22, 6)),
    "ETH": ((130, 140, 255), (200, 205, 255), (16, 18, 44)),
    "SOL": ((153, 69, 255), (20, 241, 149), (24, 10, 40)),
    "GOLD": ((232, 184, 74), (255, 228, 150), (38, 28, 8)),
    "SILVER": ((196, 202, 212), (245, 247, 250), (22, 25, 30)),
    "COPPER": ((205, 120, 70), (245, 175, 125), (36, 18, 10)),
    "SPX": ((64, 160, 255), (160, 210, 255), (8, 20, 40)),
    "XYZ100": ((64, 160, 255), (160, 210, 255), (8, 20, 40)),
    "QQQ": ((64, 160, 255), (160, 210, 255), (8, 20, 40)),
    "NVDA": ((118, 185, 0), (190, 235, 90), (14, 28, 6)),
    "TSLA": ((232, 33, 39), (255, 140, 140), (36, 8, 10)),
    "WTI": ((240, 160, 40), (255, 215, 140), (30, 20, 8)),
    "BRENT": ((240, 160, 40), (255, 215, 140), (30, 20, 8)),
    "NATGAS": ((60, 150, 255), (150, 220, 255), (8, 18, 36)),
}
GREEN, RED = (0, 229, 143), (255, 90, 95)


def palette(asset: str) -> tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]:
    return PALETTE.get(asset.upper(), PALETTE["SPX"])


def kind_of(asset: str) -> str:
    a = asset.upper()
    if a in ("BTC", "ETH", "SOL"):
        return a.lower()
    if a in ("GOLD", "SILVER", "COPPER"):
        return "ingot"
    if a in ("WTI", "BRENT"):
        return "drop"
    if a == "NATGAS":
        return "flame"
    return "candles"


def _mix(a: Sequence[int], b: Sequence[int], t: float) -> tuple[int, int, int]:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))  # type: ignore[return-value]


def background(img: Image.Image, asset: str) -> None:
    """A vertical gradient from the asset's dark tint to near-black."""
    _, _, tint = palette(asset)
    w, h = img.size
    d = ImageDraw.Draw(img)
    base = (5, 7, 6)
    for y in range(0, h, 2):
        t = y / h
        d.rectangle((0, y, w, y + 2), fill=_mix(tint, base, min(1.0, t * 1.15)))


def glow(img: Image.Image, cx: float, cy: float, r: float, color: Sequence[int], alpha: int) -> None:
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).ellipse((cx - r, cy - r, cx + r, cy + r), fill=(*color, alpha))
    img.paste(layer.filter(ImageFilter.GaussianBlur(r * 0.45)), (0, 0), layer.filter(ImageFilter.GaussianBlur(r * 0.45)))


def sparkline(img: Image.Image, box: tuple[float, float, float, float], closes: Sequence[float], color: Sequence[int]) -> bool:
    """The real closes as a 2px-equivalent line over a faint fill. False (nothing drawn) with fewer than 5 points."""
    pts = [float(c) for c in closes if c]
    if len(pts) < 5:
        return False
    x0, y0, x1, y1 = box
    lo, hi = min(pts), max(pts)
    span = (hi - lo) or 1.0
    xy = [(x0 + (x1 - x0) * i / (len(pts) - 1), y1 - (y1 - y0) * (p - lo) / span) for i, p in enumerate(pts)]
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.polygon([(x0, y1 + (y1 - y0) * 0.35), *xy, (x1, y1 + (y1 - y0) * 0.35)], fill=(*color, 34))
    img.paste(layer, (0, 0), layer)
    d = ImageDraw.Draw(img)
    scale = img.size[0] / 1280
    d.line(xy, fill=tuple(color), width=max(2, int(4 * scale)), joint="curve")
    ex, ey = xy[-1]
    r = 9 * scale
    d.ellipse((ex - r * 1.9, ey - r * 1.9, ex + r * 1.9, ey + r * 1.9), fill=_mix(color, (5, 7, 6), 0.65))
    d.ellipse((ex - r, ey - r, ex + r, ey + r), fill=tuple(color))
    return True


def emblem(img: Image.Image, asset: str, cx: float, cy: float, r: float, font_for: Any = None) -> None:
    """The asset's emblem centred at (cx, cy), about 2r wide. font_for(size_px) -> a font with the ₿ glyph (Inter)."""
    main, light, _ = palette(asset)
    d = ImageDraw.Draw(img)
    k = kind_of(asset)
    if k == "btc":
        for i in range(24, 0, -1):  # a soft radial shade: light upper-left to the main colour
            t = i / 24
            rr = r * t
            d.ellipse((cx - rr - r * 0.06 * (1 - t), cy - rr - r * 0.06 * (1 - t), cx + rr, cy + rr), fill=_mix(light, main, t))
        d.ellipse((cx - r * 0.86, cy - r * 0.86, cx + r * 0.86, cy + r * 0.86), outline=_mix(main, (255, 255, 255), 0.35), width=max(2, int(r * 0.03)))
        if font_for is not None:
            f = font_for(int(r * 1.25))
            d.text((cx + r * 0.02, cy + r * 0.04), "₿", font=f, fill=(255, 255, 255), anchor="mm")
    elif k == "eth":
        top, mid, bot, w = cy - r, cy + r * 0.12, cy + r, r * 0.62
        d.polygon([(cx, top), (cx + w, mid), (cx, mid + r * 0.22), (cx - w, mid)], fill=main)
        d.polygon([(cx, top), (cx + w, mid), (cx, mid + r * 0.22)], fill=_mix(main, (10, 10, 30), 0.35))
        d.polygon([(cx, top), (cx - w, mid), (cx, mid - r * 0.28)], fill=light)
        d.polygon([(cx - w, mid + r * 0.16), (cx, mid + r * 0.38), (cx + w, mid + r * 0.16), (cx, bot)], fill=_mix(main, light, 0.35))
        d.polygon([(cx, mid + r * 0.38), (cx + w, mid + r * 0.16), (cx, bot)], fill=_mix(main, (10, 10, 30), 0.25))
    elif k == "sol":
        h, gap, w, skew = r * 0.34, r * 0.22, r * 1.7, r * 0.34
        for i in range(3):
            y = cy - r * 0.95 + i * (h + gap)
            col = _mix(main, light, i / 2)
            if i == 1:  # the middle bar leans the other way
                d.polygon([(cx - w / 2, y), (cx + w / 2 - skew, y), (cx + w / 2, y + h), (cx - w / 2 + skew, y + h)], fill=col)
            else:
                d.polygon([(cx - w / 2 + skew, y), (cx + w / 2, y), (cx + w / 2 - skew, y + h), (cx - w / 2, y + h)], fill=col)
    elif k == "ingot":
        bw, bh = r * 1.0, r * 0.42
        spots = [(cx - bw * 0.56, cy + r * 0.38), (cx + bw * 0.56, cy + r * 0.38), (cx, cy - r * 0.12)]
        for (bx, by) in spots:
            inset = bw * 0.16
            d.polygon([(bx - bw / 2 + inset, by - bh / 2), (bx + bw / 2 - inset, by - bh / 2), (bx + bw / 2, by + bh / 2), (bx - bw / 2, by + bh / 2)],
                      fill=main)
            d.polygon([(bx - bw / 2 + inset, by - bh / 2), (bx + bw / 2 - inset, by - bh / 2), (bx + bw / 2 - inset * 1.6, by - bh * 0.18),
                       (bx - bw / 2 + inset * 1.6, by - bh * 0.18)], fill=light)
            d.line([(bx - bw / 2, by + bh / 2), (bx + bw / 2, by + bh / 2)], fill=_mix(main, (0, 0, 0), 0.35), width=max(2, int(r * 0.03)))
    elif k in ("drop", "flame"):
        def tear(scale: float, dy: float = 0.0) -> list[tuple[float, float]]:
            pts = []
            for i in range(0, 361, 6):  # a teardrop: pointed top, round bottom
                t = math.radians(i)
                x = r * 0.78 * scale * math.sin(t) * math.sin(t / 2) ** 0.9
                y = -r * scale * math.cos(t)
                pts.append((cx + x, cy + r * 0.12 + y * 0.98 + dy))
            return pts
        if k == "drop":  # crude: a dark, glossy drop with an amber rim
            d.polygon(tear(1.04), fill=main)
            d.polygon(tear(0.97), fill=(24, 16, 8))
            for i in range(10, 0, -1):
                d.polygon(tear(0.97 * i / 10, dy=r * 0.22 * (1 - i / 10)), fill=_mix((24, 16, 8), _mix(main, (24, 16, 8), 0.55), 1 - i / 10))
            d.ellipse((cx - r * 0.42, cy + r * 0.12, cx - r * 0.2, cy + r * 0.52), fill=_mix(light, (24, 16, 8), 0.15))
        else:  # natural gas: a blue flame, light core
            d.polygon(tear(1.0), fill=main)
            d.polygon(tear(0.66, dy=r * 0.3), fill=_mix(main, light, 0.6))
            d.polygon(tear(0.36, dy=r * 0.55), fill=(240, 250, 255))
    else:  # candles: a rounded tile with a short run of candles in the asset's colours
        tile = r * 1.0
        d.rounded_rectangle((cx - tile, cy - tile, cx + tile, cy + tile), radius=r * 0.28, fill=_mix(main, (5, 7, 6), 0.78),
                            outline=_mix(main, (5, 7, 6), 0.4), width=max(2, int(r * 0.025)))
        seq = [(0.62, 0.40, True), (0.48, 0.30, False), (0.55, 0.22, True), (0.40, 0.16, True), (0.46, 0.26, False), (0.30, 0.06, True)]
        n = len(seq)
        cw = tile * 1.5 / n
        for i, (top_f, body_f, up) in enumerate(seq):
            x = cx - tile * 0.75 + cw * (i + 0.5)
            col = GREEN if up else RED
            y_top = cy - tile * 0.7 + tile * 1.4 * (top_f - 0.06) * 0.9
            body_top = y_top + tile * 0.1
            body_bot = body_top + tile * (0.28 + body_f)
            d.line([(x, y_top), (x, body_bot + tile * 0.12)], fill=col, width=max(2, int(r * 0.03)))
            d.rounded_rectangle((x - cw * 0.3, body_top, x + cw * 0.3, body_bot), radius=cw * 0.08, fill=col)
