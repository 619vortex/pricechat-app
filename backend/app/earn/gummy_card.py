"""The picture under each GUMMY buy / sell announcement (owner, 2026-12-02: "make buys and sells super visible in the chat"): a bold
card that can't be scrolled past. Green BUY / red SELL, the dollar amount huge, the GUMMY amount, and the pixel GUMMY from the game
(happy on a buy, sad on a sell, in his current evolution). Whale buys get their own label. 960 x 540, drawn at 2x and scaled down."""

from __future__ import annotations

import io
from functools import lru_cache
from typing import Any

WHALE_USD = 500.0


def _font(size: int) -> Any:
    from PIL import ImageFont

    return ImageFont.load_default(size=size)


def _num(v: float) -> str:
    for div, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if v >= div:
            return f"{v / div:.2f}{unit}"
    return f"{v:,.0f}"


@lru_cache(maxsize=16)
def _gummy(stage: int, cond: str, scale: int, who: str = "gummy") -> Any:
    from PIL import Image

    from app.gummy_game import sprite

    flat = [v for rgb in sprite.palette(who) for v in rgb] + [0] * (768 - 3 * len(sprite.PALETTE))
    im = Image.new("P", (sprite.N, sprite.N))
    im.putpalette(flat)
    im.putdata([v for row in sprite.frame(stage, cond, 0, who=who) for v in row])
    return im.resize((sprite.N * scale, sprite.N * scale), Image.NEAREST).convert("RGB")


def card(side: str, usd: float | None, gummy: float, stage: int = 0, who: str = "gummy") -> bytes:
    from PIL import Image, ImageDraw

    s = 2
    name = "BAKED" if who == "baked" else "GUMMY"
    w, h = 960 * s, 540 * s
    buy = side == "buy"
    whale = buy and usd is not None and usd >= WHALE_USD
    top, bottom = ((0, 200, 120), (0, 120, 70)) if buy else ((235, 60, 80), (140, 20, 40))
    img = Image.new("RGB", (w, h), top)
    d = ImageDraw.Draw(img)
    for y in range(h):  # a strong vertical gradient
        k = y / h
        d.line([(0, y), (w, y)], fill=tuple(int(top[i] + (bottom[i] - top[i]) * k) for i in range(3)))
    for i in range(0, w + h, 90 * s):  # diagonal stripes, faint: a ticker-tape feel
        d.line([(i, 0), (i - h, h)], fill=tuple(min(255, c + 14) for c in top), width=18 * s)
    pic = _gummy(stage, "happy" if buy else "sad", 7 * s, who)
    frame = Image.new("RGB", (pic.width + 16 * s, pic.height + 16 * s), (255, 255, 255))
    frame.paste(pic, (8 * s, 8 * s))
    img.paste(frame, (w - frame.width - 50 * s, (h - frame.height) // 2))
    x = 56 * s
    head = ("🐳 WHALE BUY" if whale else "BUY") if buy else "SELL"
    head = head.replace("🐳 ", "")  # the default font has no emoji: the word carries it
    d.text((x, 52 * s), name, fill=(255, 255, 255), font=_font(40 * s))
    room = w - frame.width - 50 * s - x - 30 * s  # never under GUMMY's picture
    size = 130 * s
    while d.textlength(head, font=_font(size)) > room and size > 40 * s:
        size -= 4 * s
    d.text((x, 100 * s + (130 * s - size) // 2), head, fill=(255, 255, 255), font=_font(size))
    amount = f"${usd:,.0f}" if usd is not None and usd >= 100 else (f"${usd:,.2f}" if usd is not None else "")
    if amount:
        bw = d.textlength(amount, font=_font(96 * s)) + 48 * s
        d.rounded_rectangle([x, 270 * s, x + bw, 390 * s], radius=26 * s, fill=(255, 255, 255))
        d.text((x + 24 * s, 330 * s), amount, fill=bottom, font=_font(96 * s), anchor="lm")
    d.text((x, 420 * s), f"{_num(gummy)} {name}", fill=(255, 255, 255), font=_font(48 * s))
    d.text((x, 482 * s), "Solana · on-chain · Price Chat", fill=(255, 255, 255), font=_font(26 * s))
    out = img.resize((960, 540), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    return buf.getvalue()
