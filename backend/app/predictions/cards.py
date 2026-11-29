"""Price Chat Predictions images (Pillow, drawn here, never fetched): the call card posted in the group, the result card, and the member's
shareable card. Kiwi identity: near-black #050706, Price Chat green #00e58f, Anton display type, Inter text, the canonical kiwi.

Every card names the instrument and settlement source in small type ("Hyperliquid BTC perpetual, daily close 00:00 UTC") and says what
it is ("A free game for XP. Not financial advice."). No price targets, no advice wording.
"""

from __future__ import annotations

import io
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ASSETS = Path(__file__).resolve().parents[1] / "newsdesk" / "assets"
BG = (5, 7, 6)
RAISE = (13, 19, 16)
LINE = (32, 44, 38)
TEXT = (244, 245, 243)
SOFT = (195, 201, 197)
MUTED = (133, 141, 136)
GREEN = (0, 229, 143)
RED = (255, 90, 95)
GOLD = (245, 197, 66)
SS = 2  # drawn at 2x and scaled down: smooth edges
FOOT = "A free game for XP · no money involved · not financial advice"


@lru_cache(maxsize=32)
def _anton(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(ASSETS / "Anton-Regular.ttf"), size * SS)


@lru_cache(maxsize=32)
def _inter(size: int, weight: str = "Bold") -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(ASSETS / "Inter-Variable.ttf"), size * SS)
    f.set_variation_by_name(weight)
    return f


@lru_cache(maxsize=4)
def _kiwi(px: int) -> Image.Image:
    k = Image.open(ASSETS / "kiwi.webp").convert("RGBA")
    k.thumbnail((px * SS, px * SS), Image.LANCZOS)
    return k


class _C:
    def __init__(self, w: int, h: int) -> None:
        self.w, self.h = w, h
        self.img = Image.new("RGB", (w * SS, h * SS), BG)
        self.d = ImageDraw.Draw(self.img)

    def glow(self, cx: float, cy: float, r: float, color: tuple[int, int, int], alpha: int) -> None:
        layer = Image.new("RGBA", self.img.size, (0, 0, 0, 0))
        ImageDraw.Draw(layer).ellipse(((cx - r) * SS, (cy - r) * SS, (cx + r) * SS, (cy + r) * SS), fill=(*color, alpha))
        layer = layer.filter(ImageFilter.GaussianBlur(r * SS * 0.45))
        self.img.paste(layer, (0, 0), layer)
        self.d = ImageDraw.Draw(self.img)

    def text(self, xy: tuple[float, float], s: str, font: ImageFont.FreeTypeFont, fill: tuple[int, int, int], anchor: str = "la") -> None:
        self.d.text((xy[0] * SS, xy[1] * SS), s, font=font, fill=fill, anchor=anchor)

    def tw(self, s: str, font: ImageFont.FreeTypeFont) -> float:
        return self.d.textlength(s, font=font) / SS

    def rect(self, box: tuple[float, float, float, float], fill: Any, r: float = 0, outline: Any = None, width: int = 0) -> None:
        self.d.rounded_rectangle(tuple(v * SS for v in box), radius=r * SS, fill=fill, outline=outline, width=width * SS)  # type: ignore[arg-type]

    def kiwi(self, x: float, y: float, px: int) -> None:
        k = _kiwi(px)
        self.img.paste(k, (int(x * SS), int(y * SS)), k)

    def medal(self, cx: float, cy: float, r: float) -> None:
        """The kiwi on a Price Chat green disc (the kiwi itself is dark: on the dark ground it needs the disc)."""
        self.d.ellipse(((cx - r) * SS, (cy - r) * SS, (cx + r) * SS, (cy + r) * SS), fill=GREEN)
        k = _kiwi(int(r * 1.5))
        self.img.paste(k, (int(cx * SS - k.width / 2), int(cy * SS - k.height / 2 + r * 0.06 * SS)), k)

    def fit(self, s: str, maxw: float, size: int, minsize: int) -> ImageFont.FreeTypeFont:
        while size > minsize and self.tw(s, _anton(size)) > maxw:
            size -= 2
        return _anton(size)

    def wrap(self, s: str, font: ImageFont.FreeTypeFont, width: float) -> list[str]:
        lines: list[str] = []
        for word in s.split():
            if lines and self.tw(f"{lines[-1]} {word}", font) <= width:
                lines[-1] = f"{lines[-1]} {word}"
            else:
                lines.append(word)
        return lines

    def png(self) -> bytes:
        out = self.img.resize((self.w, self.h), Image.LANCZOS)
        buf = io.BytesIO()
        out.save(buf, "PNG", optimize=True)
        return buf.getvalue()


def _brand(c: _C, x: float, y: float, label: str) -> None:
    c.medal(x + 18, y + 13, 20)
    c.text((x + 50, y + 3), label.upper(), _inter(17, "Bold"), GREEN)


def _footer(c: _C, pad: float, source: str) -> None:
    c.d.line((pad * SS, (c.h - 70) * SS, (c.w - pad) * SS, (c.h - 70) * SS), fill=LINE, width=2 * SS)
    c.text((pad, c.h - 52), "Price Chat Predictions", _inter(18, "Bold"), TEXT)
    c.text((pad, c.h - 28), FOOT, _inter(14, "Medium"), MUTED)
    c.text((c.w - pad, c.h - 40), source, _inter(14, "Medium"), MUTED, anchor="rm")


def _art_canvas(w: int, h: int, asset: str) -> _C:
    from app.predictions import art

    c = _C(w, h)
    art.background(c.img, asset)
    return c


def call_card(q: dict[str, Any], w: int = 1280, h: int = 720) -> bytes:
    """The group post's image (2026-11-29, owner: asset imagery, minimal text): the asset's emblem and its real 30-day price line, the
    asset name, one short question, the reference and the lock. q: {kind, asset, name, title, ref_label, lock_label, options, settle_label,
    day_label, closes?}. The vote split is never drawn on it (hidden until lock)."""
    from app.predictions import art

    asset = str(q.get("asset") or "BTC")
    main, light, _ = art.palette(asset)
    c = _art_canvas(w, h, asset)
    S = SS
    art.glow(c.img, w * 0.73 * S, h * 0.42 * S, 330 * S, main, 70)
    drew = art.sparkline(c.img, (w * 0.06 * S, h * 0.6 * S, w * 0.96 * S, h * 0.8 * S), q.get("closes") or [], main)
    art.emblem(c.img, asset, w * 0.75 * S, h * 0.38 * S, 150 * S, font_for=lambda px: _inter(px // S, "Bold"))
    pad = 72
    kicker = f"{'DAILY' if q['kind'] == 'daily' else 'WEEKLY'} PREDICTION · {str(q['day_label']).upper()}"
    c.text((pad, 70), kicker, _inter(18, "Bold"), main)
    name = str(q.get("name") or asset).upper()
    c.text((pad, 104), name, c.fit(name, w * 0.52, 120, 70), TEXT)
    question = "Higher or lower?" if q["kind"] == "daily" else "Where does it close Sunday?"
    c.text((pad, 250), question, _inter(44, "Bold"), light)
    c.text((pad, 314), f"{q['ref_label']}  ·  🔒 {q['lock_label']}".replace("🔒 ", "locks "), _inter(26, "SemiBold"), SOFT)
    if drew:
        c.text((w * 0.96, h * 0.8 - 210), "30 days", _inter(14, "SemiBold"), MUTED, anchor="ra")
    c.medal(pad + 16, h - 46, 16)
    c.text((pad + 42, h - 58), "Price Chat Predictions", _inter(18, "Bold"), TEXT)
    c.text((w - pad, h - 50), q["settle_label"], _inter(14, "Medium"), MUTED, anchor="rm")
    return c.png()


def digest_card(d: dict[str, Any], w: int = 1280, h: int = 720) -> bytes:
    """The consolidated daily post's image: one panel per market (emblem, name, real 30-day line, reference, lock). d: {day_label,
    settle_label, rows: [{name, asset, mark, category, ref_label, sub, lock_label, closes?}]}. Never draws a split (hidden until each lock)."""
    from app.predictions import art

    rows = (d.get("rows") or [])[:3]
    first = str(rows[0].get("asset") or "BTC") if rows else "BTC"
    c = _art_canvas(w, h, first)
    S = SS
    pad = 56
    c.text((pad, 52), f"TODAY'S PREDICTIONS · {str(d['day_label']).upper()}", _inter(18, "Bold"), GREEN)
    c.text((pad, 82), "HIGHER OR LOWER?", _anton(64), TEXT)
    n = max(1, len(rows))
    gap = 22
    pw = (w - 2 * pad - gap * (n - 1)) / n
    top, ph = 186, h - 186 - 96
    for k, r in enumerate(rows):
        asset = str(r.get("asset") or r.get("mark") or "BTC")
        main, light, tint = art.palette(asset)
        x0 = pad + k * (pw + gap)
        c.rect((x0, top, x0 + pw, top + ph), tuple(int(v * 0.9) for v in tint), r=26, outline=LINE, width=2)
        art.glow(c.img, (x0 + pw / 2) * S, (top + 120) * S, 120 * S, main, 60)
        art.sparkline(c.img, ((x0 + 22) * S, (top + ph - 150) * S, (x0 + pw - 22) * S, (top + ph - 90) * S), r.get("closes") or [], main)
        art.emblem(c.img, asset, (x0 + pw / 2) * S, (top + 118) * S, 72 * S, font_for=lambda px: _inter(px // S, "Bold"))
        label = str(r["name"]).upper()
        c.text((x0 + pw / 2, top + 222), label, c.fit(label, pw - 40, 46, 28), TEXT, anchor="ma")
        c.text((x0 + pw / 2, top + ph - 62), str(r["ref_label"]), _inter(24, "Bold"), light, anchor="ma")
        c.text((x0 + pw / 2, top + ph - 30), str(r["lock_label"]), _inter(17, "SemiBold"), SOFT, anchor="ma")
    c.medal(pad + 16, h - 46, 16)
    c.text((pad + 42, h - 58), "Price Chat Predictions", _inter(18, "Bold"), TEXT)
    c.text((w - pad, h - 50), d["settle_label"], _inter(14, "Medium"), MUTED, anchor="rm")
    return c.png()


def result_card(r: dict[str, Any], w: int = 1280, h: int = 720) -> bytes:
    """A settled call. r: {kind, title, outcome_label, close_label, ref_label, right_share (0..1 or None), players, day_label, settle_label}."""
    c = _C(w, h)
    up = r.get("direction") != "down"
    c.glow(w * 0.82, h * 0.2, 320, GREEN if up else RED, 50)
    pad = 64
    _brand(c, pad, 56, f"Result · {r['day_label']}")
    c.medal(w - pad - 95, 250, 95)
    c.text((pad, 120), r["title"].upper(), c.fit(r["title"].upper(), w - 2 * pad, 52, 30), SOFT)
    big = r["outcome_label"].upper()
    c.text((pad, 190), big, c.fit(big, w - 2 * pad, 190, 90), GREEN if up else RED)
    c.text((pad, 420), r["close_label"], _inter(30, "Bold"), TEXT)
    c.text((pad, 462), r["ref_label"], _inter(24, "Medium"), SOFT)
    if r.get("right_share") is not None:
        share = float(r["right_share"])
        c.text((pad, 528), f"{share:.0%} of {r['players']:,} callers got it right", _inter(26, "SemiBold"), TEXT)
        c.rect((pad, 574, w - pad, 592), LINE, r=9)
        c.rect((pad, 574, pad + (w - 2 * pad) * max(0.02, min(1.0, share)), 592), GREEN, r=9)
    _footer(c, pad, r["settle_label"])
    return c.png()


def share_card(s: dict[str, Any], portrait: bool = True) -> bytes:
    """A member's shareable card. s: {name, level, headline (e.g. "6 of 7"), kicker ("Called it"), sub, dots: [True/False/None...],
    period_label, accuracy_label, streak}. Portrait 1080x1350 (Stories, Telegram) or landscape 1600x900 (X)."""
    w, h = (1080, 1350) if portrait else (1600, 900)
    c = _C(w, h)
    c.glow(w * 0.85, h * 0.05, 520 if portrait else 460, GREEN, 70)
    c.glow(w * 0.1, h * 0.95, 360, GREEN, 26)
    pad = 72
    _brand(c, pad, 72, "Price Chat Predictions")
    c.medal(w - pad - (130 if portrait else 110), (250 if portrait else 210), 130 if portrait else 110)
    y = 190 if portrait else 160
    c.text((pad, y), s["kicker"].upper(), _anton(120 if portrait else 104), TEXT)
    y += 140 if portrait else 120
    c.text((pad, y), s["headline"].upper(), _anton(250 if portrait else 200), GREEN)
    y += 330 if portrait else 256
    c.text((pad, y), s["sub"], _inter(36 if portrait else 32, "SemiBold"), SOFT)
    y += 90 if portrait else 70
    x = pad
    size = 54 if portrait else 46
    for d in s.get("dots", [])[:14]:
        col = GREEN if d is True else ((90, 30, 34) if d is False else LINE)
        c.rect((x, y, x + size, y + size), col, r=12)
        x += size + 14
    stats_y = h - (330 if portrait else 250)
    for i, (v, lab) in enumerate(((s.get("accuracy_label") or "—", "accuracy"), (str(s.get("streak", 0)), "streak"), (s["level"], "Predictor"))):
        bx = pad + i * ((w - 2 * pad) / 3)
        c.text((bx, stats_y), v.upper(), _anton(64 if portrait else 56), TEXT)
        c.text((bx, stats_y + (86 if portrait else 74)), lab.upper(), _inter(20, "Bold"), MUTED)
    c.text((pad, h - 120), s["name"], _inter(34, "Bold"), TEXT)
    c.text((pad, h - 74), s["period_label"], _inter(22, "Medium"), MUTED)
    c.text((w - pad, h - 46), "Free game · XP only · not financial advice", _inter(16, "Medium"), MUTED, anchor="rs")
    return c.png()


def day_label(d: Any) -> str:
    return f"{d:%a} {d:%b} {d.day}"
