"""Price levels in the Watcher Guru style (owner, 2026-12-01: "saying 'BTC moved 3.5% an hour' is retarded, if u watch watcherguru u see
exactly how they announce price movements"). The market lane announces the round number a market just crossed:

    Bitcoin falls below $60,000 again.
    Bitcoin reclaims $61,000.
    Bitcoin falls below $60,000 again as Ethereum falls below $1,700.
    Bitcoin falls below $58,000 as crypto sells off.
(owner, 2026-12-06: one short sentence, no "JUST IN:"; before that "JUST IN: Bitcoin crashes under $60,000 again" and a 24-hour line.)

Switch: TERMINAL_LEVELS_FORMAT = off | preview | live (app/config/settings.py), default off. It runs inside the market lane's pass
(app/newsdesk/marketlane.tick), so TERMINAL_MARKET_FIRST must be preview or live too. preview: every level post goes to the owner's chat
like the lane's own previews. live: to the channel only when the lane itself is live (TERMINAL_MARKET_FIRST=live); with the lane in preview
it stays a preview. Live also retires the lane's percent posts on the same markets except majors ("percentages only for wild moves").

Markets: crypto (Bitcoin, Ether, Solana, XRP) from Hyperliquid's oracle, which is built from spot exchange prices, so the lane already
names them plainly ("Bitcoin"). Everything else on Hyperliquid is a trade.xyz perpetual that only tracks its market (marketlane.TRACKS):
those join only with TERMINAL_LEVELS_PERPS=on and are named as perps ("Gold perp falls under $3,460") with the lane's tracking sentence,
never as the official price ("Gold falls under", "S&P 500 falls under 7,000" would be a claim about a price we don't read).

A cross counts when (all of these):
1. Two readings LANE_CONFIRM apart are both at least BUFFER (0.1%) beyond a grid level (STEPS) on the far side from the market's settled
   price (the price at its last counted cross). Hovering at a level never counts: the price must clear it by the buffer both times.
2. The asset has no post on that level in either direction within QUIET (12 h): no "under / reclaims / under" flip-flop.
3. At most marketlane.MAX_PER_ASSET_DAY level posts per asset in 24 hours.
4. The market is going that way: its 24-hour move is in the cross's direction by at least MOMENTUM of its 24-hour line (Bitcoin 1.25%,
   Solana 1.75%, gold perp 0.45%). "Falls under $61,000 again, down 0.1% in 24 hours" is a market going sideways, not news. Such a weak
   cross is never posted alone; it may ride along within COMPANION (1 h) with a real one the same way, as in Watcher Guru's "Bitcoin
   crashes under $60,000 again as ETH falls below $1,700" (2026-11-24, Ether about 0.5% down on the day).
Several levels in one jump: the furthest multiple of five steps ($60,000), else the furthest level.

Words are only what the data proves (the asset's Hyperliquid candles before the cross):
- "crashes under" when the 24-hour move is at least the lane's 24-hour line for the asset (Bitcoin 5%), else "falls under";
- "again" (down) / "reclaims" (up) when the price was on that side of the level within the last 7 days, before this move began;
- "for the first time since <date>" when the last day it was on that side is more than 30 days back and inside the history;
- "hits a new all-time high of $X" only above every daily high in Hyperliquid's history AND only when that history contains the asset's
  record from before Hyperliquid existed (PRE_HL_RECORD: November 2021 highs), so the history really is all-time; otherwise "breaks above".
Bundling: crosses wait HOLD (5 min) for company, and after a post the same direction gathers for WINDOW (15 min): two of one class are
one post ("... as ..."), BUNDLE_MIN (3) or more are "<markets> are dumping / rallying" with a line each.

Pure functions below (no database, no network): the lane calls them with live readings, ops/newsdesk/levels_replay_7d.py with candles.
"""

from __future__ import annotations

import html
import math
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.newsdesk import marketlane as ml

STEPS: dict[str, float] = {  # the round-number grid per instrument (about 1-3% of the price; ETH/SOL as Watcher Guru writes them)
    "BTC": 1000, "ETH": 100, "SOL": 5, "XRP": 0.05,
    "GOLD": 20, "SILVER": 1, "WTI": 1, "BRENT": 1, "SPX": 100,
    "NVDA": 5, "TSLA": 10, "AAPL": 10, "MSFT": 10, "META": 20, "GOOGL": 10, "AMZN": 5, "AMD": 10, "COIN": 5, "MSTR": 5,
}
CRYPTO = tuple(k for k in STEPS if ml.INSTRUMENTS[k].cls == "crypto")
PERPS = tuple(k for k in STEPS if ml.perp(ml.INSTRUMENTS[k]))
BUFFER = 0.001  # beyond the level by 0.1% on both readings (the 7-day replay: 0.3% missed two of Watcher Guru's four Bitcoin posts)
MOMENTUM = 0.25  # the 24-hour move must go the same way by at least this share of the asset's 24-hour line (Bitcoin: 1.25%)
QUIET = timedelta(hours=12)  # one post per asset and level (either direction)
HOLD = timedelta(minutes=5)  # a cross waits this long for others in the same direction
COMPANION = timedelta(hours=1)  # a weak cross waits this long for a real one to ride along with
WINDOW = timedelta(minutes=15)  # after a post, crosses the same way are gathered for this long into the next one
BUNDLE_MIN = 3
RECENT = timedelta(days=7)
SINCE_MIN = timedelta(days=30)
KEEP = timedelta(days=8)
# The highest price before Hyperliquid's candles begin (2023): the November 2021 records (Bitcoin $69,000, Ether $4,878, Solana $260). A
# new all-time high is claimed only when Hyperliquid's own history has gone above these, so its maximum really is the record. XRP's 2018
# record ($3.84) is above anything Hyperliquid has printed, so XRP never gets the claim; neither do perps (listed in 2025).
PRE_HL_RECORD = {"BTC": 69000.0, "ETH": 4878.0, "SOL": 260.0}


def mode(settings: Any) -> str:
    return str(getattr(settings, "terminal_levels_format", "off") or "off")


def perps_on(settings: Any) -> bool:
    return str(getattr(settings, "terminal_levels_perps", "off") or "off") == "on"


def keys_for(settings: Any) -> list[str]:
    return [*CRYPTO, *(PERPS if perps_on(settings) else ())]


def channel(settings: Any) -> bool:
    """Only both switches live reach the channel; anything else is a preview to the owner."""
    return mode(settings) == "live" and ml.mode(settings) == "live"


# --- the grid ---------------------------------------------------------------------------------------------------------------------------


def _lvl(k: int, step: float) -> float:
    return round(k * step, 8)


def beyond(level: float, up: bool, price: float) -> bool:
    return price >= level * (1 + BUFFER) if up else price <= level * (1 - BUFFER)


def grid_cross(settled: float, price: float, step: float) -> tuple[float, bool] | None:
    """The level crossed going from `settled` to `price` (cleared by BUFFER), or None. Several: the furthest multiple of 5 steps, else the
    furthest."""
    if price > settled:
        lo, hi = math.floor(settled / step + 1e-9) + 1, math.floor(price / (1 + BUFFER) / step + 1e-9)
        ks, up = list(range(lo, hi + 1)), True
    elif price < settled:
        lo, hi = math.ceil(price / (1 - BUFFER) / step - 1e-9), math.ceil(settled / step - 1e-9) - 1
        ks, up = list(range(lo, hi + 1)), False
    else:
        return None
    ks = [k for k in ks if k > 0 and beyond(_lvl(k, step), up, price) and (_lvl(k, step) > settled if up else _lvl(k, step) < settled)]
    if not ks:
        return None
    far = (lambda k: k) if up else (lambda k: -k)
    k = max(ks, key=lambda k: (k % 5 == 0, far(k)))
    return _lvl(k, step), up


def money(inst: ml.Inst, v: float, step: float | None = None) -> str:
    """$60,000 · $1,700 · $0.95 · 7,000 (an index has no dollar sign)."""
    dec = 0 if (step or 1) >= 1 and float(v).is_integer() else 2 if v < 1000 else 0
    if step and step < 1:
        dec = max(2, -int(math.floor(math.log10(step))))
    s = f"{v:,.{dec}f}"
    return s if inst.fmt == "index" else f"${s}"


# --- what the history proves ------------------------------------------------------------------------------------------------------------


@dataclass
class Context:
    again: bool = False  # down: it was under the level within 7 days (before this move began)
    reclaims: bool = False  # up: it was above the level within 7 days
    since: str | None = None  # ISO day it was last on the new side, when more than SINCE_MIN back
    ath: bool = False


def context(key: str, level: float, up: bool, price: float, at: datetime, hourly: list[tuple[float, float]],
            daily: list[tuple[float, float, float]]) -> Context:
    """hourly: (close time, close) of hourly candles; daily: (day start, high, low) of daily candles; both Hyperliquid's, only what ended
    before `at` is used (a replay passes everything and nothing later leaks in)."""
    t = at.timestamp()
    h = [(x, c) for x, c in hourly if t - RECENT.total_seconds() <= x <= t]
    i = len(h)
    while i > 0 and ((h[i - 1][1] > level) if up else (h[i - 1][1] < level)):
        i -= 1  # this move's own readings already on the new side
    earlier = h[:i]
    ctx = Context()
    if up:
        ctx.reclaims = any(c >= level * (1 + BUFFER) for _, c in earlier)
    else:
        ctx.again = any(c <= level * (1 - BUFFER) for _, c in earlier)
    today = datetime.fromtimestamp(t, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    days = [(d, hi, lo) for d, hi, lo in daily if d + 86400 <= today]
    if ctx.again or ctx.reclaims or not days:
        return ctx
    last = next((d for d, hi, lo in reversed(days) if (hi >= level if up else lo <= level)), None)
    if last is not None and t - last > SINCE_MIN.total_seconds():
        ctx.since = datetime.fromtimestamp(last, timezone.utc).date().isoformat()
    if up and last is None and key in PRE_HL_RECORD and len(days) >= 365:
        top = max(hi for _, hi, _ in days)
        today_top = max([c for x, c in h if x >= today] or [0.0])
        ctx.ath = top >= PRE_HL_RECORD[key] and price > top and price > today_top
    return ctx


def crash_line(inst: ml.Inst) -> float | None:
    return inst.floors.get("h24") or inst.floors.get("day")


def weak(inst: ml.Inst, up: bool, chg24: float | None) -> str:
    """Why the market isn't really going that way ("" = it is): no 24-hour move known, or less than MOMENTUM of the line its way."""
    line = crash_line(inst)
    if chg24 is None or not line:
        return "no 24-hour move to judge it by"
    need = MOMENTUM * line
    if (chg24 if up else -chg24) < need:
        return f"24-hour move {chg24:+.2f}%: not {'up' if up else 'down'} {need:.2f}%"
    return ""


def _day(iso: str, at: datetime) -> str:
    d = date.fromisoformat(iso)
    return f"{d:%B} {d.day}" + (f", {d.year}" if d.year != at.year else "")


def phrase(inst: ml.Inst, level: float, up: bool, price: float, chg24: float | None, ctx: Context, at: datetime) -> str:
    """"Bitcoin falls below $60,000 again" (owner, 2026-12-06: plain words, "below" as in the owner's examples; "crashes" only for a move of
    at least twice the asset's 24-hour line, the lane's "plunges" rule, so an ordinary fall is never a crash)."""
    from app.newsdesk.headlines import NAMES

    name, lv = (ml.label(inst) if ml.perp(inst) else NAMES.get(inst.key, inst.name)), money(inst, level, STEPS.get(inst.key))
    if up:
        if ctx.ath:
            return f"{name} hits a new all-time high of {money(inst, round(price), None)}"
        if ctx.reclaims:
            return f"{name} reclaims {lv}"
        return f"{name} breaks above {lv}" + (f" for the first time since {_day(ctx.since, at)}" if ctx.since else "")
    line = crash_line(inst)
    verb = "crashes below" if (chg24 is not None and line and chg24 <= -2 * line) else "falls below"
    tail = " again" if ctx.again else (f" for the first time since {_day(ctx.since, at)}" if ctx.since else "")
    return f"{name} {verb} {lv}{tail}"


# --- readings, screening, the hold ----------------------------------------------------------------------------------------------------------


def first_reading(lv: dict[str, Any], prices: dict[str, float], keys: list[str]) -> list[tuple[str, float, bool]]:
    """Candidates from the first reading. An asset seen for the first time only settles (nothing to cross from)."""
    out = []
    assets = lv.setdefault("assets", {})
    for key in keys:
        p, step = prices.get(key), STEPS.get(key)
        if p is None or step is None or p <= 0:
            continue
        a = assets.setdefault(key, {})
        if a.get("settled") is None:
            a["settled"] = p
            continue
        c = grid_cross(float(a["settled"]), p, step)
        if c:
            out.append((key, c[0], c[1]))
    return out


def second_reading(lv: dict[str, Any], cands: list[tuple[str, float, bool]], prices: dict[str, float]) -> list[tuple[str, float, bool, float]]:
    """Held: the second reading is still beyond the level by the buffer. Each held cross settles the asset at the new price (posted or not)."""
    ok = []
    for key, level, up in cands:
        p = prices.get(key)
        if p is None or not beyond(level, up, p):
            continue
        lv["assets"][key]["settled"] = p
        ok.append((key, level, up, p))
    return ok


def screen(lv: dict[str, Any], key: str, level: float, now: datetime) -> str:
    """Why this cross isn't posted ("" = it is)."""
    t = now.timestamp()
    posts = (lv.get("assets", {}).get(key) or {}).get("posts") or []
    queued = sum(1 for q in lv.get("queue") or [] if q["key"] == key)
    day = [p for p in posts if t - p[0] < 86400]
    if len(day) + queued >= ml.MAX_PER_ASSET_DAY:
        return f"{len(day)} level posts in 24 hours"
    for pt, plevel, pup in reversed(posts):
        if abs(plevel - level) < 1e-9 and t - pt < QUIET.total_seconds():
            return f"posted this level ({'up' if pup else 'down'}) {int((t - pt) // 60)} min ago"
    return ""


def enqueue(lv: dict[str, Any], item: dict[str, Any]) -> str:
    """Into the hold. The same asset again: the later cross replaces it, and back across the same level cancels both (noise)."""
    q = list(lv.get("queue") or [])
    old = next((x for x in q if x["key"] == item["key"]), None)
    if old is not None:
        q.remove(old)
        if abs(old["level"] - item["level"]) < 1e-9 and old["up"] != item["up"]:
            lv["queue"] = q
            return "cancelled"
    lv["queue"] = [*q, item]
    return "queued"


def due(lv: dict[str, Any], now: datetime) -> list[list[dict[str, Any]]]:
    """Posts ready now: per direction, everything held once a real (not weak) cross has waited HOLD (and WINDOW has passed since the last
    post that way). A weak cross (see weak()) only rides along with a real one in the same direction, within COMPANION, never alone."""
    t = now.timestamp()
    q = [x for x in lv.get("queue") or [] if not x.get("weak") or x["at"] + COMPANION.total_seconds() > t]
    out = []
    for up in (False, True):
        g = [x for x in q if x["up"] == up]
        ready = _ready_at(lv, q, up)
        if ready is not None and ready <= t + 1:
            order = list(STEPS)
            g.sort(key=lambda x: order.index(x["key"]))
            if len(g) == 2 and ml.INSTRUMENTS[g[0]["key"]].cls != ml.INSTRUMENTS[g[1]["key"]].cls:
                parts = [[g[0]], [g[1]]]  # "Bitcoin ... as Silver perp ..." reads oddly: a pair is one class
            else:
                parts = [g]
            out.extend(p for p in parts if any(not x.get("weak") for x in p))
            q = [x for x in q if x["up"] != up]
    lv["queue"] = q
    return out


def _ready_at(lv: dict[str, Any], q: list[dict[str, Any]], up: bool) -> float | None:
    """When one direction's held crosses go out: HOLD after its first real cross, and not within WINDOW of the last post that way (a
    cascade, say a stock sell-off, becomes one "are dumping" post every 15 minutes, not one per market)."""
    strong = [x["at"] for x in q if x["up"] == up and not x.get("weak")]
    if not strong:
        return None
    last = float((lv.get("last_post") or {}).get("up" if up else "down") or 0)
    return max(min(strong) + HOLD.total_seconds(), last + WINDOW.total_seconds())


def next_due(lv: dict[str, Any]) -> float | None:
    """When the held queue next has something to send (a replay's clock)."""
    q = lv.get("queue") or []
    ts = [r for up in (False, True) if (r := _ready_at(lv, q, up)) is not None]
    return min(ts) if ts else None


def mark_posted(lv: dict[str, Any], g: list[dict[str, Any]], now: datetime) -> None:
    t = now.timestamp()
    if g:
        lv.setdefault("last_post", {})["up" if g[0]["up"] else "down"] = t
    for x in g:
        a = lv.setdefault("assets", {}).setdefault(x["key"], {})
        a["posts"] = [p for p in a.get("posts") or [] if t - p[0] < KEEP.total_seconds()] + [[t, x["level"], x["up"]]]


def item(inst: ml.Inst, level: float, up: bool, price: float, chg24: float | None, ctx: Context, at: datetime, weak: bool = False) -> dict[str, Any]:
    return {"key": inst.key, "level": level, "up": up, "price": price, "chg24": None if chg24 is None else round(chg24, 3), "at": at.timestamp(),
            "phrase": phrase(inst, level, up, price, chg24, ctx, at), "ctx": asdict(ctx), "weak": weak}


# --- the post ----------------------------------------------------------------------------------------------------------------------------------


def _subject(g: list[dict[str, Any]]) -> str:
    cls = {ml.INSTRUMENTS[x["key"]].cls for x in g}
    if cls == {"crypto"}:
        return "Crypto markets are"
    if cls == {"metals"}:
        return "Metals are"
    if cls == {"stocks"}:
        return "Stocks are"
    return "Markets are"


def _named(x: dict[str, Any]) -> str:
    """The item's phrase with a perp named as the market itself ("Gold falls under $3,460"); where the price is from is said once, after."""
    inst = ml.INSTRUMENTS[x["key"]]
    return x["phrase"].replace(ml.label(inst), inst.name, 1) if ml.perp(inst) else x["phrase"]


def compose(g: list[dict[str, Any]]) -> tuple[str, str]:
    """(html, plain). Owner, 2026-12-06: one short sentence; the card shows the price, the level and the other markets, so no "JUST IN:" and
    no 24-hour line. One market: its level; two: "A as B"; three or more: the lead's level "as crypto sells off" (rallies). Perps are named
    once "... on Hyperliquid" (owner, 2026-12-03)."""
    insts = [ml.INSTRUMENTS[x["key"]] for x in g]
    venue = " on Hyperliquid" if any(ml.perp(i) for i in insts) else ""
    if len(g) == 1:
        head = f"{_named(g[0])}{venue}"
    elif len(g) < BUNDLE_MIN:
        head = f"{_named(g[0])} as {_named(g[1])}{venue}"
    else:
        noun = {"Crypto markets are": "crypto", "Metals are": "metals", "Stocks are": "stocks"}.get(_subject(g), "markets")
        single = noun == "crypto"
        head = f"{_named(g[0])}{venue} as {noun} " + (("rallies" if single else "rally") if g[0]["up"] else ("sells off" if single else "sell off"))
    head = head[:1].upper() + head[1:] + "."
    esc = (lambda s: html.escape(s, quote=False))
    return f"{esc(head)}\n\n{ml.SIGN}", f"{head}\n\n{ml.SIGN}"


def card(g: list[dict[str, Any]], now: datetime, series: list[tuple[float, float]] | None = None) -> bytes:
    """The level card on the one market-alert template (marketlane.v4_card, owner 2026-12-03): the last 24 hours, the level crossed as the
    reference line (in the move's colour: it is the story), the price now; other markets that crossed with it in the footer."""
    lead = g[0]
    inst = ml.INSTRUMENTS[lead["key"]]
    lv = money(inst, lead["level"], STEPS.get(inst.key))
    badge = f"{'▲ Above' if lead['up'] else '▼ Under'} {lv}"
    pts = list(series or [])
    start = ml._fmt_t(pts[0][0], pts[-1][0] - pts[0][0]) + " UTC" if len(pts) >= 8 else ""
    others = "    ".join(f"{ml.INSTRUMENTS[x['key']].name} {'above' if x['up'] else 'under'} {money(ml.INSTRUMENTS[x['key']], x['level'], STEPS.get(x['key']))}"
                         for x in g[1:4])
    return ml.v4_card(inst, now, up=bool(lead["up"]), price=float(lead["price"]), badge=badge,
                      sub=f"{ml.CLASSES[inst.cls]}  ·  Price level  ·  Last 24 hours", pts=pts if len(pts) >= 8 else [], ref=float(lead["level"]),
                      ref_tag=lv, ref_strong=True, start_label=start, others=others, empty_text=badge)


__all__ = ["BUFFER", "HOLD", "MOMENTUM", "weak", "QUIET", "STEPS", "Context", "beyond", "compose", "context", "due", "enqueue", "first_reading", "grid_cross",
           "item", "mark_posted", "next_due", "money", "phrase", "screen", "second_reading"]
