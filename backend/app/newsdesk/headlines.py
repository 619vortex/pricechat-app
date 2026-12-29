"""Market-alert headlines (owner, 2026-12-06): "The graphics are good, but the captions still sound robotic. The image already contains exact
prices and percentages. Do not repeat all those numbers in the headline. Prioritize meaningful market narratives ... Use rounded percentages
and meaningful round price levels ... Never invent catalysts, records, level crossings or exaggerate ordinary moves. Preserve the distinction
between perpetual prices and official underlying market prices. The headline should normally communicate one meaningful fact in one short
sentence."

    Ethereum drops nearly 6%.
    Bitcoin falls below $45,000 for the first time since October 2024.
    Bitcoin erases its gains for the year.
    Crypto sells off as Solana plunges nearly 20%.
    Nvidia perpetual plunges nearly 8%.

One fact, picked in this order (owner, 2026-12-06 approval: verified history before generic percentages), each claimed only when the
asset's own Hyperliquid candles (only what ended before the alert) prove it, over an unbroken stretch (covered, hourly_unbroken):
1. a new all-time high (crypto with history back past its pre-Hyperliquid record: pricelevels.PRE_HL_RECORD);
2. a round level crossed within FRESH that history makes notable ("for the first time since ...");
3. the lowest / highest price since a day more than EXTREME_MIN back, while the price is the move's own low (high);
4. a significant psychological level crossed within FRESH (PSYCH: $50,000, $1,500, $0.50), with "again" / "reclaims";
5. the year's, month's or week's gains (losses) erased (crypto only);
6. the biggest move of that length since a day more than EXTREME_MIN back, or in more than six months of unbroken hourly candles;
7. a fresh leg of a move already posted ("extends its slide") or a rebound after a fall of at least the asset's own line;
8. the move itself, rounded ("drops nearly 6%"), with its timeframe when that is the point ("in an hour", "in four hours").
A level near one already told on the asset that day, the same way (a headline or a price-level post), is never the headline again.
No catalyst is ever named (the lane measures prices, not reasons). Anything a perpetual alone shows about price levels, highs and lows names
the perpetual ("Gold perpetual breaks above $4,200"): only the move's size follows the lane's existing naming (a stock perp is the stock only
when the stock's own move was seen, marketlane.stock_check).

Pure functions: marketlane passes candles it fetched; a replay passes candles that ended before the alert. A missing history only means
the plain sentence.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

NAMES = {"ETH": "Ethereum"}  # headline names where the owner writes them differently from the card ("Ethereum drops nearly 6%")
NAMES_BY_NAME = {"Ether": "Ethereum"}  # the same for the desk's figures, which carry a name
EXTREME_MIN = timedelta(days=60)  # "lowest since", "biggest since": only when the last time was further back than this
NEAR_EQUAL = 0.95  # a past move at least this share of today's counts as bigger (candle closes aren't the oracle's two readings)
# owner, 2026-12-06 (approval): "Keep timeframes when necessary to understand the significance of a move": a move inside a few hours is
# fast and says so; a 24-hour or session move reads as today's without it (the card shows every window)
WINDOW_WORDS = {"1h": " in an hour", "4h": " in four hours"}
LEVEL_STEP = 5  # a headline level is a multiple of this many pricelevels.STEPS ($5,000 Bitcoin, $500 Ether, $25 Solana)
CLASS_WORDS = {"crypto": ("Crypto", True), "metals": ("Metals", False), "energy": ("Energy markets", False), "fx": ("Currencies", False)}  # noun, singular
SECTOR_MIN = 3  # markets of one class moving together before a post speaks of the class
# A level, a period's gains or a low is the news only while it is happening: some hourly close within FRESH was still on the other side
# (12-03/12-05 replay: "falls below $55,000" at 12:31, again at 20:22 and 02:34 from one 24-hour window; "below $50,000" 8 hours late).
FRESH = timedelta(hours=2)
LEG = 0.25  # "extends": past the last post's price by at least this share of the asset's 24-hour floor (Bitcoin 1.25%, gold 0.45%)
LOW_TOLERANCE = 0.002  # "hits its lowest": the price is within this of the move's own lowest hourly close (no lower print earlier in it)
# owner, 2026-12-06 (approval): "Prioritize genuinely significant psychological price levels over arbitrary round numbers." A level is
# significant when its leading digits are one of PSYCH ($50,000, $1,500, $0.50, $150, $3,000; not $55,000, $3,700 or $45). Any other grid
# level is said only with history that makes it matter: last on that side more than SINCE_PROMOTES ago.
PSYCH = (1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 7.0, 7.5, 8.0, 9.0, 10.0)
SINCE_PROMOTES = timedelta(days=180)
# "Avoid repeatedly announcing nearby price levels during the same selloff": a level within NEARBY of one announced the same way on that
# asset in the last NEARBY_FOR (a lane headline or a price-level post) is not the headline again.
NEARBY = 0.05
NEARBY_FOR = timedelta(hours=24)
# "Ensure historical highs, lows and records are supported by sufficient historical coverage": every "since" claim needs the candles from
# that day to now without a hole (crypto: no missing day; markets that close: no gap over GAP_DAYS_SHUT days), and "in more than six
# months" needs SIX_MONTHS of unbroken hourly candles.
GAP_DAYS_SHUT = 4
SIX_MONTHS = timedelta(days=183)


@dataclass
class History:
    """Hyperliquid candles of one market: hourly (close time, close) and daily (day start, open, high, low, close), seconds UTC."""
    hourly: list[tuple[float, float]] = field(default_factory=list)
    daily: list[tuple[float, float, float, float, float]] = field(default_factory=list)


def from_candles(hourly: list[dict[str, Any]], daily: list[dict[str, Any]], now: datetime) -> History:
    t = now.timestamp()
    h = [((k["T"] + 1) / 1000, float(k["c"])) for k in hourly if (k["T"] + 1) / 1000 <= t]
    d = [(k["t"] / 1000, float(k.get("o", k["c"])), float(k.get("h", k["c"])), float(k.get("l", k["c"])), float(k["c"])) for k in daily if k["t"] / 1000 <= t]
    return History(h, d)


# --- words ------------------------------------------------------------------------------------------------------------------------------------


def approx(p: float) -> str:
    """6 · nearly 6 · more than 12 · nearly 20 (percent sign included). Never more precise than a reader needs, never bigger than the move:
    a whole number only when the move reaches it (1.9 is "nearly 2%", 16.07 is "16%"). Two decimals first: 80 to 72 is 10%, not 9.9999%."""
    a = round(abs(p), 2)
    if a < 0.75:
        return f"{a:.1f}%"
    if a >= 10 and 0 < 5 * math.ceil(a / 5) - a <= 1.0:
        return f"nearly {5 * math.ceil(a / 5)}%"
    n = round(a)
    if 0 <= a - n <= 0.15:
        return f"{n}%"
    return f"nearly {n}%" if a < n else f"more than {n}%"


def verb(change: float, ratio: float) -> str:
    """By how many times the move is its asset's own line (moveline.STRONG = 2 is the owner-approved "surges"/"plunges")."""
    from app.newsdesk.moveline import STRONG

    if ratio >= STRONG:
        return "surges" if change > 0 else "plunges"
    if ratio >= 1.25:
        return "jumps" if change > 0 else "drops"
    return "rises" if change > 0 else "falls"


def plural(v: str) -> str:
    return {"surges": "surge", "plunges": "plunge", "jumps": "jump", "drops": "drop", "rises": "rise", "falls": "fall"}.get(v, v)


def _month(ts: float, now: datetime) -> str:
    d = datetime.fromtimestamp(ts, timezone.utc)
    return f"{d:%B}" if d.year == now.year else f"{d:%B} {d.year}"


def name(inst: Any, checked: dict[str, bool] | None = None) -> str:
    """For the move's size (the lane's naming, owner 2026-12-04): a stock or index perp is the stock only when the stock's move was seen."""
    from app.newsdesk import marketlane as ml

    if inst.cls == "stocks" and not (checked or {}).get(inst.key):
        return f"{inst.name} perpetual"
    return NAMES.get(inst.key, inst.name) if not ml.perp(inst) else inst.name


def price_name(inst: Any) -> str:
    """For anything about price levels, highs and lows: a perpetual's price is never the official one."""
    from app.newsdesk import marketlane as ml

    return f"{inst.name} perpetual" if ml.perp(inst) else NAMES.get(inst.key, inst.name)


# --- the facts --------------------------------------------------------------------------------------------------------------------------------


def significant(level: float) -> bool:
    if level <= 0:
        return False
    lead = level / 10 ** math.floor(math.log10(level) + 1e-12)
    return any(abs(lead - x) < 1e-6 for x in PSYCH)


def covered(h: History, since: float, now: datetime, crypto: bool) -> bool:
    """Daily candles from the day `since` falls in up to the last full day, with no hole."""
    days = sorted(d for d, *_ in h.daily if since - 86400 < d < _day_start(now))
    if not days or days[0] > since + 86400:
        return False
    limit = 86400 * (1 if crypto else GAP_DAYS_SHUT) + 3600
    return all(b - a <= limit for a, b in zip(days, days[1:])) and _day_start(now) - days[-1] <= limit


def hourly_unbroken(rows: list[tuple[float, float]], crypto: bool) -> bool:
    limit = 3 * 3600 if crypto else (GAP_DAYS_SHUT * 86400)
    return all(b[0] - a[0] <= limit for a, b in zip(rows, rows[1:]))


def _near(announced: list[Any] | None, level: float, up: bool, now: datetime) -> bool:
    t = now.timestamp()
    for x in announced or []:
        try:
            at, lv, u = float(x[0]), float(x[1]), bool(x[2])
        except (TypeError, ValueError, IndexError):
            continue
        if u == up and 0 <= t - at <= NEARBY_FOR.total_seconds() and abs(lv - level) <= NEARBY * level:
            return True
    return False


def _fresh(h: History, now: datetime, before: Any) -> bool:
    """Some hourly close within FRESH (and before now) satisfies `before` (it was still on the old side then)."""
    t = now.timestamp()
    return any(before(c) for x, c in h.hourly if t - FRESH.total_seconds() <= x <= t)


def _level(m: Any, h: History, now: datetime, with_history: bool, announced: list[Any] | None = None, used: dict[str, Any] | None = None) -> str:
    """A grid level (LEVEL_STEP grid steps) crossed between the window's start and now, cleared by the levels buffer and crossed within FRESH.
    with_history: only one the history makes notable ("for the first time since", a record). Otherwise a significant level (PSYCH), plain or
    "again"/"reclaims". Among several, the significant one furthest along. Never one near a level already announced in this move (_near)."""
    from app.newsdesk import pricelevels as pl

    step = pl.STEPS.get(m.inst.key)
    if not step or not m.ref:
        return ""
    big = step * LEVEL_STEP
    lo, hi = sorted((m.ref, m.price))
    ks = range(math.floor(lo / big) + 1, math.floor(hi / big) + 1)
    levels = [round(k * big, 8) for k in ks if k > 0]
    levels = [lv for lv in levels if pl.beyond(lv, m.up, m.price) and ((m.ref < lv) if m.up else (m.ref > lv))]
    levels = [lv for lv in levels if _fresh(h, now, (lambda c, lv=lv: c < lv) if m.up else (lambda c, lv=lv: c > lv))]
    levels = [lv for lv in levels if not _near(announced, lv, m.up, now)]
    levels.sort(key=lambda lv: (significant(lv), lv if m.up else -lv), reverse=True)
    daily = [(d, hi_, lo_) for d, _, hi_, lo_, _ in h.daily]
    crypto = m.inst.cls == "crypto"
    for level in levels:
        ctx = pl.context(m.inst.key, level, m.up, m.price, now, h.hourly, daily)
        since = _iso_ts(ctx.since) if ctx.since else None
        if since is not None and not covered(h, since, now, crypto):
            since = None
        notable = ctx.ath or (since is not None and now.timestamp() - since >= (SINCE_PROMOTES.total_seconds() if not significant(level) else 0))
        if with_history and not notable:
            continue
        if not with_history and not significant(level):
            continue
        who, lv = price_name(m.inst), pl.money(m.inst, level, big)
        if used is not None:
            used["level"] = [level, m.up]
        tail = f" for the first time since {_month(since, now)}" if since is not None else ""
        if m.up:
            if ctx.ath:
                return f"{who} hits a new all-time high"
            if ctx.reclaims and not tail:
                return f"{who} reclaims {lv}"
            return f"{who} breaks above {lv}{tail}"
        return f"{who} falls below {lv}" + (" again" if ctx.again and not tail else tail)
    return ""


def _iso_ts(iso: str) -> float:
    return datetime.fromisoformat(iso).replace(tzinfo=timezone.utc).timestamp()


def _ath(m: Any, h: History, now: datetime) -> str:
    from app.newsdesk import pricelevels as pl

    rec = pl.PRE_HL_RECORD.get(m.inst.key)
    today = _day_start(now)
    days = [x for x in h.daily if x[0] < today]
    if not m.up or rec is None or len(days) < 365:
        return ""
    top = max(hi for _, _, hi, _, _ in days)
    if top >= rec and m.price > top and m.price > max([hi for d, _, hi, _, _ in h.daily if d >= today] or [0.0]):
        return f"{price_name(m.inst)} hits a new all-time high"
    return ""


def _day_start(now: datetime) -> float:
    return now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def _extreme(m: Any, h: History, now: datetime) -> str:
    """Lowest (highest) since: the last full day before the move whose low (high) reached today's price. Not found in the history: no claim
    (the history isn't all of time)."""
    start = min(_day_start(m.ref_at), _day_start(now))
    days = [x for x in h.daily if x[0] < start]
    if not days:
        return ""
    move = [c for x, c in h.hourly if start <= x <= now.timestamp()]
    if not move or (m.price < max(move) * (1 - LOW_TOLERANCE) if m.up else m.price > min(move) * (1 + LOW_TOLERANCE)):
        return ""  # it was further out earlier in the move: the low (high) isn't being hit now
    last = next((d for d, _, hi, lo, _ in reversed(days) if (hi >= m.price if m.up else lo <= m.price)), None)
    if last is None or now.timestamp() - last <= EXTREME_MIN.total_seconds() or not covered(h, last, now, m.inst.cls == "crypto"):
        return ""
    return f"{price_name(m.inst)} hits its {'highest' if m.up else 'lowest'} level since {_month(last, now)}"


def _erased(m: Any, h: History, now: datetime) -> str:
    """Crypto: the gains (losses) since the year's, month's or week's first UTC open were worth the asset's 24-hour line at the move's start
    and are gone now."""
    if m.inst.cls != "crypto" or not h.daily or not m.ref:
        return ""
    line = m.inst.floors.get("h24") or 0.0
    t = now.astimezone(timezone.utc)
    opens = {
        "year": datetime(t.year, 1, 1, tzinfo=timezone.utc),
        "month": datetime(t.year, t.month, 1, tzinfo=timezone.utc),
        "week": datetime(t.year, t.month, t.day, tzinfo=timezone.utc) - timedelta(days=t.weekday()),
    }
    by_day = {round(d): o for d, o, _, _, _ in h.daily}
    for period, at in opens.items():
        o = by_day.get(round(at.timestamp()))
        if not o or at >= m.ref_at:
            continue
        before, after = (m.ref / o - 1) * 100, (m.price / o - 1) * 100
        if not _fresh(h, now, (lambda c, o=o: c < o) if m.up else (lambda c, o=o: c > o)):
            continue
        if m.up and before <= -line and after >= 0:
            return f"{price_name(m.inst)} recovers its losses for the {period}"
        if not m.up and before >= line and after <= 0:
            return f"{price_name(m.inst)} erases its gains for the {period}"
    return ""


def _biggest(m: Any, h: History, now: datetime) -> str:
    """Crypto 1h/4h/24h: the last move of the same length and direction at least NEAR_EQUAL of this one, among hourly closes ending more
    than FRESH ago (overlapping windows included). None in more than 180 days of history: "in more than six months"."""
    span = {"1h": 1, "4h": 4, "24h": 24}.get(m.window)
    if m.inst.cls != "crypto" or not span or len(h.hourly) < span + 2 or not hourly_unbroken(h.hourly, True):
        return ""
    end = now.timestamp() - FRESH.total_seconds()  # every window that ended before this move's last FRESH (12-03: a bigger drop 8 hours
    rows = [(t, c) for t, c in h.hourly if t <= end]  # earlier, overlapping this window, is a bigger drop all the same)
    need = abs(m.pct) * NEAR_EQUAL
    last = None
    for i in range(len(rows) - 1, span - 1, -1):
        t1, c1 = rows[i]
        t0, c0 = rows[i - span]
        if abs((t1 - t0) - span * 3600) > 60 or not c0:
            continue
        chg = (c1 / c0 - 1) * 100
        if (chg >= need) if m.up else (chg <= -need):
            last = t1
            break
    kind = {"1h": "hourly", "4h": "four-hour", "24h": "24-hour"}[m.window]
    what = "gain" if m.up else "drop"
    if last is None:
        covered = end - rows[0][0] if rows else 0
        if covered >= SIX_MONTHS.total_seconds():
            return f"{price_name(m.inst)} posts its biggest {kind} {what} in more than six months"
        return ""
    if now.timestamp() - last <= EXTREME_MIN.total_seconds():
        return ""
    return f"{price_name(m.inst)} posts its biggest {kind} {what} since {_month(last, now)}"


def _leg(m: Any, h: History, now: datetime, last: dict[str, Any] | None, checked: dict[str, bool] | None) -> str:
    """"Extends its slide": the lane posted this asset the same way within a day and the price has gone past that post's price
    (marketlane.SAME_MOVE lets only a fresh leg through).
    "Rebounds": up after a fall of at least the asset's own line (calibrated, never below the class floor) within the three days before the
    move began (12-03 replay: gold "rebounding" from a 1.85% dip was not a rebound worth a headline)."""
    lp = float((last or {}).get("price") or 0)
    leg = LEG * (m.inst.floors.get("h24") or m.inst.floors.get("day") or 0.0)
    further = bool(lp) and ((m.price / lp - 1) * 100 >= leg if m.up else (1 - m.price / lp) * 100 >= leg)
    if last and further and last.get("at") and now.timestamp() - float(last["at"]) <= 86400 and (float(last.get("pct") or 0) > 0) == m.up:
        return f"{name(m.inst, checked)} extends its {'rally' if m.up else 'slide'}"
    if not m.up or not m.ref:
        return ""
    line = max(float(getattr(m, "line", 0) or 0), m.inst.floors.get("h24") or m.inst.floors.get("day") or 0.0)  # its own calibrated line
    end = m.ref_at.timestamp()
    before = [c for t, c in h.hourly if end - 3 * 86400 <= t <= end]
    if before and line and (max(before) / m.ref - 1) * 100 >= line:
        return f"{name(m.inst, checked)} rebounds {approx(m.pct)}"
    return ""


def plain(m: Any, checked: dict[str, bool] | None = None) -> str:
    return f"{name(m.inst, checked)} {verb(m.pct, m.ratio)} {approx(m.pct)}{WINDOW_WORDS.get(m.window, '')}"


def one(m: Any, h: History | None, now: datetime, last: dict[str, Any] | None = None, checked: dict[str, bool] | None = None,
        context_only: bool = False, announced: list[Any] | None = None, used: dict[str, Any] | None = None) -> str:
    """The one fact for this move (no full stop), verified history first (owner, 2026-12-06: "Prefer verified historical context over
    generic percentage announcements"): a record or a level with history, a low or high since, a significant level, then (unless
    context_only) gains erased, the biggest move since, extends/rebounds, and last the rounded move. announced: levels already told on this
    asset [(time, level, up)]; used: gets {"level": [level, up]} when the headline is a level."""
    def lv_hist(m_: Any, h_: History, n_: datetime) -> str:
        return _level(m_, h_, n_, True, announced, used)

    def lv_any(m_: Any, h_: History, n_: datetime) -> str:
        return _level(m_, h_, n_, False, announced, used)

    facts = [_ath, lv_hist, _extreme, lv_any] + ([] if context_only else [_erased, _biggest])
    if h is not None:
        for f in facts:
            try:
                s = f(m, h, now)
            except (ValueError, ZeroDivisionError, KeyError, TypeError, IndexError):
                s = ""
            if s:
                return s
        if context_only:
            return ""
        s = _leg(m, h, now, last, checked)
        if s:
            return s
    return "" if context_only else plain(m, checked)


def group(g: list[Any], h: History | None, now: datetime, checked: dict[str, bool] | None = None, announced: list[Any] | None = None,
          used: dict[str, Any] | None = None) -> str:
    """Several markets of one class the same way in one pass (marketlane.group). The lead's level or extreme when it has one, with the rest
    as context; else the sector (SECTOR_MIN or more of one class) or the names with "as much as" the biggest (rounded down: never more)."""
    checked = checked or {}
    ms = sorted(g, key=lambda m: -abs(m.pct))
    lead = g[0]
    cls = lead.inst.cls
    sector = None
    if len(g) >= SECTOR_MIN:
        sector = CLASS_WORDS.get(cls) or (("US stocks", False) if cls == "stocks" and all(checked.get(m.inst.key) for m in g) else None)
    moves = None
    if sector:
        noun, single = sector
        moves = f"{noun} {('rallies' if single else 'rally') if lead.up else ('sells off' if single else 'sell off')}"
    ctx = one(lead, h, now, checked=checked, context_only=True, announced=announced, used=used)
    if ctx:
        if moves:
            return f"{ctx} as {moves[:1].lower() + moves[1:] if not moves.startswith('US') else moves}"
        other = next(m for m in g if m is not lead)
        return f"{ctx} as {name(other.inst, checked)} {verb(other.pct, other.ratio)}"
    top = ms[0]
    if moves:
        return f"{moves} as {name(top.inst, checked)} {verb(top.pct, top.ratio)} {approx(top.pct)}"
    unchecked = any(m.inst.cls == "stocks" and not checked.get(m.inst.key) for m in ms)
    names = [m.inst.name if unchecked and m.inst.cls == "stocks" else name(m.inst, checked) for m in ms]
    listed = ", ".join(names[:-1]) + f" and {names[-1]}" + (" perpetuals" if unchecked else "")
    v = plural(verb(top.pct, max(m.ratio for m in ms)))
    a = round(abs(top.pct), 2)
    most = (f"{round(a)}%" if round(a) <= a + 0.05 else f"{int(a)}%") if a >= 1 else f"{a:.1f}%"  # never more than the move
    return f"{listed} {v} as much as {most}{WINDOW_WORDS.get(top.window, '')}"


def sentence(s: str) -> str:
    s = s.strip()
    return s[:1].upper() + s[1:] + ("" if s.endswith((".", "!", "?")) else ".")


__all__ = ["History", "approx", "from_candles", "group", "name", "one", "plain", "price_name", "sentence", "verb"]
