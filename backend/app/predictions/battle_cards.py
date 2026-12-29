"""Price Chat Market Battles images (battles.py): the vote card, the community split, the results, the special two-way battle and the
weekly champion. Drawn with Pillow on the Predictions card kit (cards._C, Anton + Inter, near-black, Price Chat green).
Market icons are generic drawn symbols (no logos): a coin with a B mark, ingots, a drop and flame, candles, a chip, a dollar.
`badge` ("PREVIEW" while PREDICTIONS_BATTLES is preview) is drawn top right; live cards carry none.
Every card that shows the US Dollar basket says it is not the DXY index (owner, 2026-12-05)."""

from __future__ import annotations

import math
from typing import Any

from PIL import Image, ImageDraw, ImageFilter

from app.predictions import art
from app.predictions.cards import BG, GREEN, LINE, MUTED, RED, SOFT, SS, TEXT, _anton, _C, _inter

# sector -> (main, light, tint)
COLORS: dict[str, tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]] = {
    "crypto": ((247, 147, 26), (255, 205, 130), (46, 25, 6)),
    "metals": ((232, 184, 74), (255, 232, 160), (40, 30, 9)),
    "energy": ((255, 120, 50), (255, 200, 120), (44, 18, 8)),
    "stocks": ((64, 160, 255), (170, 215, 255), (8, 22, 44)),
    "ai": ((170, 110, 255), (215, 190, 255), (26, 14, 46)),
    "usd": ((0, 229, 143), (150, 255, 210), (4, 34, 22)),
    "btc": ((247, 147, 26), (255, 205, 130), (46, 25, 6)),
    "gold": ((232, 184, 74), (255, 232, 160), (40, 30, 9)),
    "nvda": ((118, 185, 0), (190, 235, 90), (14, 28, 6)),
    "amd": ((230, 60, 60), (255, 150, 150), (40, 10, 10)),
    "oil": ((255, 150, 40), (255, 210, 130), (40, 22, 6)),
    "gas": ((60, 150, 255), (160, 220, 255), (8, 18, 40)),
}
NAMES = {"crypto": "Crypto", "metals": "Precious Metals", "energy": "Energy", "stocks": "S&P 500", "ai": "AI & Tech", "usd": "US Dollar",
         "btc": "Bitcoin", "gold": "Gold", "nvda": "Nvidia", "amd": "AMD", "oil": "Oil", "gas": "Natural Gas"}
ORDER = ("crypto", "metals", "energy", "stocks", "ai", "usd")


def _mix(a: Any, b: Any, t: float) -> tuple[int, int, int]:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))  # type: ignore[return-value]


def _glow(c: _C, cx: float, cy: float, r: float, col: Any, alpha: int) -> None:
    c.glow(cx, cy, r, col, alpha)


# --- icons (drawn at SS scale; cx, cy, r in card pixels) ---------------------------------------------------------------------


def _coin(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float, main: Any, light: Any) -> None:
    S = SS
    X, Y, R = cx * S, cy * S, r * S
    d.ellipse((X - R, Y - R + R * 0.1, X + R, Y + R + R * 0.1), fill=_mix(main, (0, 0, 0), 0.45))  # coin edge
    for i in range(28, 0, -1):
        t = i / 28
        rr = R * t
        d.ellipse((X - rr - R * 0.08 * (1 - t), Y - rr - R * 0.08 * (1 - t), X + rr, Y + rr), fill=_mix(light, main, t))
    d.ellipse((X - R * 0.8, Y - R * 0.8, X + R * 0.8, Y + R * 0.8), outline=_mix(main, (255, 255, 255), 0.45), width=max(2, int(R * 0.035)))
    f = _inter(int(r * 1.15), "Black")
    d.text((X + R * 0.02, Y + R * 0.02), "₿", font=f, fill=(255, 255, 255), anchor="mm")


def _ingot(d: ImageDraw.ImageDraw, bx: float, by: float, bw: float, bh: float, main: Any, light: Any) -> None:
    inset = bw * 0.17
    d.polygon([(bx - bw / 2 + inset, by - bh / 2), (bx + bw / 2 - inset, by - bh / 2), (bx + bw / 2, by + bh / 2), (bx - bw / 2, by + bh / 2)], fill=main)
    d.polygon([(bx - bw / 2 + inset, by - bh / 2), (bx + bw / 2 - inset, by - bh / 2), (bx + bw / 2 - inset * 1.5, by - bh * 0.12),
               (bx - bw / 2 + inset * 1.5, by - bh * 0.12)], fill=light)
    d.polygon([(bx + bw / 2 - inset, by - bh / 2), (bx + bw / 2, by + bh / 2), (bx + bw / 2 - inset * 1.5, by - bh * 0.12)],
              fill=_mix(main, (0, 0, 0), 0.25))
    d.line([(bx - bw / 2, by + bh / 2), (bx + bw / 2, by + bh / 2)], fill=_mix(main, (0, 0, 0), 0.4), width=max(2, int(bh * 0.06)))


def _metals(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float, all_gold: bool = False) -> None:
    S = SS
    X, Y, R = cx * S, cy * S, r * 1.12 * S
    gold, silver = ((232, 184, 74), (255, 232, 160)), ((190, 198, 210), (248, 250, 252))
    if all_gold:
        silver = gold
    bw, bh = R * 1.15, R * 0.5
    _ingot(d, X - bw * 0.52, Y + R * 0.42, bw, bh, *silver)
    _ingot(d, X + bw * 0.52, Y + R * 0.42, bw, bh, *gold)
    _ingot(d, X, Y - R * 0.12, bw, bh, *gold)


def _tear(cx: float, cy: float, r: float, scale: float, dy: float = 0.0, lean: float = 0.0) -> list[tuple[float, float]]:
    pts = []
    for i in range(0, 361, 5):
        t = math.radians(i)
        x = r * 0.78 * scale * math.sin(t) * math.sin(t / 2) ** 0.9
        y = -r * scale * math.cos(t)
        pts.append((cx + x + lean * (1 - (y / (r * scale) + 1) / 2) * r, cy + y * 0.98 + dy))
    return pts


def _energy(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float, only: str | None = None) -> None:
    S = SS
    X, Y, R = cx * S, cy * S, r * S
    if only != "gas":  # the oil drop
        ox, rr = (X - R * 0.32, R * 0.82) if only is None else (X, R * 0.98)
        oy = Y + R * 0.1
        d.polygon(_tear(ox, oy, rr, 1.04), fill=(255, 160, 50))
        d.polygon(_tear(ox, oy, rr, 0.96), fill=(26, 17, 8))
        for i in range(10, 0, -1):
            d.polygon(_tear(ox, oy, rr, 0.96 * i / 10, dy=rr * 0.22 * (1 - i / 10)), fill=_mix((26, 17, 8), (92, 58, 22), 1 - i / 10))
        d.ellipse((ox - rr * 0.42, oy + rr * 0.05, ox - rr * 0.18, oy + rr * 0.45), fill=(255, 220, 160))
    if only != "oil":  # the gas flame
        fx, fr = (X + R * 0.46, R * 0.62) if only is None else (X, R * 0.98)
        fy = Y + R * 0.3 if only is None else Y + R * 0.08
        d.polygon(_tear(fx, fy, fr, 1.0, lean=0.12), fill=(60, 150, 255))
        d.polygon(_tear(fx, fy, fr, 0.66, dy=fr * 0.3, lean=0.06), fill=(140, 205, 255))
        d.polygon(_tear(fx, fy, fr, 0.34, dy=fr * 0.56), fill=(240, 250, 255))


def _candles(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float, main: Any) -> None:
    S = SS
    X, Y, R = cx * S, cy * S, r * S
    seq = [(0.55, 0.30, True), (0.42, 0.24, False), (0.30, 0.34, True), (0.12, 0.30, True)]
    cw = R * 1.7 / len(seq)
    for i, (top, body, up) in enumerate(seq):
        x = X - R * 0.85 + cw * (i + 0.5)
        col = GREEN if up else RED
        yt = Y - R * 0.85 + R * 1.5 * top
        bt, bb = yt + R * 0.12, yt + R * 0.12 + R * (0.35 + body)
        d.line([(x, yt), (x, bb + R * 0.14)], fill=col, width=max(3, int(R * 0.05)))
        d.rounded_rectangle((x - cw * 0.3, bt, x + cw * 0.3, bb), radius=cw * 0.08, fill=col)
    pts = [(X - R * 0.95, Y + R * 0.75), (X - R * 0.35, Y + R * 0.35), (X + R * 0.05, Y + R * 0.5), (X + R * 0.95, Y - R * 0.6)]
    d.line(pts, fill=(255, 255, 255), width=max(3, int(R * 0.06)), joint="curve")
    d.polygon([(X + R * 0.95, Y - R * 0.6), (X + R * 0.62, Y - R * 0.6), (X + R * 0.95, Y - R * 0.27)], fill=(255, 255, 255))


def _chip(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float, main: Any, light: Any, word: str = "AI") -> None:
    S = SS
    X, Y, R = cx * S, cy * S, r * S
    body = R * 0.66
    pin_w, pin_l = R * 0.09, R * 0.26
    for k in range(4):
        off = -body * 0.66 + k * body * 0.44
        for (x0, y0, x1, y1) in ((X + off - pin_w / 2, Y - body - pin_l, X + off + pin_w / 2, Y - body),
                                 (X + off - pin_w / 2, Y + body, X + off + pin_w / 2, Y + body + pin_l),
                                 (X - body - pin_l, Y + off - pin_w / 2, X - body, Y + off + pin_w / 2),
                                 (X + body, Y + off - pin_w / 2, X + body + pin_l, Y + off + pin_w / 2)):
            d.rounded_rectangle((x0, y0, x1, y1), radius=pin_w * 0.4, fill=light)
    d.rounded_rectangle((X - body, Y - body, X + body, Y + body), radius=R * 0.16, fill=main)
    d.rounded_rectangle((X - body * 0.7, Y - body * 0.7, X + body * 0.7, Y + body * 0.7), radius=R * 0.1, fill=_mix(main, (10, 5, 25), 0.55),
                        outline=light, width=max(2, int(R * 0.03)))
    f = _anton(int(r * (0.62 if len(word) <= 2 else 0.42)))
    d.text((X, Y + R * 0.02), word, font=f, fill=(255, 255, 255), anchor="mm")


def _dollar(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float, main: Any, light: Any) -> None:
    S = SS
    X, Y, R = cx * S, cy * S, r * S
    d.ellipse((X - R, Y - R + R * 0.1, X + R, Y + R + R * 0.1), fill=_mix(main, (0, 0, 0), 0.5))
    for i in range(28, 0, -1):
        t = i / 28
        rr = R * t
        d.ellipse((X - rr - R * 0.08 * (1 - t), Y - rr - R * 0.08 * (1 - t), X + rr, Y + rr), fill=_mix(light, _mix(main, (0, 60, 40), 0.25), t))
    d.ellipse((X - R * 0.8, Y - R * 0.8, X + R * 0.8, Y + R * 0.8), outline=(220, 255, 240), width=max(2, int(R * 0.035)))
    d.text((X, Y + R * 0.03), "$", font=_anton(int(r * 1.15)), fill=(4, 40, 26), anchor="mm")


def icon(c: _C, key: str, cx: float, cy: float, r: float) -> None:
    main, light, _ = COLORS[key]
    d = c.d
    if key in ("crypto", "btc"):
        _coin(d, cx, cy, r, main, light)
    elif key in ("metals", "gold"):
        _metals(d, cx, cy, r, all_gold=key == "gold")
    elif key == "energy":
        _energy(d, cx, cy, r)
    elif key == "oil":
        _energy(d, cx, cy, r, only="oil")
    elif key == "gas":
        _energy(d, cx, cy, r, only="gas")
    elif key == "stocks":
        _candles(d, cx, cy, r, main)
    elif key == "ai":
        _chip(d, cx, cy, r, main, light)
    elif key in ("nvda", "amd"):
        _chip(d, cx, cy, r, main, light, word=NAMES[key].upper()[:4] if key == "amd" else "NVDA")
    elif key == "usd":
        _dollar(d, cx, cy, r, main, light)


# --- shared frame ------------------------------------------------------------------------------------------------------------


USD_LINE = "US Dollar = 50% vs euro + 50% vs yen · not the DXY index"


def _frame(w: int, h: int, badge: str | None) -> _C:
    c = _C(w, h)
    d = c.d
    for y in range(0, h * SS, 4):  # a faint top-to-bottom lift
        t = y / (h * SS)
        d.rectangle((0, y, w * SS, y + 4), fill=_mix((10, 18, 14), BG, min(1.0, t * 1.3)))
    c.glow(w * 0.5, -80, 420, GREEN, 38)
    if badge:
        bw = max(122, c.tw(badge, _inter(16, "Black")) + 40)
        c.rect((w - 30 - bw, 26, w - 30, 58), (60, 20, 22), r=16)
        c.text((w - 30 - bw / 2, 42), badge, _inter(16, "Black"), (255, 150, 150), anchor="mm")
    return c


def _brandline(c: _C, y: float, right: str) -> None:
    pad = 48
    c.medal(pad + 14, y, 14)
    c.text((pad + 38, y), "Price Chat Market Battles", _inter(17, "Bold"), SOFT, anchor="lm")
    c.text((c.w - pad, y), right, _inter(16, "SemiBold"), MUTED, anchor="rm")


def _tile(c: _C, key: str, box: tuple[float, float, float, float], highlight: bool = False) -> None:
    x0, y0, x1, y1 = box
    main, light, tint = COLORS[key]
    c.rect(box, _mix(tint, BG, 0.15), r=28, outline=main if highlight else _mix(main, BG, 0.62), width=3 if highlight else 2)
    c.glow((x0 + x1) / 2, y0 + (y1 - y0) * 0.42, (x1 - x0) * 0.36, main, 60 if highlight else 42)


# --- cards -------------------------------------------------------------------------------------------------------------------


def vote_card(day_label: str, closes_label: str, badge: str | None = None, weekend: bool = False, w: int = 1280, h: int = 960) -> bytes:
    """Six markets, big icons, a number on each matching the button. No prices, no charts, no split (hidden until voting closes)."""
    c = _frame(w, h, badge)
    c.text((w / 2, 46), f"{'WEEKEND' if weekend else 'DAILY'} BATTLE · {day_label.upper()}", _inter(18, "Bold"), GREEN, anchor="ma")
    c.text((w / 2, 80), "WHICH MARKET WINS", _anton(66), TEXT, anchor="ma")
    c.text((w / 2, 160), "THE WEEKEND?" if weekend else "THE NEXT SESSION?", _anton(66), TEXT, anchor="ma")
    pad, gap, top = 48, 22, 268
    tw = (w - 2 * pad - 2 * gap) / 3
    th = (h - top - 96 - gap) / 2
    for i, key in enumerate(ORDER):
        col, row = i % 3, i // 3
        x0, y0 = pad + col * (tw + gap), top + row * (th + gap)
        _tile(c, key, (x0, y0, x0 + tw, y0 + th))
        icon(c, key, x0 + tw / 2, y0 + th * 0.42, min(tw, th) * 0.27)
        c.text((x0 + tw / 2, y0 + th - 34), NAMES[key].upper(), c.fit(NAMES[key].upper(), tw - 40, 34, 22), TEXT, anchor="ms")
        c.d.ellipse(((x0 + 18) * SS, (y0 + 18) * SS, (x0 + 52) * SS, (y0 + 52) * SS), fill=_mix(COLORS[key][0], BG, 0.35))
        c.text((x0 + 35, y0 + 35), str(i + 1), _inter(18, "Black"), (255, 255, 255), anchor="mm")
    c.text((w / 2, h - 82), USD_LINE + " · close to close, Hyperliquid prices", _inter(15, "SemiBold"), MUTED, anchor="ma")
    _brandline(c, h - 40, f"Voting closes {closes_label} · free · XP only")
    return c.png()


def split_card(day_label: str, split: dict[str, float], players: int, badge: str | None = None, results_label: str = "results after the next close",
               kind: str = "DAILY", w: int = 1280, h: int = 960) -> bytes:
    """After voting closes: the community's split, biggest first. Still no prices."""
    c = _frame(w, h, badge)
    c.text((w / 2, 46), f"{kind} BATTLE · {day_label.upper()} · VOTING CLOSED", _inter(18, "Bold"), GREEN, anchor="ma")
    c.text((w / 2, 80), "THE COMMUNITY PICKED", _anton(66), TEXT, anchor="ma")
    c.text((w / 2, 166), f"{players:,} player{'s' if players != 1 else ''} · {results_label}", _inter(26, "SemiBold"), SOFT, anchor="ma")
    keys = [k for k in split if k in COLORS] or list(ORDER)
    rows = sorted(keys, key=lambda k: -split.get(k, 0))
    pad, top = 64, 236
    rh = (h - top - 100) / max(len(rows), 4)
    top_share = max(split.values()) if split else 1
    for i, key in enumerate(rows):
        y = top + i * rh
        main, light, tint = COLORS[key]
        lead = i == 0
        c.rect((pad, y + 6, w - pad, y + rh - 6), _mix(tint, BG, 0.25 if lead else 0.55), r=22,
               outline=main if lead else None, width=2 if lead else 0)
        icon(c, key, pad + 54, y + rh / 2, rh * 0.3)
        c.text((pad + 104, y + rh / 2), NAMES[key].upper(), _anton(34), TEXT, anchor="lm")
        bx0, bx1 = pad + 450, w - pad - 150
        c.rect((bx0, y + rh / 2 - 10, bx1, y + rh / 2 + 10), _mix(main, BG, 0.8), r=10)
        share = split.get(key, 0)
        c.rect((bx0, y + rh / 2 - 10, bx0 + max(20, (bx1 - bx0) * share / (top_share or 1)), y + rh / 2 + 10), main, r=10)
        c.text((w - pad - 28, y + rh / 2), f"{share:.0%}", _anton(44), light if lead else TEXT, anchor="rm")
    if "usd" in rows:
        c.text((w / 2, h - 82), USD_LINE, _inter(15, "SemiBold"), MUTED, anchor="ma")
    _brandline(c, h - 40, "Free game · XP only · not financial advice")
    return c.png()


def results_card(day_label: str, window_label: str, returns: dict[str, float], players: int, right: int, xp: int,
                 void: dict[str, str] | None = None, badge: str | None = None, keys: list[str] | None = None,
                 winners: list[str] | None = None, w: int = 1280, h: int = 960) -> bytes:
    """Every market ranked by its actual % return over the identical window, the winner(s), how many called it, the XP."""
    void = void or {}
    keys = keys or list(ORDER)
    c = _frame(w, h, badge)
    ranking = sorted([k for k in keys if k not in void], key=lambda k: -returns[k]) + [k for k in keys if k in void]
    win = ranking[0]
    tied = [k for k in (winners or [win]) if k != win]
    main, light, tint = COLORS[win]
    # left: the winner panel
    lx0, lx1, top, bot = 48, 470, 48, h - 92
    c.rect((lx0, top, lx1, bot), _mix(tint, BG, 0.05), r=32, outline=main, width=3)
    c.glow((lx0 + lx1) / 2, top + 250, 200, main, 80)
    c.text(((lx0 + lx1) / 2, top + 34), f"RESULTS · {day_label.upper()}", _inter(17, "Bold"), light, anchor="ma")
    icon(c, win, (lx0 + lx1) / 2, top + 250, 120)
    c.text(((lx0 + lx1) / 2, top + 420), NAMES[win].upper(), c.fit(NAMES[win].upper(), lx1 - lx0 - 50, 60, 30), TEXT, anchor="ma")
    c.text(((lx0 + lx1) / 2, top + 492), ("TIES FOR FIRST WITH " + " + ".join(NAMES[k].upper() for k in tied)) if tied else "WINS THE BATTLE",
           _inter(24 if not tied else 17, "Black"), light, anchor="ma")
    c.text(((lx0 + lx1) / 2, top + 532), f"{returns[win]:+.2f}%", _anton(74), GREEN if returns[win] >= 0 else RED, anchor="ma")
    sy = bot - 150
    c.d.line(((lx0 + 30) * SS, sy * SS, (lx1 - 30) * SS, sy * SS), fill=_mix(main, BG, 0.5), width=2 * SS)
    for j, (v, lab) in enumerate(((f"{right:,}", "called it"), (f"{right / players:.0%}" if players else "—", "of players"), (f"+{xp}", "XP to each"))):
        cx = lx0 + (lx1 - lx0) * (j + 0.5) / 3
        c.text((cx, sy + 30), v, _anton(44), TEXT, anchor="ma")
        c.text((cx, sy + 96), lab.upper(), _inter(14, "Bold"), MUTED, anchor="ma")
    # right: the ranking
    rx0, rx1 = 500, w - 48
    c.text((rx0 + 6, top + 6), "EVERY MARKET, RANKED", _anton(40), TEXT)
    c.text((rx0 + 6, top + 62), window_label, _inter(17, "SemiBold"), MUTED)
    rt = top + 108
    rh = (bot - rt) / max(len(ranking), 4)
    span = max([abs(returns[k]) for k in returns] + [0.5])
    zero = rx0 + (rx1 - rx0) * 0.66
    half = (rx1 - 120 - zero) * 0.95
    for i, key in enumerate(ranking):
        y = rt + i * rh
        km, kl, kt = COLORS[key]
        c.rect((rx0, y + 5, rx1, y + rh - 5), _mix(kt, BG, 0.2 if i == 0 else 0.6), r=20, outline=km if i == 0 else None, width=2 if i == 0 else 0)
        c.text((rx0 + 30, y + rh / 2), str(i + 1), _anton(34), kl if i == 0 else MUTED, anchor="mm")
        icon(c, key, rx0 + 86, y + rh / 2, rh * 0.28)
        c.text((rx0 + 130, y + rh / 2), NAMES[key].upper(), _anton(28), TEXT, anchor="lm")
        if key in void:
            c.text((rx1 - 24, y + rh / 2), "VOID", _anton(30), MUTED, anchor="rm")
            continue
        v = returns[key]
        bl = (half * 0.55) * abs(v) / span
        col = GREEN if v >= 0 else RED
        c.d.line((zero * SS, (y + 16) * SS, zero * SS, (y + rh - 16) * SS), fill=LINE, width=2 * SS)
        if v >= 0:
            c.rect((zero, y + rh / 2 - 8, zero + max(6, bl), y + rh / 2 + 8), col, r=8)
        else:
            c.rect((zero - max(6, bl), y + rh / 2 - 8, zero, y + rh / 2 + 8), col, r=8)
        c.text((rx1 - 24, y + rh / 2), f"{v:+.2f}%", _anton(32), col, anchor="rm")
    if "usd" in keys:
        c.text((w / 2, h - 82), USD_LINE, _inter(15, "SemiBold"), MUTED, anchor="ma")
    _brandline(c, h - 40, "Settled on Hyperliquid perpetual prices · free game, XP only")
    return c.png()


def champion_card(week_label: str, champions: list[str], right: int, battles: int, standings: list[tuple[str, int, int]],
                  badge: str | None = None, w: int = 1280, h: int = 720) -> bytes:
    """The weekly champion(s): most right picks over the Monday-Friday battles, and the top of the table (name, right, played)."""
    c = _frame(w, h, badge)
    gold, light = (245, 197, 66), (255, 232, 160)
    c.glow(w * 0.28, h * 0.5, 300, gold, 70)
    c.text((w / 2, 44), f"WEEKLY CHAMPION · {week_label.upper()}", _inter(18, "Bold"), GREEN, anchor="ma")
    lx0, lx1, top, bot = 48, 600, 92, h - 84
    c.rect((lx0, top, lx1, bot), _mix((40, 30, 9), BG, 0.1), r=32, outline=gold, width=3)
    cx = (lx0 + lx1) / 2
    d = c.d  # a simple trophy: cup, handles, stem, base
    S = SS
    X, Y = cx * S, (top + 150) * S
    d.ellipse((X - 120 * S, Y - 70 * S, X - 30 * S, Y + 10 * S), outline=gold, width=10 * S)
    d.ellipse((X + 30 * S, Y - 70 * S, X + 120 * S, Y + 10 * S), outline=gold, width=10 * S)
    d.pieslice((X - 80 * S, Y - 150 * S, X + 80 * S, Y + 50 * S), 0, 180, fill=gold)
    d.rectangle((X - 80 * S, Y - 90 * S, X + 80 * S, Y - 50 * S), fill=gold)
    d.rectangle((X - 14 * S, Y + 48 * S, X + 14 * S, Y + 92 * S), fill=_mix(gold, (0, 0, 0), 0.2))
    d.rounded_rectangle((X - 70 * S, Y + 90 * S, X + 70 * S, Y + 118 * S), radius=8 * S, fill=light)
    names = " · ".join(champions[:3]) + (f" +{len(champions) - 3}" if len(champions) > 3 else "") if champions else "No champion"
    c.text((cx, top + 300), names, c.fit(names, lx1 - lx0 - 60, 58, 28), TEXT, anchor="ma")
    c.text((cx, top + 380), f"{right} OF {battles} RIGHT" + (" · CO-CHAMPIONS" if len(champions) > 1 else ""), _inter(24, "Black"), light, anchor="ma")
    rx0, rx1 = 640, w - 48
    c.text((rx0, top), "THE WEEK'S TABLE", _anton(40), TEXT)
    rh = (bot - top - 70) / 5
    for i, (name, r, played) in enumerate(standings[:5]):
        y = top + 70 + i * rh
        c.rect((rx0, y + 5, rx1, y + rh - 5), _mix((40, 30, 9), BG, 0.2 if i == 0 else 0.7), r=18, outline=gold if i == 0 else None, width=2 if i == 0 else 0)
        c.text((rx0 + 30, y + rh / 2), str(i + 1), _anton(30), light if i == 0 else MUTED, anchor="mm")
        c.text((rx0 + 62, y + rh / 2), name, c.fit(name, rx1 - rx0 - 230, 30, 18), TEXT, anchor="lm")
        c.text((rx1 - 24, y + rh / 2), f"{r} / {played}", _anton(30), GREEN, anchor="rm")
    _brandline(c, h - 40, "Most right picks, Mon-Fri battles · free game, XP only")
    return c.png()


def special_card(a: str, b: str, day_label: str, closes_label: str, badge: str | None = None, weekend: bool = False,
                 w: int = 1280, h: int = 720) -> bytes:
    """A two-way special battle: two big icons and VS."""
    c = _frame(w, h, badge)
    am, al, at = COLORS[a]
    bm, bl, bt = COLORS[b]
    c.glow(w * 0.25, h * 0.5, 300, am, 70)
    c.glow(w * 0.75, h * 0.5, 300, bm, 70)
    c.text((w / 2, 44), f"SPECIAL BATTLE · {day_label.upper()}", _inter(18, "Bold"), GREEN, anchor="ma")
    title = f"{NAMES[a].upper()} VS {NAMES[b].upper()}"
    c.text((w / 2, 76), title, c.fit(title, w - 120, 84, 48), TEXT, anchor="ma")
    c.text((w / 2, 184), "Which does better over the weekend?" if weekend else "Which does better over the next session?", _inter(30, "SemiBold"), SOFT, anchor="ma")
    for key, cx, n in ((a, w * 0.25, 1), (b, w * 0.75, 2)):
        icon(c, key, cx, 400, 120)
        c.text((cx, 560), NAMES[key].upper(), _anton(48), TEXT, anchor="ma")
    c.d.ellipse(((w / 2 - 62) * SS, (400 - 62) * SS, (w / 2 + 62) * SS, (400 + 62) * SS), fill=BG, outline=GREEN, width=4 * SS)
    c.text((w / 2, 402), "VS", _anton(64), GREEN, anchor="mm")
    _brandline(c, h - 40, f"Voting closes {closes_label} · free · XP only")
    return c.png()


def telegram_mock(card_png: bytes, caption: list[str], buttons: list[list[str]], w: int = 900) -> bytes:
    """A mock of the group message: the card, the caption, the inline buttons (for the owner's preview only)."""
    import io

    card = Image.open(io.BytesIO(card_png)).convert("RGB")
    cw = w - 120
    card = card.resize((cw, int(card.height * cw / card.width)), Image.LANCZOS)
    line_h, btn_h = 34, 58
    h = 60 + card.height + 24 + len(caption) * line_h + 30 + len(buttons) * (btn_h + 8) + 50
    img = Image.new("RGB", (w, h), (14, 22, 33))
    d = ImageDraw.Draw(img)
    x0 = 40
    d.rounded_rectangle((x0, 30, x0 + cw + 40, 30 + card.height + 24 + len(caption) * line_h + 40), radius=18, fill=(24, 37, 51))
    img.paste(card, (x0 + 20, 44))
    d = ImageDraw.Draw(img)
    y = 44 + card.height + 18
    for i, s in enumerate(caption):
        bold = i == 0
        f = _font(24 if bold else 21, "Bold" if bold else "Regular")
        d.text((x0 + 20, y), s, font=f, fill=(255, 255, 255) if bold else (215, 225, 235))
        y += line_h
    y += 30
    for row in buttons:
        n = len(row)
        bw = (cw + 40 - 8 * (n - 1)) / n
        for j, label in enumerate(row):
            bx = x0 + j * (bw + 8)
            d.rounded_rectangle((bx, y, bx + bw, y + btn_h), radius=12, fill=(43, 82, 120))
            d.text((bx + bw / 2, y + btn_h / 2), label, font=_font(21, "SemiBold"), fill=(255, 255, 255), anchor="mm")
        y += btn_h + 8
    return _png(img)


def _font(px: int, weight: str):
    from PIL import ImageFont

    from app.predictions.cards import ASSETS

    f = ImageFont.truetype(str(ASSETS / "Inter-Variable.ttf"), px)
    f.set_variation_by_name(weight)
    return f


def _png(img: Image.Image) -> bytes:
    import io

    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
