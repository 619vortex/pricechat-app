"""/ta <coin>: a basic technical analysis, 4H by default. One clean chart and a few lines of plain text.

What it is: a description of the chart. Trend (EMA 20/50/200), market structure (swing highs and lows), the nearest support
and resistance (clustered swing levels), trendlines through real swing points, RSI, MACD and volume. Every number is computed
from the market's real candles (closed candles only); the levels and lines on the picture are the same ones in the text.

What it is not: a trade. No entry, stop, target, leverage, size or "buy"/"sell" words ever appear (owner, 2026-12-01: "no
entries/loss, just simple TA"). /signal is the trade analysis. Few emojis: one marker in the title, none in the body."""

from __future__ import annotations

import io
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from app import price_axis
from app.tradingos import indicators as ind
from app.tradingos.market import Candle, MarketError, fmt_price

DEFAULT_TF = "4h"
SHOW = 120  # candles drawn (20 days of 4H)
WARM = 210  # extra candles first, so EMA 200 is settled at the left edge
PIVOT_K = 3  # a swing high/low is the extreme of 3 candles either side
MIN_CANDLES = 60
USAGE = "Usage: /ta BTC · /ta $SOL · /ta ETH 1d (4H by default)"


@dataclass
class Pivot:
    i: int  # index in the closed candles
    price: float
    high: bool


@dataclass
class Level:
    price: float
    touches: int
    support: bool


@dataclass
class Trendline:
    a: Pivot
    b: Pivot
    slope: float  # price per candle
    touches: int
    support: bool  # rising line under price (from swing lows) / falling line over price (from swing highs)
    broken: bool  # the last closes are on the wrong side of it

    def at(self, i: float) -> float:
        return self.a.price + self.slope * (i - self.a.i)


@dataclass
class TA:
    tf: str
    price: float
    change_24h: float | None
    trend: str  # up | down | sideways
    ema: dict[int, float]
    structure: str  # plain words
    pivots: list[Pivot]
    supports: list[Level]
    resistances: list[Level]
    lines: list[Trendline]
    rsi: float | None
    macd: tuple[float, float, float] | None
    macd_prev: tuple[float, float, float] | None
    volume_ratio: float | None  # last 5 candles vs the 20 before them
    atr: float | None
    range_hi: float
    range_lo: float
    last: int = 0  # index of the last closed candle (trendlines are measured in candle indices)
    summary: str = ""


# ---------------------------------------------------------------- analysis (pure; tested on synthetic candles)

def find_pivots(c: list[Candle], k: int = PIVOT_K) -> list[Pivot]:
    out: list[Pivot] = []
    for i in range(k, len(c) - k):
        win = c[i - k:i + k + 1]
        if c[i].h == max(x.h for x in win) and all(x.h < c[i].h for x in c[i + 1:i + k + 1]):
            out.append(Pivot(i, c[i].h, True))
        if c[i].l == min(x.l for x in win) and all(x.l > c[i].l for x in c[i + 1:i + k + 1]):
            out.append(Pivot(i, c[i].l, False))
    return out


def structure_words(piv: list[Pivot], tol: float) -> str:
    """The last two swing highs and lows in words: higher highs and higher lows, lower highs and lower lows, or mixed."""
    hs = [p.price for p in piv if p.high][-2:]
    ls = [p.price for p in piv if not p.high][-2:]
    if len(hs) < 2 or len(ls) < 2:
        return "not enough swings yet"

    def way(a: float, b: float) -> int:
        return 0 if abs(b - a) <= tol else (1 if b > a else -1)

    h, lo = way(*hs), way(*ls)
    if h > 0 and lo > 0:
        return "higher highs and higher lows"
    if h < 0 and lo < 0:
        return "lower highs and lower lows"
    if h <= 0 and lo >= 0 and (h, lo) != (0, 0):
        return "lower highs and higher lows (tightening)"
    if h >= 0 and lo <= 0 and (h, lo) != (0, 0):
        return "higher highs and lower lows (widening swings)"
    return "flat swings (ranging)"


def cluster_levels(piv: list[Pivot], price: float, atr: float, n: int = 2) -> tuple[list[Level], list[Level]]:
    """Swing prices within half an ATR merge into one level (the average); the levels nearest the price on each side, with
    at least 1 ATR between two shown on the same side. A level must sit clear of the price (0.2 ATR) to count."""
    groups: list[list[float]] = []
    for p in sorted(piv, key=lambda p: p.price):
        if groups and p.price - groups[-1][-1] <= 0.5 * atr:
            groups[-1].append(p.price)
        else:
            groups.append([p.price])
    levels = [(sum(g) / len(g), len(g)) for g in groups]
    sup = sorted([lv for lv in levels if lv[0] < price - 0.2 * atr], key=lambda lv: price - lv[0])
    res = sorted([lv for lv in levels if lv[0] > price + 0.2 * atr], key=lambda lv: lv[0] - price)

    def pick(rows: list[tuple[float, int]], support: bool) -> list[Level]:
        out: list[Level] = []
        for px_, t in rows:
            if all(abs(px_ - o.price) >= atr for o in out):
                out.append(Level(px_, t, support))
            if len(out) == n:
                break
        return out

    return pick(sup, True), pick(res, False)


def find_trendlines(c: list[Candle], piv: list[Pivot], atr: float, since: int, recent: int = 4) -> list[Trendline]:
    """At most one rising support line (through two swing lows) and one falling resistance line (two swing highs). A line must
    span 10+ candles, no close between its first point and `recent` candles ago may sit beyond it by more than 0.3 ATR, and
    it must still be near the price (within 4 ATR now). Most touches wins, then the longest. `broken`: the last close is past
    it by more than 0.3 ATR."""
    last = len(c) - 1
    tol = 0.3 * atr
    out: list[Trendline] = []
    for support in (True, False):
        pts = [p for p in piv if p.high != support and p.i >= since]
        best: Trendline | None = None
        for ai, a in enumerate(pts):
            for b in pts[ai + 1:]:
                if b.i - a.i < 10:
                    continue
                slope = (b.price - a.price) / (b.i - a.i)
                if (support and slope <= 0) or (not support and slope >= 0):
                    continue
                line = Trendline(a, b, slope, 0, support, False)
                upto = max(b.i, last - recent)
                if support and any(c[i].c < line.at(i) - tol for i in range(a.i, upto + 1)):
                    continue
                if not support and any(c[i].c > line.at(i) + tol for i in range(a.i, upto + 1)):
                    continue
                if abs(line.at(last) - c[-1].c) > 4 * atr:
                    continue
                line.touches = sum(1 for p in pts if p.i >= a.i and abs(p.price - line.at(p.i)) <= tol)
                line.broken = (c[-1].c < line.at(last) - tol) if support else (c[-1].c > line.at(last) + tol)
                if best is None or (line.touches, b.i - a.i) > (best.touches, best.b.i - best.a.i):
                    best = line
        if best is not None:
            out.append(best)
    return out


def analyze(candles: list[Candle], tf: str, change_24h: float | None = None, show: int = SHOW, live: float | None = None) -> TA:
    """`candles`: closed candles, oldest first (signals.closed); `live`: the price now (default: the last close). The
    indicators use closed candles only; the levels are placed around the live price. Raises MarketError when there are too few."""
    c = candles
    if len(c) < MIN_CANDLES:
        raise MarketError(f"Not enough {tf} history for a technical analysis yet ({len(c)} candles).")
    closes, highs, lows = [x.c for x in c], [x.h for x in c], [x.l for x in c]
    price = live or closes[-1]
    atr = ind.atr(highs, lows, closes) or price * 0.01
    emas = {p: ind.ema(closes, p)[-1] for p in (20, 50, 200) if len(closes) >= p}
    e20, e50, e200 = emas.get(20), emas.get(50), emas.get(200)
    e50s = ind.ema(closes, 50)
    rising = len(e50s) > 6 and e50s[-1] > e50s[-6]
    falling = len(e50s) > 6 and e50s[-1] < e50s[-6]
    if e20 and e50 and price > e50 and e20 > e50 and rising:
        trend = "up"
    elif e20 and e50 and price < e50 and e20 < e50 and falling:
        trend = "down"
    else:
        trend = "sideways"
    since = max(0, len(c) - show)
    piv = [p for p in find_pivots(c) if p.i >= since]
    sup, res = cluster_levels(piv, price, atr)
    vis = c[since:]
    vols = [x.v for x in c]
    vr = (sum(vols[-5:]) / 5) / (sum(vols[-25:-5]) / 20) if len(vols) >= 25 and sum(vols[-25:-5]) > 0 else None
    t = TA(tf=tf, price=price, change_24h=change_24h, trend=trend, ema=emas, structure=structure_words(piv, 0.25 * atr),
           pivots=piv, supports=sup, resistances=res, lines=find_trendlines(c, piv, atr, since), rsi=ind.rsi(closes),
           macd=ind.macd(closes), macd_prev=ind.macd(closes[:-1]), volume_ratio=vr, atr=atr,
           range_hi=max(x.h for x in vis), range_lo=min(x.l for x in vis), last=len(c) - 1)
    t.summary = summary(t)
    return t


# ---------------------------------------------------------------- words

def p(v: float) -> str:
    from app.tradingos.signalcard import px

    return px(v)


def ema_words(t: TA) -> str:
    above = [str(k) for k, v in sorted(t.ema.items()) if t.price > v]
    below = [str(k) for k, v in sorted(t.ema.items()) if t.price <= v]
    if not below:
        return f"above the {', '.join(above[:-1])} and {above[-1]} EMAs" if len(above) > 1 else f"above the {above[0]} EMA"
    if not above:
        return f"below the {', '.join(below[:-1])} and {below[-1]} EMAs" if len(below) > 1 else f"below the {below[0]} EMA"
    return f"above the {'/'.join(above)} EMA, below the {'/'.join(below)}"


def rsi_words(r: float | None) -> str:
    if r is None:
        return "RSI n/a"
    zone = ("overbought" if r >= 70 else "oversold" if r <= 30 else "strong" if r >= 60 else "weak" if r <= 40 else "neutral")
    return f"RSI {r:.0f} ({zone})"


def macd_words(m: tuple[float, float, float] | None, prev: tuple[float, float, float] | None) -> str:
    if not m:
        return "MACD n/a"
    h, ph = m[2], (prev[2] if prev else m[2])
    if ph <= 0 < h:
        return "MACD just crossed up"
    if ph >= 0 > h:
        return "MACD just crossed down"
    side = "above signal" if h > 0 else "below signal"
    if h > 0:
        mo = "momentum building" if h > ph else "momentum fading"
    else:
        mo = "selling easing" if h > ph else "selling building"
    return f"MACD {side}, {mo}"


def volume_words(r: float | None) -> str:
    if r is None:
        return "n/a"
    if r >= 1.3:
        return f"above average ({r:.1f}x the prior 20 candles)"
    if r <= 0.75:
        return "below average, a quiet market"
    return "about average"


def summary(t: TA) -> str:
    """One plain sentence: where the price is in its picture. Description, never advice."""
    near = 0.6 * (t.atr or 0)
    res = t.resistances[0].price if t.resistances else None
    sup = t.supports[0].price if t.supports else None
    broken = next((ln for ln in t.lines if ln.broken), None)
    if broken is not None:
        return (f"Price has slipped under its rising trendline; {p(sup)} is the next support in view." if broken.support and sup else
                f"Price has pushed through its falling trendline; {p(res)} is the next resistance in view." if not broken.support and res else
                "Price has broken its trendline.")
    if res and res - t.price <= near:
        return f"{'Uptrend' if t.trend == 'up' else 'Price'} testing resistance at {p(res)}."
    if sup and t.price - sup <= near:
        return f"{'Downtrend' if t.trend == 'down' else 'Price'} sitting on support at {p(sup)}."
    if t.trend == "up":
        return f"Uptrend intact while price holds above {p(sup)}." if sup else "Uptrend intact."
    if t.trend == "down":
        return f"Downtrend intact while price stays under {p(res)}." if res else "Downtrend intact."
    if sup and res:
        return f"No clear trend: ranging between {p(sup)} and {p(res)}."
    return "No clear trend on this timeframe."


def line_state(t: TA, ln: Trendline) -> str:
    """broken / being tested (price within 0.3 ATR of it) / holding."""
    if ln.broken:
        return "broken"
    return "being tested" if abs(t.price - ln.at(t.last)) <= 0.3 * (t.atr or 0) else "holding"


BULL_PATTERNS = {"bullish engulfing", "hammer", "morning star", "three white soldiers", "piercing line", "bullish harami"}
BEAR_PATTERNS = {"bearish engulfing", "shooting star", "evening star", "three black crows", "dark cloud cover", "bearish harami"}


def verdict(t: TA, tl: dict[str, Any] | None = None) -> tuple[str, list[str]]:
    """(the read, its reasons in a few words). One point per indicator, two for the trend:
    trend (price against its EMAs), RSI, MACD against its signal, who is stronger (ADX's +DI/-DI, only when ADX >= 20), the last candle.
    4+ looks bullish, 2-3 leans bullish, -1..1 mixed, and the same below zero."""
    score, why = 0, []
    if t.trend == "up":
        score, why = score + 2, why + ["uptrend"]
    elif t.trend == "down":
        score, why = score - 2, why + ["downtrend"]
    if t.rsi is not None:
        if t.rsi >= 70:
            why.append(f"RSI {t.rsi:.0f}, overheated")
        elif t.rsi <= 30:
            why.append(f"RSI {t.rsi:.0f}, oversold")
        if t.rsi >= 55:
            score += 1
        elif t.rsi <= 45:
            score -= 1
    if t.macd:
        score += 1 if t.macd[2] > 0 else -1
    if tl and tl.get("adx") is not None and tl["adx"] >= 20:
        buyers = tl["plus_di"] > tl["minus_di"]
        score += 1 if buyers else -1
        why.append("buyers stronger" if buyers else "sellers stronger")
    for pat in (tl or {}).get("patterns") or []:
        if pat in BULL_PATTERNS:
            score, why = score + 1, why + [pat]
        elif pat in BEAR_PATTERNS:
            score, why = score - 1, why + [pat]
    word = ("🟢 Looks bullish" if score >= 4 else "🟢 Leans bullish" if score >= 2 else "🔴 Looks bearish" if score <= -4
            else "🔴 Leans bearish" if score <= -2 else "⚪ Mixed, no clear side")
    return word, why[:3]


def caption(listing: Any, t: TA, tl: dict[str, Any] | None = None) -> str:
    """Telegram HTML, five short lines (owner, 2026-12-22: "a very basic text, support, resistance and an opinion ... no bullshit"):
    the price, the read with its reasons, resistance, support."""
    from app.tradingos.bot import esc
    from app.tradingos.readout import tf_label

    chg = f" · {t.change_24h:+.1f}% 24h" if t.change_24h is not None else ""
    word, why = verdict(t, tl)
    lines = [f"📊 <b>{esc(listing.tag)}</b> · {tf_label(t.tf)} technical analysis", f"<b>{p(t.price)}</b>{chg}", "",
             f"<b>{word}</b>" + (f": {esc(', '.join(why))}" if why else ""),
             "<b>Resistance:</b> " + (" · ".join(p(lv.price) for lv in t.resistances[:2]) if t.resistances else "none above in view"),
             "<b>Support:</b> " + (" · ".join(p(lv.price) for lv in t.supports[:2]) if t.supports else "none below in view"),
             f"<i>{esc(listing.label)} · {datetime.now(timezone.utc):%H:%M} UTC · not financial advice</i>"]
    return "\n".join(lines)


# ---------------------------------------------------------------- the chart (drawn at 2x, then scaled down: smooth lines)

S = 2
W, PRICE_H, RSI_H, TOP, FOOT, PAD_L, PAD_R = 1280, 600, 150, 104, 52, 24, 128
BG, GRID, TEXT, MUTED = (10, 13, 18), (28, 33, 41), (236, 239, 244), (128, 136, 150)
UP, DOWN = (38, 208, 140), (240, 84, 96)
E20, E50, E200 = (110, 160, 255), (255, 190, 60), (190, 130, 255)
SUP_C, RES_C = (38, 208, 140), (240, 84, 96)
TL_SUP, TL_RES = (90, 220, 230), (255, 150, 90)
RSI_C = (190, 170, 255)


def _f(size: float) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size * S)


def _clip(pts: list[tuple[float, float]], top: float, bot: float) -> list[list[tuple[float, float]]]:
    """A polyline cut to the band top..bot (screen y): runs inside it, with the crossing points interpolated."""
    runs: list[list[tuple[float, float]]] = []
    run: list[tuple[float, float]] = []

    def cross(a: tuple[float, float], b: tuple[float, float], yb: float) -> tuple[float, float]:
        k = (yb - a[1]) / (b[1] - a[1])
        return a[0] + k * (b[0] - a[0]), yb

    for j, q in enumerate(pts):
        inside = top <= q[1] <= bot
        prev = pts[j - 1] if j else None
        if inside:
            if not run and prev is not None:  # entering
                run.append(cross(prev, q, top if prev[1] < top else bot))
            run.append(q)
        else:
            if run:  # leaving
                run.append(cross(run[-1], q, top if q[1] < top else bot))
                runs.append(run)
                run = []
            elif prev is not None and (prev[1] - top) * (q[1] - top) < 0 and (prev[1] - bot) * (q[1] - bot) < 0:
                runs.append([cross(prev, q, top), cross(prev, q, bot)])  # passes straight through
    if run:
        runs.append(run)
    return runs


def _spread(ys: list[float], gap: float, lo: float, hi: float) -> list[float]:
    """Axis tags moved apart (at least `gap`) with the least movement, kept between lo and hi. Input/output in the same order."""
    order = sorted(range(len(ys)), key=lambda k: ys[k])
    out = [ys[k] for k in order]
    for _ in range(len(out) * 2):
        for k in range(1, len(out)):
            if out[k] - out[k - 1] < gap:
                mid = (out[k] + out[k - 1]) / 2
                out[k - 1], out[k] = mid - gap / 2, mid + gap / 2
        out = [min(max(v, lo), hi) for v in out]
    res = [0.0] * len(ys)
    for k, v in zip(order, out):
        res[k] = v
    return res


def nice_ticks(lo: float, hi: float, n: int = 6) -> list[float]:
    """Round gridline prices (1, 2, 2.5 or 5 x a power of ten) between lo and hi, about n of them."""
    raw = (hi - lo) / max(1, n - 1)
    if raw <= 0:
        return [lo]
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    first = math.ceil(lo / step) * step
    return [first + k * step for k in range(int((hi - first) / step) + 1)]


def render(c: list[Candle], t: TA, title: str, subtitle: str, source: str, show: int = SHOW, forming: Candle | None = None) -> bytes:
    """`c`: closed candles; `forming`: the candle still open, drawn hollow at the end (no indicator uses it). Candles with EMA 20/50/200, support/resistance bands, the trendlines through their swing points, swing labels
    (HH/HL/LH/LL), a volume strip and an RSI panel. Drawn at 2x and scaled down so the lines are smooth."""
    vis = c[-(show - 1 if forming else show):]
    off = len(c) - len(vis)
    h = TOP + PRICE_H + 18 + RSI_H + FOOT
    img = Image.new("RGB", (W * S, h * S), BG)
    d = ImageDraw.Draw(img)
    x0, x1 = PAD_L, W - PAD_R - 70  # room on the right: the trendlines run on past the last candle
    xr = W - PAD_R
    step = (x1 - x0) / (len(vis) + (1 if forming else 0))
    closes = [x.c for x in c]

    def cx(i: float) -> float:  # i = index in c
        return x0 + step * (i - off + 0.5)

    levels = [lv.price for lv in (*t.supports, *t.resistances)]
    lo = min([x.l for x in vis] + levels + ([forming.l] if forming else []))
    hi = max([x.h for x in vis] + levels + ([forming.h] if forming else []))
    ax = price_axis.axis(lo, hi, pad=0.05)
    py0, py1 = TOP, TOP + PRICE_H

    def y(v: float) -> float:
        return py1 - ax.frac(v) * (py1 - py0) if v > 0 or not ax.log else py1 + 1e6

    def L(pts: list[tuple[float, float]], col: tuple[int, ...], width: float = 1.0, clip: bool = False) -> None:
        for run in (_clip(pts, py0, py1) if clip else [pts]):
            if len(run) > 1:
                d.line([(a * S, b * S) for a, b in run], fill=col, width=max(1, round(width * S)), joint="curve")

    def R(box: tuple[float, float, float, float], col: tuple[int, ...]) -> None:
        d.rectangle([box[0] * S, box[1] * S, box[2] * S, box[3] * S], fill=col)

    def T(at: tuple[float, float], s: str, col: tuple[int, ...], size: float = 16, anchor: str = "la") -> None:
        d.text((at[0] * S, at[1] * S), s, fill=col, font=_f(size), anchor=anchor)

    def width_of(s: str, size: float) -> float:
        return d.textlength(s, font=_f(size)) / S

    def plate(at: tuple[float, float], s: str, col: tuple[int, ...], size: float = 14, anchor: str = "lm") -> None:
        tw = width_of(s, size)
        xa = at[0] - (tw / 2 if anchor[0] == "m" else 0)
        d.rounded_rectangle([(xa - 5) * S, (at[1] - 11) * S, (xa + tw + 5) * S, (at[1] + 11) * S], radius=4 * S, fill=BG)
        T((xa, at[1]), s, col, size, "lm")

    # axis tags (levels and the last price), spread so none overlap; tick prices only where no tag is
    tags = [(y(lv.price), f"S{k + 1}  {p(lv.price)}", SUP_C) for k, lv in enumerate(t.supports)]
    tags += [(y(lv.price), f"R{k + 1}  {p(lv.price)}", RES_C) for k, lv in enumerate(t.resistances)]
    tags.append((y(t.price), p(t.price), TEXT))
    placed = _spread([q[0] for q in tags], 27, py0 + 12, py1 - 12)
    for v in nice_ticks(ax.lo, ax.hi):
        L([(x0, y(v)), (xr, y(v))], GRID)
        if py0 + 8 <= y(v) <= py1 - 8 and all(abs(y(v) - q) > 22 for q in placed):
            T((xr + 10, y(v)), p(v), MUTED, 14, "lm")
    T(((x0 + x1) / 2, (py0 + py1) / 2), "PRICE CHAT", (17, 21, 28), 84, "mm")

    # support / resistance: soft bands (half an ATR thick) and a dashed centre line
    band = (t.atr or 0) * 0.25
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    for lv in (*t.supports, *t.resistances):
        col = SUP_C if lv.support else RES_C
        ld.rectangle([x0 * S, max(py0, y(lv.price + band)) * S, xr * S, min(py1, y(lv.price - band)) * S], fill=(*col, 34))
    img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
    d = ImageDraw.Draw(img)
    for lv in (*t.supports, *t.resistances):
        col = SUP_C if lv.support else RES_C
        for xx in range(int(x0), int(xr), 12):
            L([(xx, y(lv.price)), (min(xx + 6, xr), y(lv.price))], col, 1.2)

    # volume strip along the bottom of the price panel
    vmax = max((x.v for x in vis), default=0) or 1.0  # the forming candle's part-volume isn't drawn
    for i, x in enumerate(vis, start=off):
        vh = PRICE_H * 0.11 * x.v / vmax
        R((cx(i) - step * 0.3, py1 - vh, cx(i) + step * 0.3, py1), (22, 50, 43) if x.c >= x.o else (58, 28, 34))

    # EMAs (cut at the panel edges)
    for period, col in ((200, E200), (50, E50), (20, E20)):
        e = ind.ema(closes, period)
        if e:
            L([(cx(i), y(e[i])) for i in range(max(off, period - 1), len(c))], col, 1.6, clip=True)

    # candles
    body = max(1.0, step * 0.64)
    for i, x in enumerate(vis, start=off):
        col = UP if x.c >= x.o else DOWN
        L([(cx(i), y(x.h)), (cx(i), y(x.l))], col, 1.1)
        top, bot = y(max(x.o, x.c)), y(min(x.o, x.c))
        R((cx(i) - body / 2, top, cx(i) + body / 2, max(bot, top + 1)), col)

    if forming is not None:  # hollow: still forming
        i = len(c)
        col = UP if forming.c >= forming.o else DOWN
        L([(cx(i), y(forming.h)), (cx(i), y(forming.l))], col, 1.1)
        top, bot = y(max(forming.o, forming.c)), y(min(forming.o, forming.c))
        d.rectangle([(cx(i) - body / 2) * S, top * S, (cx(i) + body / 2) * S, max(bot, top + 1) * S], outline=col, width=max(1, round(1.2 * S)))

    # swing labels: the last two comparisons of highs and of lows (HH / LH above, HL / LL below)
    for want_high in (True, False):
        ps = [pv for pv in t.pivots if pv.high == want_high][-3:]
        for a, b in zip(ps, ps[1:]):
            word = ("HH" if b.price > a.price else "LH") if want_high else ("HL" if b.price > a.price else "LL")
            T((cx(b.i), y(b.price) - 8 if want_high else y(b.price) + 8), word, (150, 158, 172), 13, "md" if want_high else "ma")

    # trendlines: from the first swing point on past the last candle, the two anchor points ringed, the name halfway along
    last = len(c) - 1
    plates: list[tuple[tuple[float, float], str, tuple[int, int, int]]] = []
    for ln in t.lines:
        col = TL_SUP if ln.support else TL_RES
        end = last + (x1 + 60 - cx(last)) / step
        L([(cx(ln.a.i), y(ln.a.price)), (cx(end), y(ln.at(end)))], col, 2.6, clip=True)
        for pv in (ln.a, ln.b):
            r = 5
            d.ellipse([(cx(pv.i) - r) * S, (y(pv.price) - r) * S, (cx(pv.i) + r) * S, (y(pv.price) + r) * S], fill=BG, outline=col, width=2 * S)
        name = ("rising support" if ln.support else "falling resistance") + (" (broken)" if ln.broken else "")
        mid = (ln.a.i + ln.b.i) / 2
        plates.append(((cx(mid), y(ln.at(mid)) + (20 if ln.support else -20)), name, col))
    for at, name, col in plates:  # over everything in the price panel
        plate(at, name, col, 14, "mm")

    # the last price as a dotted line; the axis tags on top
    yl = y(t.price)
    for xx in range(int(x0), int(xr), 8):
        L([(xx, yl), (xx + 3, yl)], (180, 186, 196), 1)
    for (yv, s_, col), ty in zip(tags, placed):
        tw = width_of(s_, 15)
        if abs(ty - yv) > 2:  # moved apart: a short leader back to the real price
            L([(xr, yv), (xr + 4, ty)], col, 1)
        d.rounded_rectangle([(xr + 4) * S, (ty - 12) * S, (xr + 14 + tw) * S, (ty + 12) * S], radius=5 * S, fill=col)
        T((xr + 9, ty), s_, BG, 15, "lm")

    # RSI panel
    ry0 = py1 + 18
    ra, rb = ry0 + 28, ry0 + RSI_H - 6

    def ry(v: float) -> float:
        return rb - v / 100 * (rb - ra)

    L([(x0, ry0), (xr, ry0)], GRID)
    R((x0, ry(70), xr, ry(30)), (17, 21, 29))
    for lvl in (30, 50, 70):
        for xx in range(int(x0), int(xr), 10):
            L([(xx, ry(lvl)), (xx + 5, ry(lvl))], (52, 58, 70) if lvl != 50 else (36, 41, 51), 1)
        T((xr + 10, ry(lvl)), str(lvl), MUTED, 14, "lm")
    rs = ind.rsi_series(closes)
    L([(cx(i), ry(rs[i])) for i in range(off, len(c)) if rs[i] is not None], RSI_C, 1.8)
    T((x0 + 4, ry0 + 6), "RSI 14", MUTED, 15)
    if t.rsi is not None:
        T((x0 + 64, ry0 + 6), f"{t.rsi:.1f}", RSI_C, 15)

    # header, legend, footer
    T((PAD_L, 16), title, TEXT, 32)
    if t.change_24h is not None:
        lab = f"{t.change_24h:+.2f}% 24h"
        bx = PAD_L + width_of(title, 32) + 14
        bw = width_of(lab, 17) + 18
        d.rounded_rectangle([bx * S, 22 * S, (bx + bw) * S, 48 * S], radius=8 * S, fill=(14, 64, 46) if t.change_24h >= 0 else (84, 28, 34))
        T((bx + 9, 35), lab, UP if t.change_24h >= 0 else DOWN, 17, "lm")
    T((PAD_L, 60), subtitle, MUTED, 17)
    lx = xr
    for name, col in (("EMA 200", E200), ("EMA 50", E50), ("EMA 20", E20)):
        lx -= width_of(name, 15) + 26
        L([(lx - 18, 76), (lx - 5, 76)], col, 2.4)
        T((lx, 76), name, col, 15, "lm")
    stamp = datetime.fromtimestamp(vis[-1].t / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    T((PAD_L, h - 30), f"Candles: {source} · last closed candle {stamp} · Price Chat · not financial advice", MUTED, 14)
    out = img.resize((W, h), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    return buf.getvalue()


# ---------------------------------------------------------------- the command

def parse_tf(args: list[str]) -> tuple[list[str], str]:
    from app.tradingos.chartcmd import _timeframe

    tf = next((_timeframe(a.lower()) for a in args if _timeframe(a.lower())), None) or DEFAULT_TF
    return [a for a in args if not _timeframe(a.lower())], tf


def build(md: Any, listing: Any, tf: str, vs: Any) -> tuple[bytes, str]:
    """(PNG, caption) for one market. Blocking: call it in a thread. Raises MarketError."""
    from app.tradingos import venues
    from app.tradingos.readout import tf_label
    from app.tradingos.signals import closed

    raw = venues.candles(listing, tf, SHOW + WARM, md, vs)
    c = closed(raw, tf)
    forming = raw[-1] if raw and c and raw[-1].t > c[-1].t else None
    change = listing.change_24h
    t = analyze(c, tf, change, live=listing.price or None)
    title = f"{listing.tag} · {tf_label(tf)}"
    sub = f"Technical analysis · {listing.label}"
    png = render(c, t, title, sub, listing.label, show=min(SHOW, len(c)), forming=forming)
    from app.tradingos import talib_read

    try:
        tl = talib_read.read(c)
    except Exception:  # noqa: BLE001 - the TA-Lib lines are extra: never the reason /ta fails
        tl = None
    return png, caption(listing, t, tl)


__all__ = ["TA", "analyze", "build", "caption", "find_pivots", "find_trendlines", "cluster_levels", "render", "summary"]
