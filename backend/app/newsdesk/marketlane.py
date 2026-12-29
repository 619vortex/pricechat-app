"""The Terminal's market lane (owner, 2026-11-29: "Make Terminal market-first"): market moves go to Telegram on their own lane, as soon as they
are verified, instead of waiting for one of the News Desk's six news slots (7-day audit: 3 of 69 measured moves were posted; 36 of the
other 66 died waiting for a slot or were held by an unrelated pause).

Switch: TERMINAL_MARKET_FIRST = off | preview | live (app/config/settings.py). off: nothing here runs. preview: alerts go to the owner's chat
with the bot (alerts.owner_chat), the channel is unchanged. live: alerts go to the channel. Telegram only: X never sees these posts (their
events are never "released", so events.pending() for X can't pick them up, and x_status says so).

Data: Hyperliquid's public info API only (licence-cleared, app/growth/sources.py). Crypto from the main perpetuals, everything else from the
trade.xyz ("xyz") markets, whose oracle follows the underlying market while it is open (docs.trade.xyz: "When external markets are open, the
externally-derived fair price is transmitted as the oracle price"). So a move is only measured while its market is open: US stocks and the
S&P 500 in the New York cash session, metals and energy in futures hours, currencies 24/5, crypto always. No other price source is used.

A move is posted when (all of these):
1. Its size passes the asset's own line for that window. Lines come from the asset's own history while its market was open (90th percentile
   of its daily moves over the last year, 98.5th of its 4-hour and 99.5th of its hourly moves), never below the class floor. So a 2% day is news for gold
   and noise for Solana.
2. It is verified: two readings of the oracle LANE_CONFIRM seconds apart both show it, the second within 35% of the first, and the market's
   traded price agrees with its oracle (MARK_TOLERANCE). Otherwise the asset is held for HOLD_FOR with the reason logged.
3. It isn't a repeat: one post per asset per COOLDOWN unless the move has grown by half (then it's posted as an extension), at most
   MAX_PER_ASSET_DAY a day per asset.
A major move (at least MAJOR_MULTIPLE times its line) is posted at once: no spacing, no daily cap, no quota. A significant one waits only
LANE_GAP after the lane's last post: no move is held by the channel's daily target (DAILY_TARGET); the news lane gives way instead (owner,
2026-11-29: "Prioritize significant moves, records and anomalies over posting quotas").

Every post names the instrument for what it is (owner, 2026-11-29): outside crypto, "Gold perp" / "Hyperliquid's Nvidia perpetual", and says
it tracks the market but isn't the official price (TRACKS). Moves of one class in the same direction found in the same pass are
one post (US stocks with the S&P 500).

Price levels (TERMINAL_LEVELS_FORMAT, owner 2026-12-01, app/newsdesk/pricelevels): "JUST IN: Bitcoin falls under $60,000", in the same pass,
from the same two readings, behind the same pauses and previews.

Pauses are independent: the owner can pause one class (crypto, metals, stocks, energy, fx) or the whole lane; a data problem holds only the
asset it concerns. The News Desk's liquidation and market pauses don't touch this lane. The emergency stop holds everything.

Statistics (records, streaks) are drafted once a day per market from completed sessions and wait for the owner's approval in the Terminal
(owner: "initially with manual approval"); approving re-reads the data and posts only if the figures still match.

State lives in nd_telegram_settings row LANE_ROW (no migration): history of oracle readings, last posts, holds, pauses, calibration.
"""

from __future__ import annotations

import asyncio
import html
import logging
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable

import httpx
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.newsdesk import NdEvent, NdTelegramPost, NdTelegramSettings
from app.newsdesk import gate
from app.newsdesk.markethours import NEW_YORK, US_HOLIDAYS

logger = logging.getLogger(__name__)

HL_API = "https://api.hyperliquid.xyz/info"
LANE_ROW = 2  # nd_telegram_settings row 1 is the news lane's; row 2 is this lane's state
LANE_CONFIRM = 40  # seconds between the two readings that verify a move
MARK_TOLERANCE = 0.004  # the traded price must sit within 0.4% of the oracle
HOLD_FOR = timedelta(minutes=30)
COOLDOWN = timedelta(hours=6)
GROWTH = 1.5  # a repeat within the cooldown must be this much bigger
LIVE_SINCE_FIRST = datetime(2026, 12, 3, 10, 54, tzinfo=timezone.utc).timestamp()  # production went live then (the first live pass, 10:54 UTC)
MAX_PER_ASSET_DAY = 1  # owner, 2026-12-03 (news-first): one alert per market a day; a major move that doubles it may still extend it
# owner, 2026-12-03 URGENT: "Limit routine market alerts to approximately three per day. Combine correlated movements."
ROUTINE_PER_DAY = 3  # non-major alerts in 24 hours
MAJOR_EXTRA_PER_DAY = 2  # major moves on top of those (a crash day still gets told, briefly)
ROUTINE_GAP = timedelta(hours=2)  # between two routine alerts
MAJOR_GAP = timedelta(minutes=45)  # before a major alert after any alert
REVERSAL_QUIET = timedelta(hours=12)  # a move back the other way within this is not posted unless major and at least as big
# owner, 2026-12-04 ("reporting yesterday's Bitcoin crash again"): a 24-hour window keeps a crash inside it for a day, so after the 6-hour
# cooldown the same fall was posted again (Telegram 265 at 12:31, 275 at 20:22, 278 at 02:34: -13.3%, -12.5%, -12.1%). Within SAME_MOVE of
# a post on the asset, a move the same way is the same move, major or not, unless the price has gone a fresh leg further: past the posted
# price by at least FRESH_LEG of the move already told (BTC posted at -13% needs a further ~6.5% fall)
SAME_MOVE = timedelta(hours=24)
FRESH_LEG = 0.5
GATHER = timedelta(minutes=10)  # a first move waits this long so moves of the same market class and direction go out as one post
MAJOR_MULTIPLE = 2.0
LANE_GAP = timedelta(minutes=15)  # between two non-major lane posts
DAILY_TARGET = 12  # owner: 10-12 quality posts a day on the channel (lane + news); majors are never held by it
HISTORY = timedelta(hours=26)
HISTORY_STEP = timedelta(minutes=5)
CALIBRATE_EVERY = timedelta(hours=24)
STATS_AFTER = timedelta(minutes=20)  # statistics are drafted this long after a session closes
SIGN = "@thepricechat"
# owner, 2026-12-04: "Keep market alerts limited, consolidated and accurate." On 12-03 13 of the channel's 18 posts were market alerts:
# gold twice, ETH then BTC+SOL then ETH and SOL apart, rebounds, two Bitcoin levels outside the lane's budget, one crash three times.
# One budget for percent and price-level posts (_budget, _count_post), and never more than CHANNEL_SHARE of the channel's last 24 hours
# (news posts counted from nd_telegram_posts; at least one market alert a day is always possible).
CHANNEL_SHARE = 0.30
# After a post on a class (crypto, metals...) moving one way: a non-major move of that class the same way within CORRELATED is part of the
# story already told (ETH, then BTC+SOL, then ETH again on 12-03), and a move back the other way within REBOUND is not posted unless major.
CORRELATED = timedelta(hours=6)
REBOUND = timedelta(hours=6)
# owner, 2026-12-04: "Fix delivery failures, stuck events, permission alerts and retry storms." 12-03 18:07-20:09 the bot had no right to
# post: a new event every pass (33 'held'), event 1774 stuck in 'sending', and nobody told. Now a failed send or rights check backs the lane
# off (BACKOFF_FIRST doubling to BACKOFF_MAX) without new events (the failed one is retried), the owner hears once (DELIVERY_ALERT: at once
# for a missing right, after DELIVERY_ALERT_AFTER failures otherwise) and once when posts go out again; an event left in 'sending' for
# STUCK_SENDING becomes 'uncertain' (never resent) and is told.
BACKOFF_FIRST = timedelta(minutes=30)
BACKOFF_MAX = timedelta(hours=4)
DELIVERY_ALERT_AFTER = 2
DELIVERY_ALERT = "newsdesk:market-lane:delivery"  # not a digest kind: told at once
STUCK_SENDING = timedelta(minutes=15)


def _esc(s: str) -> str:
    return html.escape(s, quote=False)

CLASSES = {"crypto": "Crypto", "metals": "Metals", "stocks": "Stocks & indices", "energy": "Energy", "fx": "Currencies"}


@dataclass(frozen=True)
class Inst:
    key: str
    name: str
    coin: str  # Hyperliquid coin ("BTC", "xyz:GOLD")
    cls: str  # a CLASSES key
    hours: str  # crypto | us_cash | futures | fx
    windows: tuple[str, ...]  # "1h" "4h" "24h" "day" (day = since the previous New York session close)
    fmt: str = "usd"  # usd | index | fx
    decimals: int = 2
    floors: dict[str, float] = field(default_factory=dict)  # the class minimum line per window (percent)


def _f(**kw: float) -> dict[str, float]:
    return dict(kw)


CRYPTO_MAJOR = _f(h1=2.5, h4=3.5, h24=5.0)
CRYPTO_ALT = _f(h1=3.5, h4=5.0, h24=7.0)
INSTRUMENTS: dict[str, Inst] = {i.key: i for i in (
    Inst("BTC", "Bitcoin", "BTC", "crypto", "crypto", ("1h", "4h", "24h"), "usd", 0, CRYPTO_MAJOR),
    Inst("ETH", "Ether", "ETH", "crypto", "crypto", ("1h", "4h", "24h"), "usd", 2, CRYPTO_MAJOR),
    Inst("SOL", "Solana", "SOL", "crypto", "crypto", ("1h", "4h", "24h"), "usd", 2, CRYPTO_ALT),
    Inst("XRP", "XRP", "XRP", "crypto", "crypto", ("1h", "4h", "24h"), "usd", 4, CRYPTO_ALT),
    Inst("GOLD", "Gold", "xyz:GOLD", "metals", "futures", ("1h", "24h"), "usd", 2, _f(h1=0.8, h24=1.8)),
    Inst("SILVER", "Silver", "xyz:SILVER", "metals", "futures", ("1h", "24h"), "usd", 2, _f(h1=1.5, h24=3.5)),
    # copper trades thinly on Hyperliquid (a replay of Nov 22-29 gave three hourly "majors" from single prints): 24-hour moves only.
    # Platinum and palladium trade too little to measure reliably and are left out.
    Inst("COPPER", "Copper", "xyz:COPPER", "metals", "futures", ("24h",), "usd", 3, _f(h24=2.5)),
    Inst("SPX", "S&P 500", "xyz:SP500", "stocks", "us_cash", ("1h", "day"), "index", 2, _f(h1=0.8, day=1.5)),
    Inst("NVDA", "Nvidia", "xyz:NVDA", "stocks", "us_cash", ("day",), "usd", 2, _f(day=5.0)),
    Inst("TSLA", "Tesla", "xyz:TSLA", "stocks", "us_cash", ("day",), "usd", 2, _f(day=5.0)),
    Inst("AAPL", "Apple", "xyz:AAPL", "stocks", "us_cash", ("day",), "usd", 2, _f(day=4.0)),
    Inst("MSFT", "Microsoft", "xyz:MSFT", "stocks", "us_cash", ("day",), "usd", 2, _f(day=4.0)),
    Inst("META", "Meta", "xyz:META", "stocks", "us_cash", ("day",), "usd", 2, _f(day=5.0)),
    Inst("GOOGL", "Alphabet", "xyz:GOOGL", "stocks", "us_cash", ("day",), "usd", 2, _f(day=4.5)),
    Inst("AMZN", "Amazon", "xyz:AMZN", "stocks", "us_cash", ("day",), "usd", 2, _f(day=4.5)),
    Inst("AMD", "AMD", "xyz:AMD", "stocks", "us_cash", ("day",), "usd", 2, _f(day=6.0)),
    Inst("COIN", "Coinbase", "xyz:COIN", "stocks", "us_cash", ("day",), "usd", 2, _f(day=8.0)),
    Inst("MSTR", "Strategy (MSTR)", "xyz:MSTR", "stocks", "us_cash", ("day",), "usd", 2, _f(day=8.0)),
    Inst("WTI", "WTI crude", "xyz:CL", "energy", "futures", ("1h", "24h"), "usd", 2, _f(h1=1.5, h24=3.5)),
    Inst("BRENT", "Brent crude", "xyz:BRENTOIL", "energy", "futures", ("1h", "24h"), "usd", 2, _f(h1=1.5, h24=3.5)),
    Inst("NATGAS", "Natural gas", "xyz:NATGAS", "energy", "futures", ("1h", "24h"), "usd", 3, _f(h1=2.5, h24=6.0)),
    Inst("EURUSD", "EUR/USD", "xyz:EUR", "fx", "fx", ("1h", "24h"), "fx", 4, _f(h1=0.35, h24=0.8)),
    Inst("USDJPY", "USD/JPY", "xyz:JPY", "fx", "fx", ("1h", "24h"), "fx", 2, _f(h1=0.45, h24=1.0)),
    Inst("GBPUSD", "GBP/USD", "xyz:GBP", "fx", "fx", ("1h", "24h"), "fx", 4, _f(h1=0.35, h24=0.8)),
)}
WKEY = {"1h": "h1", "4h": "h4", "24h": "h24", "day": "day"}
WSPAN = {"1h": timedelta(hours=1), "4h": timedelta(hours=4), "24h": timedelta(hours=24)}
PCTL = {"1h": 0.995, "4h": 0.985, "24h": 0.90, "day": 0.90}


# --- the data ------------------------------------------------------------------------------------------------------------------------


class Reader:
    """Hyperliquid's public info API. Tests pass a fake with the same two methods."""

    def ctxs(self) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        for dex in ("", "xyz"):
            body: dict[str, Any] = {"type": "metaAndAssetCtxs", **({"dex": dex} if dex else {})}
            try:
                r = httpx.post(HL_API, json=body, timeout=15.0)
                r.raise_for_status()
                meta, ctx = r.json()
            except (httpx.HTTPError, ValueError, TypeError) as e:
                logger.warning("market lane: Hyperliquid %s read failed: %s", dex or "main", type(e).__name__)
                continue
            for u, c in zip(meta.get("universe") or [], ctx or []):
                try:
                    out[str(u["name"])] = {"oracle": float(c["oraclePx"]), "mark": float(c.get("markPx") or c["oraclePx"])}
                except (KeyError, TypeError, ValueError):
                    continue
        return out

    def candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        try:
            r = httpx.post(HL_API, json={"type": "candleSnapshot", "req": {"coin": coin, "interval": interval, "startTime": int(start.timestamp() * 1000),
                                                                          "endTime": int(end.timestamp() * 1000)}}, timeout=20.0)
            r.raise_for_status()
            rows = r.json() or []
        except (httpx.HTTPError, ValueError) as e:
            logger.warning("market lane: candles %s %s failed: %s", coin, interval, type(e).__name__)
            return []
        out = []
        for k in rows:
            try:
                c = float(k["c"])
                out.append({"t": int(k["t"]), "T": int(k["T"]), "c": c, "o": float(k["o"]), "n": int(k.get("n") or 0),
                            "h": float(k.get("h") or c), "l": float(k.get("l") or c)})
            except (KeyError, TypeError, ValueError):
                continue
        return out


# --- market hours ----------------------------------------------------------------------------------------------------------------------


def _ny(now: datetime) -> datetime:
    return now.astimezone(NEW_YORK)


def is_open(inst: Inst, now: datetime) -> bool:
    """Whether the underlying market is open, so the oracle follows it. Stocks: the New York cash session (from 5 minutes after the open,
    so the open's own auction has printed). Futures: Sunday 18:00 to Friday 17:00 New York, without the daily 17:00-18:00 break. FX: Sunday
    17:00 to Friday 17:00 New York. Crypto: always. US holidays close stocks, futures and currencies' US hours alike (kept simple: closed)."""
    if inst.hours == "crypto":
        return True
    t = _ny(now)
    if t.date().isoformat() in US_HOLIDAYS and inst.hours == "us_cash":
        return False
    wd, hm = t.weekday(), t.time()
    if inst.hours == "us_cash":
        return wd < 5 and time(9, 35) <= hm < time(16, 0)
    start = time(18, 0) if inst.hours == "futures" else time(17, 0)
    if wd == 5 or (wd == 4 and hm >= time(17, 0)) or (wd == 6 and hm < start):
        return False
    if inst.hours == "futures" and time(17, 0) <= hm < time(18, 0):
        return False
    return True


def last_open_at(inst: Inst, t: datetime) -> datetime | None:
    """The latest moment at or before t when the market was open (a 24-hour reference that falls in a weekend or a break uses the last
    price before the market closed), or None within 4 days."""
    x = t
    for _ in range(4 * 24 * 12):
        if is_open(inst, x):
            return x
        x -= timedelta(minutes=5)
    return None


def previous_close(inst: Inst, now: datetime) -> datetime:
    """The previous New York cash close (16:00 ET) before today's session."""
    d = _ny(now).date() - timedelta(days=1)
    while d.weekday() >= 5 or d.isoformat() in US_HOLIDAYS:
        d -= timedelta(days=1)
    return datetime.combine(d, time(16, 0), tzinfo=NEW_YORK).astimezone(timezone.utc)


# --- state --------------------------------------------------------------------------------------------------------------------------


def state_row(db: Session) -> NdTelegramSettings:
    row = db.get(NdTelegramSettings, LANE_ROW)
    if row is None:
        row = NdTelegramSettings(id=LANE_ROW, enabled=True, max_per_day=DAILY_TARGET, gap_minutes=15, state={})
        db.add(row)
        db.flush()
    return row


def mode(settings: Any) -> str:
    """The lane's switch: TERMINAL_MARKET_ALERTS when set (owner 2026-12-03: market alerts apart from market-first), else TERMINAL_MARKET_FIRST."""
    own = str(getattr(settings, "terminal_market_alerts", "") or "")
    return own if own else str(getattr(settings, "terminal_market_first", "off") or "off")


def _ts(x: datetime) -> float:
    return x.timestamp()


def record(state: dict[str, Any], prices: dict[str, dict[str, float]], now: datetime) -> None:
    """Keep one oracle reading per asset every HISTORY_STEP for HISTORY: the lane's own price memory (references for 1h/4h/24h)."""
    hist = dict(state.get("hist") or {})
    for key, inst in INSTRUMENTS.items():
        p = prices.get(inst.coin)
        if not p or not is_open(inst, now):
            continue
        series = [x for x in (hist.get(key) or []) if x[0] >= _ts(now - HISTORY)]
        if not series or series[-1][0] <= _ts(now - HISTORY_STEP) + 1:
            series.append([round(_ts(now)), p["oracle"]])
        hist[key] = series
    state["hist"] = hist


def from_history(state: dict[str, Any], key: str, at: datetime, slack: timedelta = timedelta(minutes=10)) -> float | None:
    best = None
    for t, px in state.get("hist", {}).get(key) or []:
        if t <= _ts(at) and _ts(at) - t <= slack.total_seconds():
            best = px
    return best


REF_SLACK = timedelta(minutes=10)


def from_candles(reader: Any, inst: Inst, at: datetime) -> float | None:
    """The close of the last 5-minute candle with trades ending at or before `at`, within REF_SLACK of it (as the lane's own readings).
    Owner, 2026-12-04 ("Investigate and correct historical inaccurate market figures"): it was 30 minutes, so "in an hour" could be a
    move over up to 90 minutes (the window words must state only what the two prices support; Telegram 199 was the same fault on Yahoo)."""
    rows = reader.candles(inst.coin, "5m", at - timedelta(minutes=35), at)
    good = [k for k in rows if _ts(at) - REF_SLACK.total_seconds() <= k["T"] / 1000 <= _ts(at) + 1 and k["n"] > 0]
    return good[-1]["c"] if good else None


def reference(state: dict[str, Any], reader: Any, inst: Inst, window: str, now: datetime) -> tuple[float | None, datetime | None]:
    if window == "day":
        at = previous_close(inst, now)
    else:
        start = now - WSPAN[window]
        at = last_open_at(inst, start)  # type: ignore[assignment]
        if at is None:
            return None, None
        if window != "24h" and start - at > timedelta(minutes=10):
            return None, None  # the market was shut then: a 1-hour or 4-hour move never reaches back across a closure
    px = from_history(state, inst.key, at)
    if px is None:
        px = from_candles(reader, inst, at)
    return px, at


# --- calibration -----------------------------------------------------------------------------------------------------------------------


def _pctl(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    i = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return s[i]


def calibrate(reader: Any, inst: Inst, now: datetime) -> dict[str, Any]:
    """The asset's own lines from its Hyperliquid history: daily (a year), 4-hour and hourly (Hyperliquid keeps about 5,000 candles). Each
    line is at least the class floor (90th percentile of daily moves: about one session in ten; 98.5th of 4-hour, 99.5th of hourly moves).
    Only hours and days when the market was open count. typical = the median absolute daily move over the last 90 days."""
    out: dict[str, Any] = {"at": now.isoformat(), "lines": {}, "typical": None, "days": 0}
    daily = reader.candles(inst.coin, "1d", now - timedelta(days=366), now)
    # outside crypto only weekdays count: a weekend candle is the perpetual drifting while its market is shut, not the market
    rets = [abs(b["c"] / a["c"] - 1) * 100 for a, b in zip(daily, daily[1:]) if a["c"] > 0
            and (inst.hours == "crypto" or datetime.fromtimestamp(b["t"] / 1000, timezone.utc).weekday() < 5)]
    out["days"] = len(rets)
    if len(rets) >= 30:
        out["typical"] = round(statistics.median(rets[-90:]), 3)
    for w in inst.windows:
        floor = inst.floors.get(WKEY[w], 0.0)
        line = floor
        if w in ("24h", "day") and len(rets) >= 60:
            line = max(floor, _pctl(rets, PCTL[w]))
        elif w in ("1h", "4h"):
            rows = reader.candles(inst.coin, w, now - timedelta(days=200 if w == "1h" else 365), now)
            r = [abs(b["c"] / a["c"] - 1) * 100 for a, b in zip(rows, rows[1:]) if a["c"] > 0 and b["n"] > 0
                 and is_open(inst, datetime.fromtimestamp(b["t"] / 1000, timezone.utc)) and is_open(inst, datetime.fromtimestamp(b["T"] / 1000, timezone.utc))]
            if len(r) >= 200:
                line = max(floor, _pctl(r, PCTL[w]))
        out["lines"][w] = round(line, 3)
    return out


def lines_of(state: dict[str, Any], reader: Any, inst: Inst, now: datetime, budget: list[int]) -> dict[str, Any]:
    cal = dict(state.get("cal") or {})
    c = cal.get(inst.key)
    if (c is None or datetime.fromisoformat(c["at"]) < now - CALIBRATE_EVERY) and budget[0] > 0:
        budget[0] -= 1
        c = calibrate(reader, inst, now)
        cal[inst.key] = c
        state["cal"] = cal
    return c or {"lines": {w: inst.floors.get(WKEY[w], 0.0) for w in inst.windows}, "typical": None, "days": 0}


# --- detection --------------------------------------------------------------------------------------------------------------------------


@dataclass
class Move:
    inst: Inst
    window: str
    pct: float
    price: float
    ref: float
    ref_at: datetime
    line: float
    typical: float | None
    major: bool = False
    extension: bool = False

    @property
    def ratio(self) -> float:
        return abs(self.pct) / self.line if self.line else 0.0

    @property
    def up(self) -> bool:
        return self.pct > 0


def measure(state: dict[str, Any], reader: Any, prices: dict[str, dict[str, float]], now: datetime, budget: list[int],
            keys: list[str] | None = None) -> tuple[list[Move], dict[str, str]]:
    """Moves past their line now (one per asset: the window that passes it by the most), and the assets held for a data problem."""
    found: list[Move] = []
    problems: dict[str, str] = {}
    for key in keys or list(INSTRUMENTS):
        inst = INSTRUMENTS[key]
        p = prices.get(inst.coin)
        if p is None or not is_open(inst, now):
            continue
        if p["oracle"] <= 0 or abs(p["mark"] / p["oracle"] - 1) > MARK_TOLERANCE:
            problems[key] = f"traded price {p['mark']} is {abs(p['mark'] / p['oracle'] - 1):.2%} from the oracle {p['oracle']}"
            continue
        cal = lines_of(state, reader, inst, now, budget)
        best: Move | None = None
        for w in inst.windows:
            if w == "day" and _ny(now).time() < time(9, 35):
                continue
            ref, at = reference(state, reader, inst, w, now)
            if not ref or at is None:
                continue
            pct = (p["oracle"] / ref - 1) * 100
            line = float(cal["lines"].get(w) or inst.floors.get(WKEY[w], 0.0))
            if line <= 0 or abs(pct) < line:
                continue
            m = Move(inst, w, pct, p["oracle"], ref, at, line, cal.get("typical"))
            if best is None or m.ratio > best.ratio:
                best = m
        if best is not None:
            best.major = best.ratio >= MAJOR_MULTIPLE
            found.append(best)
    return found, problems


def confirm(first: list[Move], prices: dict[str, dict[str, float]]) -> tuple[list[Move], dict[str, str]]:
    """The second reading: the move still past its line, same direction, within 35% of the first reading, and the traded price agreeing."""
    ok: list[Move] = []
    problems: dict[str, str] = {}
    for m in first:
        p = prices.get(m.inst.coin)
        if p is None:
            problems[m.inst.key] = "no second reading"
            continue
        if abs(p["mark"] / p["oracle"] - 1) > MARK_TOLERANCE:
            problems[m.inst.key] = "the traded price disagreed with the oracle on the second reading"
            continue
        pct2 = (p["oracle"] / m.ref - 1) * 100
        if abs(pct2) < m.line or (pct2 > 0) != m.up:
            continue  # gone already: not a problem with the data, just not a move any more
        if abs(pct2 - m.pct) > 0.35 * abs(m.pct):
            problems[m.inst.key] = f"the two readings disagree ({m.pct:+.2f}% then {pct2:+.2f}%)"
            continue
        m.pct, m.price = pct2, p["oracle"]
        m.major = m.ratio >= MAJOR_MULTIPLE
        ok.append(m)
    return ok, problems


CARD_REPEAT = timedelta(hours=12)  # owner, 2026-12-05 (editorial review: Telegram 275 and 278 showed the same BTC price six hours apart)
CARD_FURTHER = 5.0  # % past the last card's price, in the same direction, before another card on the asset within CARD_REPEAT
CARD_SAME = 1.0  # % : a card within this of the last card's price is never posted again within CARD_REPEAT


def asset_of(name: str) -> str:
    """BTC, BTCUSD, BTCUSDT, BTC-PERP, $BTC, xyz:NVDA -> one key per asset, so both lanes' cards compare."""
    n = str(name or "").upper().lstrip("$").split(":")[-1]
    for tail in ("-PERP", "USDT", "USDC", "USD", "-USD", "/USD", "PERP"):
        if n.endswith(tail) and len(n) > len(tail):
            n = n[: -len(tail)]
    return n.strip("-/ ")


def channel_cards(db: Session, now: datetime) -> list[tuple[str, float, datetime]]:
    """Every price card the channel carried in the last CARD_REPEAT, from either lane: (asset, price, when)."""
    from app.models.newsdesk import NdEvent

    out: list[tuple[str, float, datetime]] = []
    for e in db.scalars(select(NdEvent).where(NdEvent.tg_status.in_(("delivered", "uncertain", "sending")), NdEvent.released_at >= now - CARD_REPEAT)):
        f = e.facts or {}
        at = e.released_at
        for mv in f.get("moves") or []:
            if isinstance(mv, dict) and mv.get("price"):
                out.append((asset_of(mv.get("coin") or mv.get("asset") or ""), float(mv["price"]), at))
        if f.get("symbol") and f.get("price"):
            out.append((asset_of(f["symbol"]), float(f["price"]), at))
    return out


def card_repeat(cards: list[tuple[str, float, datetime]], asset: str, price: float, up: bool, *, skip_newer_than: datetime | None = None) -> str:
    """Why a new price card on `asset` at `price` would repeat one the channel already carried, or "". One card per asset per 12 hours,
    unless the price has gone CARD_FURTHER % further the same way; never one within CARD_SAME % of the last card's price."""
    a = asset_of(asset)
    prev = [(p, at) for k, p, at in cards if k == a and p > 0 and (skip_newer_than is None or at < skip_newer_than)]
    if not prev or not price:
        return ""
    p0, at0 = max(prev, key=lambda x: x[1])
    leg = (price / p0 - 1) * 100
    if abs(leg) < CARD_SAME:
        return f"a repeat: the channel showed {a} at {p0:,.6g} in the last 12 hours ({leg:+.1f}% since)"
    if (leg > 0) == up and abs(leg) < CARD_FURTHER:
        return f"a repeat: {a} has moved only {leg:+.1f}% past the last card ({p0:,.6g}) in the last 12 hours; {CARD_FURTHER:.0f}% further is needed"
    return ""


def screen(state: dict[str, Any], moves: list[Move], now: datetime) -> tuple[list[Move], list[tuple[Move, str]]]:
    """Duplicates out: one post per asset per COOLDOWN unless it has grown by half; at most MAX_PER_ASSET_DAY a day."""
    last = state.get("last") or {}
    since = float(state.get("live_since") or 0)  # alerts before the lane went live reached only the owner's DM: they don't count
    keep, drop = [], []
    for m in moves:
        prev = last.get(m.inst.key)
        if prev and prev["at"] < since:
            prev = None
        cb = class_block(state, m.inst.cls, m.up, m.major, now, assets=[m.inst.key])
        if cb:
            drop.append((m, cb))
            continue
        today = [x for x in (state.get("posted") or {}).get(m.inst.key, []) if x >= max(_ts(now - timedelta(days=1)), since)]
        if len(today) >= MAX_PER_ASSET_DAY and not m.major:
            drop.append((m, f"{len(today)} posts on {m.inst.name} in 24 hours"))
            continue
        if prev and (prev["pct"] > 0) != m.up and _ts(now) - prev["at"] < REVERSAL_QUIET.total_seconds()                 and not (m.major and abs(m.pct) >= abs(prev["pct"])):
            drop.append((m, f"a move back within {int(REVERSAL_QUIET.total_seconds() // 3600)} h of the {prev['pct']:+.1f}% post on {m.inst.name}"))
            continue
        if prev and (prev["pct"] > 0) == m.up and _ts(now) - prev["at"] < SAME_MOVE.total_seconds():
            if prev.get("price"):  # the price posted then: a new post only past it by a fresh leg
                leg = (m.price / float(prev["price"]) - 1) * 100
                fresh = (leg > 0) == m.up and abs(leg) >= FRESH_LEG * abs(prev["pct"])
            else:  # older records without the price: the move must have grown by half
                fresh = abs(m.pct) >= GROWTH * abs(prev["pct"])
            if not fresh:
                drop.append((m, f"the same move as the {prev['pct']:+.1f}% post on {m.inst.name} {int((_ts(now) - prev['at']) // 3600)} h ago, no fresh leg"))
                continue
            m.extension = True
        if prev and _ts(now) - prev["at"] < COOLDOWN.total_seconds():
            same_way = (prev["pct"] > 0) == m.up
            if same_way and abs(m.pct) < GROWTH * abs(prev["pct"]):
                drop.append((m, f"already posted {prev['pct']:+.1f}% on {m.inst.name} {int((_ts(now) - prev['at']) // 60)} min ago"))
                continue
            if same_way:
                m.extension = True
            elif not m.major:
                drop.append((m, "a reversal within the cooldown, not major"))
                continue
        keep.append(m)
    return keep, drop


def class_block(state: dict[str, Any], cls: str, up: bool, major: bool, now: datetime, *, assets: list[str] | tuple[str, ...] = (),
                levels: bool = False) -> str:
    """Why a move of class `cls` is the story already told ("" = it isn't): after the class's last post (state.class_last), a move back
    within REBOUND unless major; the same way within CORRELATED unless major, for a market that wasn't in that post (a market that was is
    judged by screen()'s own repeat and fresh-leg rules). A price level (levels=True, never major) the same way is always the same story."""
    cl = (state.get("class_last") or {}).get(cls)
    if not cl or float(cl.get("at") or 0) < float(state.get("live_since") or 0):
        return ""
    age = _ts(now) - float(cl["at"])
    word = CLASSES.get(cls, cls)
    told = f"the {word} {'rise' if cl['up'] else 'fall'} posted {int(age // 60)} min ago"
    if bool(cl["up"]) != up and age < REBOUND.total_seconds() and not major:
        return f"a move back within {int(REBOUND.total_seconds() // 3600)} h of {told}, not major"
    if bool(cl["up"]) == up and age < CORRELATED.total_seconds() and not major and (levels or not set(assets) <= set(cl.get("assets") or [])):
        return f"part of {told}"
    return ""


def channel_counts(db: Session, now: datetime) -> tuple[int, int]:
    """(news posts, market alerts) on the channel in the last 24 hours, from nd_telegram_posts (market alerts: the lane's writers)."""
    rows = db.execute(select(NdTelegramPost.writer, func.count()).where(NdTelegramPost.status.in_(("delivered", "publishing", "uncertain")),
                                                                         NdTelegramPost.created_at >= now - timedelta(days=1))
                      .group_by(NdTelegramPost.writer)).all()
    market = sum(int(n) for w, n in rows if str(w or "").startswith("market-lane"))
    return sum(int(n) for _, n in rows) - market, market


def _count_post(state: dict[str, Any], now: datetime, major: bool, classes: dict[str, tuple[bool, list[str]]]) -> None:
    """A market alert went out (or may have: uncertain): it counts against the one daily budget, percent and level posts alike."""
    state["last_post_at"] = _ts(now)
    state["lane_posts"] = [p for p in state.get("lane_posts") or [] if p[0] >= _ts(now - timedelta(days=1))] + [[_ts(now), bool(major)]]
    cl = dict(state.get("class_last") or {})
    for cls, (up, assets) in classes.items():
        cl[cls] = {"at": _ts(now), "up": bool(up), "major": bool(major), "assets": list(assets)}
    state["class_last"] = cl


def _budget(state: dict[str, Any], now: datetime, major: bool, share: tuple[int, int] | None = None) -> str:
    """Why the lane may not post now ("" = it may): ROUTINE_PER_DAY routine alerts a day plus MAJOR_EXTRA_PER_DAY majors, ROUTINE_GAP between
    routine alerts, MAJOR_GAP before a major one (owner, 2026-12-03: a news channel with a few market alerts). With `share` (news posts,
    market alerts on the channel in 24 h, channel_counts): never more than CHANNEL_SHARE of the channel, rounded, at least one a day
    (owner, 2026-12-04). Price-level posts use the same budget."""
    if "lane_posts" not in state:  # first pass after the change: the lane's own post times so far count as routine
        state["lane_posts"] = [[t, False] for t in sorted({t for ts in (state.get("posted") or {}).values() for t in ts})]
    day = [p for p in state.get("lane_posts") or [] if p[0] >= _ts(now - timedelta(days=1))]
    routine = sum(1 for p in day if not p[1])
    majors = sum(1 for p in day if p[1])
    lp = state.get("last_post_at")
    if major:
        if majors >= MAJOR_EXTRA_PER_DAY:
            return f"{majors} major market alerts in 24 hours, the limit"
        if lp and _ts(now) - lp < MAJOR_GAP.total_seconds():
            return f"another market alert under {int(MAJOR_GAP.total_seconds() // 60)} minutes ago"
        return _share(share, len(day))
    if routine >= ROUTINE_PER_DAY:
        return f"{routine} routine market alerts in 24 hours, the limit"
    if lp and _ts(now) - lp < ROUTINE_GAP.total_seconds():
        return f"another market alert under {int(ROUTINE_GAP.total_seconds() // 3600)} hours ago"
    return _share(share, len(day))


def desk_budget(db: Session, now: datetime, major: bool) -> str:
    """The News Desk's own market posts (measured moves, levels, liquidation flushes) share this lane's one budget (owner, 2026-12-04: "All
    market publishing routes respect the same budget"). Why one may not go now, "" when it may."""
    return _budget(dict(state_row(db).state or {}), now, major, channel_counts(db, now))


def count_desk(db: Session, now: datetime, major: bool) -> None:
    """A News Desk market post was released: it uses the lane's budget like the lane's own alerts."""
    row = state_row(db)
    state = dict(row.state or {})
    _budget(state, now, major)  # seeds lane_posts on first use
    _count_post(state, now, major, {})
    row.state = state


def _share(share: tuple[int, int] | None, lane_day: int) -> str:
    if share is None:
        return ""
    news, market = share[0], max(share[1], lane_day)
    allowed = max(1, int(CHANNEL_SHARE * (news + market + 1) + 0.5))
    if market + 1 > allowed:
        return f"{market} market alerts and {news} news posts in 24 hours: another would be over {CHANNEL_SHARE:.0%} of the channel"
    return ""


def group(moves: list[Move]) -> list[list[Move]]:
    """One post per class and direction found in the same pass, biggest (by multiple of its line) first; at most 4 markets in one post."""
    buckets: dict[tuple[str, bool], list[Move]] = {}
    for m in moves:
        buckets.setdefault((m.inst.cls, m.up), []).append(m)
    out = []
    for ms in buckets.values():
        ms.sort(key=lambda m: (m.inst.key != "SPX", -m.ratio))  # the S&P 500 leads a US stocks post
        out.append(ms[:4])
    out.sort(key=lambda g: -max(m.ratio for m in g))
    return out


# --- words and picture --------------------------------------------------------------------------------------------------------------------


TRACKS = {  # owner, 2026-11-29: "Clearly distinguish Hyperliquid instruments from underlying spot prices and official stock prices."
    "stocks": "It tracks {name} shares but isn't the official stock price.",
    "index": "It tracks the {name} but isn't the official index level.",
    "metals": "It tracks the spot price but isn't an official benchmark price.",
    "energy": "It tracks the futures market but isn't the official settlement price.",
    "fx": "It tracks the exchange rate but isn't an official fixing.",
}


def perp(inst: Inst) -> bool:
    """Everything but crypto is a trade.xyz perpetual that tracks another market: always named as such."""
    return inst.cls != "crypto"


def label(inst: Inst) -> str:
    """How a post names the instrument: "Gold perp", "S&P 500 perp", "Bitcoin"."""
    return f"{inst.name} perp" if perp(inst) else inst.name


def where(inst: Inst, price: str) -> str:
    return f"Hyperliquid's {inst.name} perpetual is at {price}" if perp(inst) else f"{inst.name} is at {price} on Hyperliquid"


def tracks(inst: Inst) -> str:
    if not perp(inst):
        return ""
    key = "index" if inst.fmt == "index" else inst.cls
    return TRACKS[key].format(name=inst.name)


def price_text(inst: Inst, v: float) -> str:
    if inst.fmt == "fx":
        return f"{v:,.{inst.decimals}f}"
    if inst.fmt == "index":
        return f"{v:,.{inst.decimals}f}"
    dec = inst.decimals if v < 1000 or inst.decimals == 0 else 0 if v >= 10000 else 2
    return f"${v:,.{dec}f}"


def pct_text(p: float) -> str:
    return f"{'+' if p > 0 else '−'}{abs(p):.1f}%" if abs(p) >= 0.95 else f"{'+' if p > 0 else '−'}{abs(p):.2f}%"


def window_words(m: Move, now: datetime) -> str:
    if m.window == "day":
        d = _ny(m.ref_at).date()
        return "since " + ("yesterday's close" if (_ny(now).date() - d).days == 1 else f"{d:%A}'s close")
    return {"1h": "in an hour", "4h": "in 4 hours", "24h": "in 24 hours"}[m.window]


def headline(g: list[Move], now: datetime) -> str:
    lead = g[0]
    verb = ("surges" if lead.up else "plunges") if lead.major else ("rises" if lead.up else "falls")
    return f"{label(lead.inst)} {verb} {abs(lead.pct):.1f}% {window_words(lead, now)}"


def caption(g: list[Move], now: datetime, checked: dict[str, bool] | None = None, hist: Any = None,
            last: dict[str, Any] | None = None, announced: list[Any] | None = None, used: dict[str, Any] | None = None) -> tuple[str, str]:
    """(html, plain). Owner, 2026-12-06: one meaningful fact in one short sentence, rounded, with no price unless the fact is a round level
    the move crossed; the card keeps every exact figure (app/newsdesk/headlines). hist: the lead's candles (headlines.History), None = the
    plain move; last: the lane's last post on the lead ({"at", "pct"}), for "extends its slide". Naming is unchanged (owner, 2026-12-04):
    a stock or index perp is the stock only when the stock's own move was seen (checked[key], stock_check), and a perpetual's price is never
    given as the market's own: levels, highs and lows name the perpetual."""
    from app.newsdesk import headlines as hl
    from app.newsdesk import moveline

    checked = checked or {}
    line = (hl.one(g[0], hist, now, last=last, checked=checked, announced=announced, used=used) if len(g) == 1
            else hl.group(g, hist, now, checked, announced=announced, used=used))
    return moveline.telegram(hl.sentence(line), SIGN)


def headline_history(reader: Any, inst: Inst, now: datetime) -> Any:
    """What a headline may claim from (app/newsdesk/headlines): hourly closes for 200 days (one request: Hyperliquid serves 5,000 candles)
    and daily candles since 2023 (pricelevels.PRE_HL_RECORD needs the history before the 2024 records). Nothing read: None."""
    from app.newsdesk import headlines as hl

    hourly = reader.candles(inst.coin, "1h", now - timedelta(days=200), now)
    daily = reader.candles(inst.coin, "1d", datetime(2023, 1, 1, tzinfo=timezone.utc), now)
    return hl.from_candles(hourly, daily, now) if (hourly or daily) else None


# Yahoo symbols for the stock and index perps (verification only: Yahoo's figures are never published, TERMINAL_UNCLEARED_MARKET_DATA)
STOCK_SYMBOL = {"SPX": "^GSPC"}
STOCK_AGREE = 0.5  # the stock moved the same way and at least half as much since its official previous close
STOCK_FRESH = timedelta(minutes=30)


async def fetch_stock_quote(symbol: str) -> Any:
    import httpx

    from app.newsdesk import sources

    async with httpx.AsyncClient() as client:
        return await sources.fetch_quote(client, symbol)


async def stock_check(g: list[Move], now: datetime) -> dict[str, bool]:
    """Owner, 2026-12-04: "Verify underlying stock movements before presenting perpetual movements as stock performance." For each stock or
    index perp in the alert: the stock's own price (Yahoo, a quote under 30 minutes old) moved the same way and at least half as much since
    its official previous close. Anything unreadable, stale or apart is not confirmed; the alert still goes, worded as the perpetual."""
    out: dict[str, bool] = {}
    for m in g:
        if m.inst.cls != "stocks":
            continue
        try:
            q = await fetch_stock_quote(STOCK_SYMBOL.get(m.inst.key, m.inst.key))
        except Exception:  # noqa: BLE001 - unreadable: not confirmed
            q = None
        prev = getattr(q, "previous_close", None) if q is not None else None
        fresh = q is not None and prev and now - q.as_of.astimezone(timezone.utc) <= STOCK_FRESH
        theirs = (q.price / prev - 1) * 100 if fresh else 0.0
        out[m.inst.key] = bool(fresh and theirs * m.pct > 0 and abs(theirs) >= STOCK_AGREE * abs(m.pct))
        logger.info("market lane: %s stock check %s (perp %+.2f%%, stock %s)", m.inst.key, "confirmed" if out[m.inst.key] else "not confirmed",
                    m.pct, f"{theirs:+.2f}%" if fresh else "unreadable or stale")
    return out


CHART_BARS = {"1h": ("1m", timedelta(hours=1)), "4h": ("5m", timedelta(hours=4)), "24h": ("15m", timedelta(hours=24))}


def chart_series(reader: Any, m: Move, now: datetime) -> list[tuple[float, float]]:
    """(unix seconds, price) for the card: the window's own Hyperliquid candles from the reference to now, the live price last. A "day"
    move runs from the previous close. [] when the candles can't be read (the card then uses the lane's own 5-minute readings)."""
    interval, span = CHART_BARS.get(m.window, ("15m", now - m.ref_at if m.ref_at else timedelta(hours=8)))
    start = min(now - span, m.ref_at) if m.ref_at else now - span
    try:
        rows = reader.candles(m.inst.coin, interval, start, now) if reader is not None else []
    except Exception:  # noqa: BLE001 - a picture never stops an alert
        rows = []
    pts = [(r["t"] / 1000, float(r["o"])) for r in rows[:1]] + [(r["T"] / 1000, float(r["c"])) for r in rows]
    pts = [p for p in pts if p[1] > 0]
    if len(pts) < 8:
        return []
    return pts + [(_ts(now), m.price)]


def level_series(reader: Any, inst: Inst, price: float, now: datetime) -> list[tuple[float, float]]:
    """The last 24 hours (15-minute Hyperliquid candles) and the live price, for a price-level card; [] when unreadable."""
    try:
        rows = reader.candles(inst.coin, "15m", now - timedelta(hours=24), now) if reader is not None else []
    except Exception:  # noqa: BLE001 - a picture never stops an alert
        rows = []
    pts = [(r["t"] / 1000, float(r["o"])) for r in rows[:1]] + [(r["T"] / 1000, float(r["c"])) for r in rows]
    pts = [p for p in pts if p[1] > 0]
    return pts + [(_ts(now), price)] if len(pts) >= 8 else []


def _fmt_t(t: float, span: float) -> str:
    d = datetime.fromtimestamp(t, timezone.utc)
    return f"{d:%d %b %H:%M}" if span > 20 * 3600 else f"{d:%H:%M}"


def _ticks(lo: float, hi: float, n: int = 4) -> list[float]:
    """About n round price levels between lo and hi (1, 2, 2.5 or 5 times a power of ten apart)."""
    import math

    span = hi - lo
    if span <= 0:
        return [lo]
    raw = span / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(s * mag for s in (1, 2, 2.5, 5, 10) if s * mag >= raw)
    first = math.ceil(lo / step) * step
    return [first + i * step for i in range(int((hi - first) / step) + 1)]


SPAN_WORDS = {"1h": "Last hour", "4h": "Last 4 hours", "24h": "Last 24 hours", "day": "Today"}


def v4_card(inst: Inst, now: datetime, *, up: bool, price: float, badge: str, sub: str, pts: list[tuple[float, float]], ref: float | None,
            ref_tag: str = "", ref_strong: bool = False, start_label: str = "", others: str = "", src: str = "", empty_text: str = "", end_label: str = "Now") -> bytes:
    """The one Price Chat Terminal card (owner, 2026-12-03: "one premium, recognizable identity" for every market alert: moves, price
    levels and statistics). Header: the asset's icon and name, a sub-line; the price and a coloured badge on the right. Then a chart panel
    across the full width with a price scale, a dashed reference line with its tag (the start of the window, or the level crossed), and
    the price now. One footer line. pts: (unix seconds, price); ref_strong: the reference is the story (a level), drawn in the move's colour."""
    from PIL import Image, ImageChops, ImageDraw

    from app.predictions.cards import GREEN, MUTED, RED, SS, TEXT, _anton, _C, _inter, _logo

    w, h = 1280, 720
    c = _C(w, h)
    col = GREEN if up else RED
    BG, PANEL, GRID = (9, 11, 13), (14, 17, 20), (30, 35, 39)
    c.img.paste(Image.new("RGB", c.img.size, BG), (0, 0))
    c.d = ImageDraw.Draw(c.img)
    pad = 56

    try:
        _logo(c, inst.key, pad + 36, 86, 36)
    except Exception:  # noqa: BLE001 - an asset without artwork still gets its card
        c.d.ellipse((pad * SS, 50 * SS, (pad + 72) * SS, 122 * SS), fill=PANEL)
    c.d = ImageDraw.Draw(c.img)
    name = inst.name.upper()
    c.text((pad + 92, 70), name, c.fit(name, 560, 60, 34), TEXT, anchor="lm")
    c.text((pad + 94, 116), sub, _inter(22, "SemiBold"), MUTED, anchor="lm")
    ptxt = price_text(inst, price)
    c.text((w - pad, 70), ptxt, c.fit(ptxt, 470, 60, 34), TEXT, anchor="rm")
    mf = _inter(26, "Bold")
    mw = c.tw(badge, mf) + 30
    c.rect((w - pad - mw, 98, w - pad, 136), tuple(int(v * 0.22) for v in col), r=10)
    c.text((w - pad - mw / 2, 117), badge, mf, col, anchor="mm")

    px0, py0, px1, py1 = pad, 166, w - pad, 640
    c.rect((px0, py0, px1, py1), PANEL, r=18)
    x0, x1, y0, y1 = px0 + 24, px1 - 118, py0 + 34, py1 - 46
    if len(pts) < 2 and empty_text:  # no price path to draw (candles unreadable): the statement itself, large, in the panel
        ef = c.fit(empty_text, x1 - x0, 120, 48)
        c.text(((px0 + px1) / 2, (py0 + py1) / 2), empty_text, ef, col, anchor="mm")
    if len(pts) >= 2:
        t0, t1 = pts[0][0], pts[-1][0]
        vals = [v for _, v in pts] + ([ref] if ref else [])
        lo, hi = min(vals), max(vals)
        padv = (hi - lo) * 0.08 or hi * 0.001
        lo_, hi_ = lo - padv, hi + padv
        X = lambda t: x0 + (x1 - x0) * ((t - t0) / (t1 - t0) if t1 > t0 else 0)  # noqa: E731
        Y = lambda v: y1 - (y1 - y0) * (v - lo_) / (hi_ - lo_)  # noqa: E731
        ny = Y(pts[-1][1])
        sy = Y(ref) if ref else -999.0
        if ref and abs(sy - ny) < 34:  # the reference tag steps away from the price-now tag instead of covering it
            sy = ny + (34 if sy >= ny else -34)
        tf = _inter(17, "Medium")
        for tv in _ticks(lo_, hi_):  # price scale on the right, faint grid; no scale label under a tag
            ty = Y(tv)
            if y0 - 2 <= ty <= y1 + 2:
                c.d.line((x0 * SS, ty * SS, x1 * SS, ty * SS), fill=GRID, width=SS)
                if abs(ty - sy) > 32 and abs(ty - ny) > 32:
                    c.text((x1 + 16, ty), price_text(inst, tv), tf, MUTED, anchor="lm")
        xy = [(X(t) * SS, Y(v) * SS) for t, v in pts]
        mask = Image.new("L", c.img.size, 0)
        ImageDraw.Draw(mask).polygon(xy + [(xy[-1][0], y1 * SS), (xy[0][0], y1 * SS)], fill=255)
        fade = Image.new("L", c.img.size, 0)
        fd = ImageDraw.Draw(fade)
        top = int(min(y for _, y in xy))
        for yy in range(top, int(y1 * SS), 2):
            fd.line((0, yy, c.img.width, yy), fill=int(70 * (1 - (yy - top) / max(1, y1 * SS - top))))
        c.img.paste(Image.new("RGB", c.img.size, col), (0, 0), ImageChops.multiply(mask, fade))
        c.d = ImageDraw.Draw(c.img)
        sf = _inter(17, "Bold")
        if ref:
            ry, xx = Y(ref) * SS, x0 * SS
            dash = col if ref_strong else (105, 112, 108)
            while xx < x1 * SS:
                c.d.line((xx, ry, min(xx + 10 * SS, x1 * SS), ry), fill=dash, width=(3 if ref_strong else 2) * SS)
                xx += 18 * SS
        c.d.line(xy, fill=col, width=5 * SS, joint="curve")
        if ref:
            stxt = ref_tag or price_text(inst, ref)
            sw = c.tw(stxt, sf) + 20
            c.rect((x1 + 8, sy - 15, x1 + 8 + sw, sy + 15), (58, 63, 66) if not ref_strong else tuple(int(v * 0.35) for v in col), r=8)
            c.text((x1 + 8 + sw / 2, sy), stxt, sf, TEXT, anchor="mm")
        ex, ey = X(pts[-1][0]), ny
        c.d.ellipse(((ex - 7) * SS, (ey - 7) * SS, (ex + 7) * SS, (ey + 7) * SS), fill=col, outline=TEXT, width=2 * SS)
        pf = _inter(18, "Bold")
        pw = c.tw(ptxt, pf) + 20
        c.rect((x1 + 8, ey - 16, x1 + 8 + pw, ey + 16), col, r=8)
        c.text((x1 + 8 + pw / 2, ey), ptxt, pf, BG, anchor="mm")
        if start_label:
            c.text((x0, py1 - 22), start_label, _inter(16, "Medium"), MUTED, anchor="lm")
            c.text((x1, py1 - 22), end_label, _inter(16, "Medium"), MUTED, anchor="rm")
    c.text((pad, 682), "PRICE CHAT TERMINAL", _anton(22), TEXT, anchor="lm")
    right = (f"{others}    " if others else "") + (src or ("Hyperliquid perpetual" if perp(inst) else "Hyperliquid")) + f"  ·  {now:%d %b %H:%M} UTC"
    c.text((w - pad, 682), right, _inter(17, "Medium"), MUTED, anchor="rm")
    return c.png()


def badge_pct(up: bool, pct: float) -> str:
    return f"{'▲' if up else '▼'} {pct_text(pct).lstrip('+−-')}"


TICKER = {"GOLD": "XAU", "SILVER": "XAG", "COPPER": "Copper", "WTI": "WTI", "BRENT": "Brent", "NATGAS": "Natural gas", "SPX": "S&P 500",
          "EURUSD": "EUR/USD", "USDJPY": "USD/JPY", "GBPUSD": "GBP/USD"}
GROUP_TITLE = {"crypto": ("Crypto falls", "Crypto rises"), "stocks": ("US stocks fall", "US stocks rise"), "metals": ("Metals fall", "Metals rise"),
               "energy": ("Energy falls", "Energy rises"), "fx": ("The dollar moves", "The dollar moves")}


def ticker_line(inst: Inst) -> str:
    t = TICKER.get(inst.key, inst.key)
    return f"{t} perpetual" if perp(inst) else t


def source_line(g: list[Move], checked: dict[str, bool] | None = None) -> str:
    """The card's footer (owner, 2026-12-04): which instrument the numbers are, where from, and what it is not."""
    checked = checked or {}
    inst = g[0].inst
    if not perp(inst):
        return f"Hyperliquid {inst.key} perpetual" if len(g) == 1 else "Hyperliquid perpetuals"
    many = len(g) > 1
    what = "Hyperliquid perpetuals (trade.xyz)" if many else f"Hyperliquid {TICKER.get(inst.key, inst.key)} perpetual (trade.xyz)"
    if inst.cls == "stocks":
        if all(checked.get(m.inst.key) for m in g):
            return f"{what} · move confirmed against the stock's official previous close" if not many else f"{what} · moves confirmed against the stocks"
        tail = "the shares, not official stock prices" if many else (
            f"the {inst.name}, not the official index level" if inst.fmt == "index" else f"{inst.name} shares, not the official stock price")
        return f"{what} · {'track' if many else 'tracks'} {tail}"
    tail = {"metals": "spot prices, not official benchmarks" if many else f"spot {inst.name.lower()}, not an official benchmark",
            "energy": "futures, not official settlements" if many else "the futures market, not the official settlement",
            "fx": "exchange rates, not official fixings" if many else "the exchange rate, not an official fixing"}.get(inst.cls, "another market")
    return f"{what} · {'track' if many else 'tracks'} {tail}"


def _points(series: list[tuple[float, float]] | None, spark: list[float] | None = None) -> list[tuple[float, float]]:
    pts = list(series or [])
    if len(pts) < 8 and spark and len(spark) >= 8:
        pts = [(float(i), v) for i, v in enumerate(spark)]
    return pts if len(pts) >= 8 else []


def card(g: list[Move], now: datetime, spark: list[float] | None = None, series: list[tuple[float, float]] | None = None,
         more: list[list[tuple[float, float]]] | None = None, checked: dict[str, bool] | None = None) -> bytes:
    """A move alert on the new card (movecard, owner 2026-12-04): one asset large, or several in rows (more: the other assets' series, in
    g's order). The window's real price path; the move as the largest thing on the card."""
    from app.newsdesk import movecard

    lead = g[0]
    window = SPAN_WORDS.get(lead.window, window_words(lead, now))

    def row(m: Move, pts: list[tuple[float, float]]) -> "movecard.Row":
        return movecard.Row(m.inst.key, m.inst.name, ticker_line(m.inst), m.pct, price_text(m.inst, m.price), price_text(m.inst, m.ref) if m.ref else "", pts)

    src = source_line(g, checked)
    if len(g) == 1:
        return movecard.single(row(lead, _points(series, spark)), window, src, now)
    others = list(more or [])
    rows = [row(lead, _points(series, spark))] + [row(m, _points(others[i] if i < len(others) else None)) for i, m in enumerate(g[1:4])]
    rows.sort(key=lambda r: -abs(r.pct))
    return movecard.combined(rows, GROUP_TITLE.get(lead.inst.cls, ("Markets fall", "Markets rise"))[0 if not lead.up else 1], window, src, now)


def spark_of(state: dict[str, Any], key: str, since: datetime) -> list[float]:
    return [px for t, px in state.get("hist", {}).get(key) or [] if t >= _ts(since)]


# --- the pass ------------------------------------------------------------------------------------------------------------------------------


def paused(state: dict[str, Any], inst: Inst, now: datetime) -> str:
    cp = (state.get("class_pause") or {})
    if cp.get("all"):
        return f"the market lane is paused: {cp['all']}"
    if cp.get(inst.cls):
        return f"{CLASSES[inst.cls]} paused: {cp[inst.cls]}"
    hold = (state.get("hold") or {}).get(inst.key)
    if hold and hold["until"] > _ts(now):
        return f"held for a data problem: {hold['why']}"
    return ""


def _log(state: dict[str, Any], now: datetime, what: str, **kw: Any) -> None:
    state["log"] = [*(state.get("log") or []), {"at": now.isoformat(), "what": what, **kw}][-80:]


def posts_24h(db: Session, now: datetime) -> int:
    return int(db.scalar(select(func.count()).select_from(NdTelegramPost).where(NdTelegramPost.status.in_(("delivered", "publishing", "uncertain")),
                                                                                 NdTelegramPost.created_at >= now - timedelta(days=1))) or 0)


async def tick(db: Session, settings: Any, client: Any, now: datetime | None = None, *, reader: Any = None,
               sleep: Callable[[float], Any] = asyncio.sleep) -> dict[str, Any]:
    now = now or utcnow()
    m = mode(settings)
    out: dict[str, Any] = {"mode": m, "sent": []}
    if m == "off":
        return out
    try:
        stuck = sweep_stuck(db, now)
        if stuck:
            out["stuck"] = [e.id for e in stuck]
            await _alert_stuck(db, stuck, now)
    except Exception as e:  # noqa: BLE001 - the sweeper never stops the lane
        db.rollback()
        logger.warning("market lane: stuck-event sweep failed (%s)", type(e).__name__)
    if (stop := gate.stop_reason(db, "market-lane")):  # the publish gate's stop, and the Terminal's pause holds this lane too (owner, 12-05)
        out["skipped"] = stop
        return out
    reader = reader or Reader()
    row = state_row(db)
    state = dict(row.state or {})
    prices = await asyncio.to_thread(reader.ctxs)
    if not prices:
        out["skipped"] = "no prices from Hyperliquid"
        return out
    record(state, prices, now)
    if m == "live":  # 2026-12-03: the morning's preview alerts (owner DM only) blocked the BTC crash on the channel as "already posted"
        state.setdefault("live_since", LIVE_SINCE_FIRST if now.timestamp() >= LIVE_SINCE_FIRST else _ts(now))
    else:
        state.pop("live_since", None)
    active = [k for k, i in INSTRUMENTS.items() if not paused(state, i, now)]
    budget = [3]  # calibrations per pass (each reads up to 3 candle series)
    first, problems = await asyncio.to_thread(measure, state, reader, prices, now, budget, active)
    lvm, lv_keys, lv_first = _levels_first(settings, state, prices, active, now)
    second: dict[str, dict[str, float]] = {}
    if first or lv_first:
        await sleep(LANE_CONFIRM)
        second = await asyncio.to_thread(reader.ctxs)
    if first:
        first, more = confirm(first, second)
        problems.update(more)
        if first and str(getattr(settings, "intel_investigate", "off") or "off") != "off":  # a case per confirmed move (own session; never
            from app.intel.investigate import offer_lane_moves  # changes what this lane posts; errors are swallowed there)

            offer_lane_moves(db, settings, first, now)
    holds = dict(state.get("hold") or {})
    for key, why in problems.items():
        holds[key] = {"until": _ts(now + HOLD_FOR), "why": why}
        _log(state, now, "held", asset=key, why=why)
    state["hold"] = holds
    moves, dropped = screen(state, first, now)
    cards = channel_cards(db, now)  # owner, 2026-12-05: the channel's cards from both lanes, so the market lane can't repeat the desk's (or its own)
    for mv in [x for x in moves if card_repeat(cards, x.inst.coin or x.inst.key, x.price, x.up)]:
        dropped.append((mv, card_repeat(cards, mv.inst.coin or mv.inst.key, mv.price, mv.up)))
    moves = [x for x in moves if not card_repeat(cards, x.inst.coin or x.inst.key, x.price, x.up)]
    for mv, why in dropped:
        _log(state, now, "repeat", asset=mv.inst.key, pct=round(mv.pct, 2), why=why)
    if lvm == "live":  # the levels format replaces percent posts on its markets; wild (major) moves keep their percentage
        for mv in [x for x in moves if not x.major and x.inst.key in lv_keys]:
            _log(state, now, "levels format", asset=mv.inst.key, pct=round(mv.pct, 2), why="announced as a price level instead")
        moves = [x for x in moves if x.major or x.inst.key not in lv_keys]
    gather = dict(state.get("gather") or {})
    seen_groups: set[str] = set()
    channel = m != "preview"
    for g in group(moves):
        lead = g[0]
        major = any(x.major for x in g)
        gk = f"{lead.inst.cls}:{'up' if lead.up else 'down'}"
        seen_groups.add(gk)
        # owner, 2026-12-03 (news-first): about three routine alerts a day, a couple more only for major moves; correlated moves combined
        # owner, 2026-12-04: and never more than CHANNEL_SHARE of the channel's last 24 hours
        why = _budget(state, now, major, channel_counts(db, now))
        if why:
            _log(state, now, "budget", asset=lead.inst.key, pct=round(lead.pct, 2), why=why)
            continue
        if gk not in gather:
            gather[gk] = _ts(now)
        if _ts(now) - gather[gk] < GATHER.total_seconds():
            _log(state, now, "gathering", asset=lead.inst.key, pct=round(lead.pct, 2), why=f"waiting {int(GATHER.total_seconds() // 60)} min for related moves")
            continue
        if channel and (wait := _backoff(state, now)):  # no new event while Telegram refuses: the move waits (owner, 2026-12-04)
            _log(state, now, "delivery backoff", asset=lead.inst.key, pct=round(lead.pct, 2), why=wait)
            continue
        gather.pop(gk, None)
        sent = await _publish(db, settings, client, state, g, now, reader=reader, retry_key=f"move:{gk}")
        if sent is not None:
            out["sent"].append(sent)
            _count_post(state, now, major, {lead.inst.cls: (lead.up, [x.inst.key for x in g])})
            for x in g:
                state.setdefault("last", {})[x.inst.key] = {"at": _ts(now), "pct": x.pct, "window": x.window, "price": x.price}
                state.setdefault("posted", {})[x.inst.key] = [t for t in state.get("posted", {}).get(x.inst.key, []) if t >= _ts(now - timedelta(days=1))] + [_ts(now)]
    state["gather"] = {k: v for k, v in gather.items() if k in seen_groups}
    if lvm != "off":
        try:
            out["levels"] = await _levels(db, settings, client, state, reader, lv_first, second, now)
        except Exception as e:  # noqa: BLE001 - the levels format never stops the lane
            logger.warning("market lane: levels pass failed (%s)", type(e).__name__)
    out["alerts"] = await _delivery_alerts(db, state, now)
    try:
        out["stats"] = await asyncio.to_thread(draft_stats, db, state, reader, now)
    except Exception as e:  # noqa: BLE001 - statistics never stop alerts
        logger.warning("market lane: statistics not drafted (%s)", type(e).__name__)
    row.state = state
    db.commit()
    out["checked"] = len(active)
    out["held"] = list(problems)
    open_now = sum(1 for k in active if is_open(INSTRUMENTS[k], now))
    logger.info("market lane pass: mode=%s open=%d/%d moves=%d held=%s repeats=%d sent=%d stats=%s", m, open_now, len(active), len(moves),
                ",".join(problems) or "-", len(dropped), len(out["sent"]), out.get("stats", 0))
    return out


def _event(db: Session, g: list[Move], now: datetime, htm: str, plain: str) -> NdEvent:
    lead = g[0]
    key = f"lane:{lead.inst.key}:{lead.window}:{'up' if lead.up else 'down'}:{now:%Y%m%d%H%M}"
    ev = NdEvent(key=key, kind="market", title=plain.split("\n")[0][:300], headline=plain.split("\n")[0][:300], summary=plain[:2000], topic="lane",
                 label="BREAKING" if lead.major else "", evidence="two readings", category=lead.inst.cls, virality=0.0,
                 sources=[{"name": "Hyperliquid", "url": "https://app.hyperliquid.xyz/"}],
                 facts={"lane": True, "major": lead.major, "assets": [x.inst.key for x in g],
                        "moves": [{"asset": x.inst.key, "coin": x.inst.coin, "window": x.window, "pct": round(x.pct, 3), "price": x.price, "ref": x.ref,
                                   "ref_at": x.ref_at.isoformat(), "line": x.line, "typical": x.typical, "major": x.major, "extension": x.extension} for x in g],
                        "data_source": "Hyperliquid oracle (two readings)", "html": htm},
                 status="lane", first_seen=now, released_at=now, why=f"market lane: {'major' if lead.major else 'significant'} move",
                 x_status="tg_only", x_note="market lane: Telegram only", tg_status="sending")
    db.add(ev)
    db.flush()
    return ev


async def _publish(db: Session, settings: Any, client: Any, state: dict[str, Any], g: list[Move], now: datetime, reader: Any = None,
                   retry_key: str = "") -> dict[str, Any] | None:
    checked = await stock_check(g, now)
    try:
        hist = await asyncio.to_thread(headline_history, reader, g[0].inst, now) if reader is not None else None
    except Exception as e:  # noqa: BLE001 - a headline never holds an alert: without history it is the plain move
        logger.warning("market lane: headline history for %s not read (%s)", g[0].inst.key, type(e).__name__)
        hist = None
    key = g[0].inst.key
    told = announced_levels(state, key, now)
    used: dict[str, Any] = {}
    htm, plain = caption(g, now, checked, hist=hist, last=(state.get("last") or {}).get(key), announced=told, used=used)
    series = await asyncio.to_thread(chart_series, reader, g[0], now)
    more = [await asyncio.to_thread(chart_series, reader, m, now) for m in g[1:4]]
    png = card(g, now, spark_of(state, g[0].inst.key, now - (WSPAN.get(g[0].window) or timedelta(hours=8))), series, more, checked)
    try:
        ev = _reuse(db, state, retry_key, _event(db, g, now, htm, plain))
        if checked:
            ev.facts = {**(ev.facts or {}), "stock_check": checked}
        db.commit()
    except IntegrityError:
        db.rollback()
        return None
    out = await _deliver(db, client, state, ev, htm, plain, png, now, channel=mode(settings) != "preview", writer="market-lane",
                         log={"asset": g[0].inst.key, "pct": round(g[0].pct, 2)}, retry_key=retry_key)
    if out is not None and used.get("level"):  # owner, 2026-12-06: the level is told once per move, then not again nearby
        hl_levels = state.setdefault("hl_levels", {})
        hl_levels[key] = [x for x in hl_levels.get(key, []) if _ts(now) - float(x[0]) < 2 * 86400] + [[_ts(now), *used["level"]]]
    return out


def announced_levels(state: dict[str, Any], key: str, now: datetime) -> list[Any]:
    """Levels already told on this asset: the lane's own headlines (state hl_levels) and price-level posts (pricelevels lv posts)."""
    mine = list((state.get("hl_levels") or {}).get(key) or [])
    posts = list((((state.get("lv") or {}).get("assets") or {}).get(key) or {}).get("posts") or [])
    return [x for x in mine + posts if isinstance(x, (list, tuple)) and len(x) >= 3]


def _reuse(db: Session, state: dict[str, Any], retry_key: str, fresh: NdEvent) -> NdEvent:
    """The event a failed send left for this same move, refreshed with the new figures and sent again, instead of a new event every try
    (owner, 2026-12-04: 33 'held' events in two hours on 12-03). `fresh` (flushed, not committed) is dropped then; otherwise it is the event."""
    retry = (state.get("delivery") or {}).get("retry") or {}
    old = db.get(NdEvent, int(retry["event"])) if retry_key and retry.get("key") == retry_key and retry.get("event") else None
    if old is None or old.tg_status != "failed" or old.id == fresh.id:
        return fresh
    db.delete(fresh)
    for k in ("title", "headline", "summary", "label", "category", "facts", "why"):
        setattr(old, k, getattr(fresh, k))
    old.released_at, old.tg_status, old.tg_note = fresh.released_at, "sending", "retried after a failed send"
    db.flush()
    return old


async def _deliver(db: Session, client: Any, state: dict[str, Any], ev: NdEvent, htm: str, plain: str, png: bytes, now: datetime, *,
                   channel: bool, writer: str, log: dict[str, Any], retry_key: str = "") -> dict[str, Any] | None:
    """A lane event to the owner's chat (channel=False: preview) or to the channel. On the channel (owner, 2026-12-04): a rights check or
    send that fails marks the event 'failed' and backs the lane off (_delivery_failed); a send Telegram may have taken is 'uncertain',
    counted as posted and never resent; a delivered post clears the failure."""
    from app import alerts
    from app.newsdesk import telegram as tgl

    if (held := gate.may_publish(db, lane="market-lane", platform="telegram", now=now)).check:  # the publish gate's stop and pause
        tgl_mark(ev, "held", "emergency stop" if held.check == gate.STOP else held.reason)
        db.commit()
        return None
    if not channel:
        chat = alerts.owner_chat(db)
        if not chat or client is None:
            tgl_mark(ev, "preview", "no owner chat linked: logged only")
            db.commit()
            _log(state, now, "preview (logged)", **log, text=plain)
            return {"event": ev.id, "preview": False}
        try:
            await client.send_photo(chat, png, caption="🔎 PREVIEW (not in the channel)\n" + htm, html=True, silent=True)
            tgl_mark(ev, "preview", f"sent to the owner's chat {chat}")
        except Exception as e:  # noqa: BLE001
            tgl_mark(ev, "preview", f"preview not delivered: {type(e).__name__}")
        db.commit()
        _log(state, now, "preview", **log, event=ev.id)
        return {"event": ev.id, "preview": True}
    from app.members.telegram_missions import channel_handle

    handle = channel_handle(db)
    if not handle or client is None:
        tgl_mark(ev, "held", "no announcement channel")
        db.commit()
        return None
    try:
        rights, problem = await tgl.bot_rights(client, handle)
        no_right = rights is None  # Telegram answered: the bot may not post there (a setting only the owner can fix)
    except Exception as e:  # noqa: BLE001 - Telegram unreachable: a failure like any other, never an event left in 'sending'
        rights, problem, no_right = None, f"Telegram rights check failed ({type(e).__name__}: {str(e)[:160]})", False
    if rights is None:
        tgl_mark(ev, "failed", problem)
        db.commit()
        _delivery_failed(state, now, problem, rights=no_right, event=ev.id, retry_key=retry_key)
        _log(state, now, "not delivered", **log, event=ev.id, why=problem)
        return None
    s = tgl.settings_row(db)
    message = {"link": f"lane:{ev.id}", "title": ev.title, "headline": ev.headline, "plain": plain, "html": htm, "source": "Hyperliquid", "sources": ev.sources,
               "fingerprint": f"lane:{ev.key}"[:64], "writer": writer, "card": png, "label": ev.label, "evidence": ev.evidence}
    err = ""
    try:
        post = await tgl.send(db, s, client, message, handle, rights, now, lane="market-lane")  # the publish gate again, at the send
    except Exception as e:  # noqa: BLE001
        db.rollback()
        post, err = None, f"send failed ({type(e).__name__}: {str(e)[:160]})"
    if post is None:
        claim = db.scalar(select(NdTelegramPost).where(NdTelegramPost.story_link == f"lane:{ev.id}").order_by(NdTelegramPost.id.desc()))
        if claim is not None and claim.status in ("uncertain", "publishing"):  # Telegram may have posted it: never resent
            why = f"Telegram didn't confirm the send ({(claim.error or 'no answer')[:160]}): never resent, check the channel"
            tgl_mark(ev, "uncertain", why)
            ev.tg_post_id = claim.id
            db.commit()
            _delivery_failed(state, now, why, rights=False)
            _log(state, now, "uncertain", **log, event=ev.id, why=why)
            return {"event": ev.id, "uncertain": True}
        refused = message.get("refused")
        if refused is not None and refused.check in (gate.STOP, gate.PAUSED):  # switched on during this pass
            tgl_mark(ev, "held", "emergency stop" if refused.check == gate.STOP else refused.reason)
            db.commit()
            return None
        why = err or (refused.reason if refused is not None else "") or (s.state or {}).get("problem") or "not delivered"
        tgl_mark(ev, "failed", why)
        db.commit()
        _delivery_failed(state, now, why, rights=False, event=ev.id, retry_key=retry_key)
        _log(state, now, "not delivered", **log, event=ev.id, why=why)
        return None
    ev.tg_status, ev.tg_post_id, ev.tg_message_id, ev.tg_note = "delivered", post.id, post.message_id, ""
    db.commit()
    state.pop("delivery", None)
    _log(state, now, "posted", **log, event=ev.id, message=post.message_id)
    logger.info("market lane POSTED %s message %s", " ".join(f"{k}={v}" for k, v in log.items()), post.message_id)
    return {"event": ev.id, "message": post.message_id}


# --- price levels (app/newsdesk/pricelevels: the Watcher Guru format, TERMINAL_LEVELS_FORMAT) ----------------------------------------------------


def _levels_first(settings: Any, state: dict[str, Any], prices: dict[str, dict[str, float]], active: list[str],
                  now: datetime) -> tuple[str, list[str], list[tuple[str, float, bool]]]:
    """The first reading for the levels format: markets that are open, not paused and whose traded price agrees with the oracle."""
    from app.newsdesk import pricelevels as pl

    lvm = pl.mode(settings)
    if lvm == "off":
        return lvm, [], []
    keys = [k for k in pl.keys_for(settings) if k in active and is_open(INSTRUMENTS[k], now)]
    return lvm, keys, pl.first_reading(state.setdefault("lv", {}), _level_prices(prices, keys), keys)


def _level_prices(prices: dict[str, dict[str, float]], keys: list[str]) -> dict[str, float]:
    out = {}
    for k in keys:
        p = prices.get(INSTRUMENTS[k].coin)
        if p and p["oracle"] > 0 and abs(p["mark"] / p["oracle"] - 1) <= MARK_TOLERANCE:
            out[k] = p["oracle"]
    return out


def level_history(reader: Any, inst: Inst, now: datetime) -> tuple[list[tuple[float, float]], list[tuple[float, float, float]]]:
    """What the wording may claim from: hourly closes for 8 days, daily highs and lows for 400 (Hyperliquid candles)."""
    hourly = [((k["T"] + 1) / 1000, k["c"]) for k in reader.candles(inst.coin, "1h", now - timedelta(days=8), now) if k["T"] / 1000 <= _ts(now)]
    daily = [(k["t"] / 1000, k.get("h", k["c"]), k.get("l", k["c"])) for k in reader.candles(inst.coin, "1d", now - timedelta(days=400), now)]
    return hourly, daily


async def _levels(db: Session, settings: Any, client: Any, state: dict[str, Any], reader: Any, cands: list[tuple[str, float, bool]],
                  second: dict[str, dict[str, float]], now: datetime) -> dict[str, Any]:
    from app.newsdesk import pricelevels as pl

    lv = state.setdefault("lv", {})
    out: dict[str, Any] = {"crossed": [], "sent": []}
    held = pl.second_reading(lv, cands, _level_prices(second, [k for k, _, _ in cands])) if cands else []
    for key, level, up, px in held:
        inst = INSTRUMENTS[key]
        why = pl.screen(lv, key, level, now)
        if why:
            _log(state, now, "level repeat", asset=key, level=level, up=up, why=why)
            continue
        ref, _ = await asyncio.to_thread(reference, state, reader, inst, "24h", now)
        chg = (px / ref - 1) * 100 if ref else None
        weak = pl.weak(inst, up, chg)
        if weak:
            _log(state, now, "level weak", asset=key, level=level, up=up, why=weak + " (only alongside another market)")
        hourly, daily = await asyncio.to_thread(level_history, reader, inst, now)
        it = pl.item(inst, level, up, px, chg, pl.context(key, level, up, px, now, hourly, daily), now, weak=bool(weak))
        out["crossed"].append(it["phrase"])
        _log(state, now, f"level {pl.enqueue(lv, it)}", asset=key, level=level, up=up, text=it["phrase"])
    if pl.channel(settings) and (wait := _backoff(state, now)):  # held crosses wait in the queue; no new event while Telegram refuses
        if lv.get("queue"):
            _log(state, now, "delivery backoff", why=wait)
        return out
    for g in pl.due(lv, now):
        # owner, 2026-12-04: price levels share the lane's one budget and its class rules (a level the same way as a market post within
        # CORRELATED is that story; the other way within REBOUND is a rebound), so a crash is one post, not a percent post and levels
        kept = []
        for x in g:
            cb = class_block(state, INSTRUMENTS[x["key"]].cls, bool(x["up"]), False, now, levels=True)
            if cb:
                _log(state, now, "level consolidated", asset=x["key"], level=x["level"], up=x["up"], why=cb)
            else:
                kept.append(x)
        if not any(not x.get("weak") for x in kept):
            continue
        why = _budget(state, now, False, channel_counts(db, now))
        if why:
            _log(state, now, "level budget", asset=kept[0]["key"], level=kept[0]["level"], up=kept[0]["up"], why=why)
            continue
        sent = await _publish_levels(db, settings, client, state, kept, now, reader=reader)
        if sent is not None:
            pl.mark_posted(lv, kept, now)
            out["sent"].append(sent)
            classes: dict[str, tuple[bool, list[str]]] = {}
            for x in kept:
                classes.setdefault(INSTRUMENTS[x["key"]].cls, (bool(x["up"]), []))[1].append(x["key"])
            _count_post(state, now, False, classes)
    return out


async def _publish_levels(db: Session, settings: Any, client: Any, state: dict[str, Any], g: list[dict[str, Any]], now: datetime,
                          reader: Any = None) -> dict[str, Any] | None:
    from app.newsdesk import pricelevels as pl

    htm, plain = pl.compose(g)
    lead = INSTRUMENTS[g[0]["key"]]
    series = await asyncio.to_thread(level_series, reader, lead, float(g[0]["price"]), now)
    png = pl.card(g, now, series)
    head = plain.split("\n")[0]
    key = f"level:{'+'.join(x['key'] for x in g)}:{g[0]['level']:g}:{'up' if g[0]['up'] else 'down'}:{now:%Y%m%d%H%M}"[:200]
    ev = NdEvent(key=key, kind="market", title=head[:300], headline=head[:300], summary=plain[:2000], topic="lane", label="", evidence="two readings",
                 category=INSTRUMENTS[g[0]["key"]].cls, virality=0.0, sources=[{"name": "Hyperliquid", "url": "https://app.hyperliquid.xyz/"}],
                 facts={"lane": True, "format": "levels", "major": False, "assets": [x["key"] for x in g], "levels": g,
                        "data_source": "Hyperliquid oracle (two readings)", "html": htm},
                 status="lane", first_seen=now, released_at=now, why="market lane: price level", x_status="tg_only", x_note="market lane: Telegram only",
                 tg_status="sending")
    rkey = f"level:{'+'.join(x['key'] for x in g)}:{'up' if g[0]['up'] else 'down'}"
    try:
        db.add(ev)
        db.flush()
        ev = _reuse(db, state, rkey, ev)
        db.commit()
    except IntegrityError:
        db.rollback()
        return None
    return await _deliver(db, client, state, ev, htm, plain, png, now, channel=pl.channel(settings), writer="market-lane-levels",
                          log={"asset": g[0]["key"], "level": g[0]["level"], "up": g[0]["up"]}, retry_key=rkey)


def tgl_mark(ev: NdEvent, status: str, note: str) -> None:
    ev.tg_status, ev.tg_note = status, note[:300]


# --- delivery failures (owner, 2026-12-04: "Fix delivery failures, stuck events, permission alerts and retry storms") ------------------------


def _delivery_failed(state: dict[str, Any], now: datetime, why: str, *, rights: bool, event: int | None = None, retry_key: str = "") -> None:
    """A rights check or send failed: back off BACKOFF_FIRST, doubling each failure in a row up to BACKOFF_MAX. The failed event is kept
    for the retry (_reuse), so a refused channel never makes a new event every pass."""
    d = dict(state.get("delivery") or {})
    n = int(d.get("fails") or 0) + 1
    wait = min(BACKOFF_MAX, BACKOFF_FIRST * (2 ** (n - 1)))
    d.update(fails=n, until=_ts(now + wait), problem=why[:300], rights=bool(rights), since=d.get("since") or _ts(now), last_at=_ts(now))
    if event is not None and retry_key:
        d["retry"] = {"key": retry_key, "event": event}
    state["delivery"] = d
    _log(state, now, "backoff", why=f"{n} failed {'try' if n == 1 else 'tries'} in a row: next try in {int(wait.total_seconds() // 60)} min", problem=why[:160])


def _backoff(state: dict[str, Any], now: datetime) -> str:
    """Why the lane mustn't try the channel now ("" = it may)."""
    d = state.get("delivery") or {}
    until = float(d.get("until") or 0)
    if until <= _ts(now):
        return ""
    return f"delivery failing ({str(d.get('problem') or '')[:120]}): next try at {datetime.fromtimestamp(until, timezone.utc):%H:%M} UTC"


def sweep_stuck(db: Session, now: datetime) -> list[NdEvent]:
    """Lane events left in 'sending' for STUCK_SENDING (the sender stopped mid-send: 12-03's event 1774): 'delivered' when the channel post
    is on record, else 'uncertain'. Never resent. Returns the uncertain ones (to tell the owner)."""
    rows = list(db.scalars(select(NdEvent).where(NdEvent.topic == "lane", NdEvent.tg_status == "sending", NdEvent.released_at <= now - STUCK_SENDING)))
    out = []
    for ev in rows:
        post = db.scalar(select(NdTelegramPost).where(NdTelegramPost.story_link == f"lane:{ev.id}", NdTelegramPost.status == "delivered"))
        if post is not None:
            ev.tg_status, ev.tg_post_id, ev.tg_message_id, ev.tg_note = "delivered", post.id, post.message_id, "confirmed from the channel post's record"
            continue
        tgl_mark(ev, "uncertain", f"stuck in 'sending' over {int(STUCK_SENDING.total_seconds() // 60)} minutes (the sender stopped): never resent, check the channel")
        out.append(ev)
    if rows:
        db.commit()
    return out


async def _alert_stuck(db: Session, stuck: list[NdEvent], now: datetime) -> int:
    from app import alerts

    ids = ",".join(str(e.id) for e in stuck[:8])
    lines = [f"⚠️ Market alerts: {len(stuck)} alert{'s' if len(stuck) != 1 else ''} stuck mid-send, now marked uncertain (never resent):"]
    lines += [f"- #{e.id} \"{(e.headline or '')[:100]}\"" for e in stuck[:8]]
    return int(await alerts.notify_owner(db, f"newsdesk:market-lane:uncertain:{ids}", "\n".join(lines) + "\nCheck the channel and Admin > Terminal.", now=now))


async def _delivery_alerts(db: Session, state: dict[str, Any], now: datetime) -> int:
    """ONE owner alert when the bot has no right to post (at once) or sends keep failing (DELIVERY_ALERT_AFTER in a row), and one when
    alerts go out again. Never raises."""
    from app import alerts

    try:
        d = state.get("delivery") or {}
        if d and (d.get("rights") or int(d.get("fails") or 0) >= DELIVERY_ALERT_AFTER) and not state.get("delivery_alerted"):
            state["delivery_alerted"] = _ts(now)
            fails = int(d.get("fails") or 0)
            until = datetime.fromtimestamp(float(d.get("until") or 0), timezone.utc)
            text = (f"🚨 Market alerts are not reaching the channel: {str(d.get('problem') or 'not delivered')[:300]}\n"
                    f"{fails} failed {'try' if fails == 1 else 'tries'} in a row; the lane backs off (next try {until:%H:%M} UTC) and makes no new "
                    "posts meanwhile. You'll hear once when alerts go out again.")
            return int(await alerts.notify_owner(db, DELIVERY_ALERT, text, now=now, cooldown=False, open_=True))
        if not d and state.get("delivery_alerted"):
            state.pop("delivery_alerted", None)
            if await alerts.notify_owner(db, f"{DELIVERY_ALERT}:recovered", "✅ Market alerts reach the channel again.", now=now, cooldown=False):
                alerts._close(db, DELIVERY_ALERT)
                return 1
        return 0
    except Exception as e:  # noqa: BLE001 - an alert never breaks the lane
        logger.warning("market lane: delivery alert failed (%s)", type(e).__name__)
        db.rollback()
        return 0


# --- statistics (owner approval) ------------------------------------------------------------------------------------------------------------


def session_closes(reader: Any, inst: Inst, now: datetime) -> list[tuple[date, float]]:
    """Completed session closes: crypto at 00:00 UTC (daily candles); US stocks at 16:00 New York; futures and FX at 17:00 New York (from
    hourly candles, so the close is the market's own, not the perpetual's midnight)."""
    if inst.hours == "crypto":
        rows = reader.candles(inst.coin, "1d", now - timedelta(days=400), now)
        return [(datetime.fromtimestamp(k["t"] / 1000, timezone.utc).date(), k["c"]) for k in rows if k["T"] / 1000 < _ts(now)]
    end_hour = 16 if inst.hours == "us_cash" else 17
    rows = reader.candles(inst.coin, "1h", now - timedelta(days=205), now)
    out = []
    for k in rows:
        close_at = datetime.fromtimestamp((k["T"] + 1) / 1000, timezone.utc).astimezone(NEW_YORK)
        if close_at.minute == 0 and close_at.hour == end_hour and close_at.weekday() < 5 and close_at.date().isoformat() not in US_HOLIDAYS \
                and k["T"] / 1000 < _ts(now):
            out.append((close_at.date(), k["c"]))
    return out


def stats_for(inst: Inst, closes: list[tuple[date, float]]) -> list[dict[str, Any]]:
    """Verified statistics from the latest completed session: the biggest one-session move since a date (at least 30 sessions back), and a
    streak of 5+ sessions in one direction (the longest since a date). Only from closes in hand; the window is named."""
    if len(closes) < 40:
        return []
    rets = [(closes[i][0], (closes[i][1] / closes[i - 1][1] - 1) * 100) for i in range(1, len(closes)) if closes[i - 1][1] > 0]
    day, r = rets[-1]
    out = []
    prior = [(d, x) for d, x in rets[:-1] if (x > 0) == (r > 0) and abs(x) >= abs(r)]
    since = prior[-1][0] if prior else None
    back = len(rets) - 1 - (rets.index(next(p for p in rets if p[0] == since)) if since else -1)
    if back >= 30:
        word = "gain" if r > 0 else "drop"
        what = f"since {since:%d %B %Y}".replace(" 0", " ") if since else f"in the {len(rets)} sessions of Hyperliquid data"
        who = f"Hyperliquid's {inst.name} perpetual" if perp(inst) else f"{inst.name} on Hyperliquid"
        body = f"{who} closed {pct_text(r)} on {day:%d %B}, its biggest one-day {word} {what}.".replace(" 0", " ")
        out.append({"type": "biggest", "day": day.isoformat(), "pct": round(r, 2), "since": since.isoformat() if since else None, "sessions": back,
                    "headline": f"{label(inst)}: biggest one-day {word} {what}", "body": f"{body} {tracks(inst)}".strip()})
    n = 0
    for _, x in reversed(rets):
        if (x > 0) == (r > 0) and x != 0:
            n += 1
        else:
            break
    if n >= 5:
        runs, cur, last_dir, longest_since = [], 0, None, None
        for d, x in rets[:-n]:
            if last_dir is None or (x > 0) == last_dir:
                cur += 1
            else:
                runs.append((d, cur, last_dir))
                cur = 1
            last_dir = x > 0
        prev = [d for d, k, up in runs if up == (r > 0) and k >= n]
        longest_since = prev[-1] if prev else None
        word = "up" if r > 0 else "down"
        tail = f"the longest such run since {longest_since:%d %B %Y}".replace(" 0", " ") if longest_since else f"the longest in the {len(rets)} sessions of Hyperliquid data"
        out.append({"type": "streak", "day": day.isoformat(), "sessions": n, "since": longest_since.isoformat() if longest_since else None,
                    "headline": f"{label(inst)}: {n} {word} days in a row",
                    "body": f"{(f'Hyperliquid' + chr(39) + f's {inst.name} perpetual') if perp(inst) else f'{inst.name} on Hyperliquid'} has closed {word} {n} sessions in a row, {tail}. {tracks(inst)}".strip()})
    return out


def draft_stats(db: Session, state: dict[str, Any], reader: Any, now: datetime, per_pass: int = 2) -> int:
    """Draft today's statistics for a few markets per pass (after each market's close). They wait for the owner in the Terminal."""
    done = dict(state.get("stats_day") or {})
    made = 0
    for key, inst in INSTRUMENTS.items():
        if per_pass <= 0:
            break
        close_day = (now - STATS_AFTER).date() if inst.hours == "crypto" else (_ny(now - STATS_AFTER) - timedelta(hours=16 if inst.hours == "us_cash" else 17)).date()
        if done.get(key) == close_day.isoformat():
            continue
        per_pass -= 1
        done[key] = close_day.isoformat()
        closes = session_closes(reader, inst, now)
        for st in stats_for(inst, closes):
            k = f"lanestat:{key}:{st['type']}:{st['day']}"
            if db.scalar(select(NdEvent.id).where(NdEvent.key == k)) is not None:
                continue
            db.add(NdEvent(key=k, kind="data", title=st["headline"][:300], headline=st["headline"][:300], summary=st["body"], topic="lane_stat", label="",
                           evidence="session closes", category=inst.cls, virality=0.0, sources=[{"name": "Hyperliquid", "url": "https://app.hyperliquid.xyz/"}],
                           facts={"lane": True, "stat": st, "asset": key, "coin": inst.coin, "data_source": "Hyperliquid session closes"}, status="lane_stat",
                           first_seen=now, released_at=None, why="statistic: waiting for the owner's approval", x_status="tg_only",
                           x_note="market lane: Telegram only", tg_status="approval"))
            made += 1
    state["stats_day"] = done
    db.flush()
    return made


def stat_caption(ev: NdEvent) -> tuple[str, str]:
    """The statistic as drafted, worded like every market alert (owner, 2026-12-03): a perp is "Gold on Hyperliquid", once, without the
    separate tracking sentence. The figures are the drafted ones (approve_stat re-checks them before this is posted)."""
    st = (ev.facts or {}).get("stat") or {}
    head, body = str(st.get("headline") or ev.headline), str(st.get("body") or ev.summary)
    inst = INSTRUMENTS.get(str((ev.facts or {}).get("asset")))
    if inst is not None and perp(inst):
        if tracks(inst):
            body = body.replace(" " + tracks(inst), "").strip()
        body = body.replace(f"Hyperliquid's {inst.name} perpetual", f"{inst.name} on Hyperliquid")
        head = head.replace(label(inst), inst.name, 1)
    return f"<b>{_esc(head)}</b>\n{_esc(body)}\n\n{SIGN}", f"{head}\n{body}\n\n{SIGN}"


def stat_card(ev: NdEvent, now: datetime, closes: list[tuple[date, float]] | None = None) -> bytes:
    """A statistic on the one market-alert template (v4_card): the market's recent session closes, the close the statistic starts from as
    the reference (the day before a record day, the first day of a streak), the latest close as the price."""
    st = (ev.facts or {}).get("stat") or {}
    inst = INSTRUMENTS.get(str((ev.facts or {}).get("asset")))
    if inst is None:
        inst = next(iter(INSTRUMENTS.values()))
    biggest = st.get("type") == "biggest"
    up = (st.get("pct") or 0) >= 0 if biggest else " up " in f" {st.get('headline')} "
    rows = [(d, v) for d, v in (closes or []) if v > 0]
    day = str(st.get("day") or "")
    upto = [r for r in rows if r[0].isoformat() <= day] if day else rows
    shown = upto[-60:]
    pts = [(datetime.combine(d, time(21, 0), tzinfo=timezone.utc).timestamp(), v) for d, v in shown]
    if biggest:
        badge = badge_pct(up, float(st.get("pct") or 0))
        ref = shown[-2][1] if len(shown) >= 2 else None
        ref_tag = "Prev close"
    else:
        n = int(st.get("sessions") or 0)
        badge = f"{'▲' if up else '▼'} {n} in a row"
        ref = shown[-(n + 1)][1] if n and len(shown) > n else None
        ref_tag = "Streak start"
    head = str(st.get("headline") or "")
    sub = f"{CLASSES.get(inst.cls, '')}  ·  " + (head.split(": ", 1)[1][:1].upper() + head.split(": ", 1)[1][1:] if ": " in head else "Statistic")
    price = shown[-1][1] if shown else 0.0
    day_word = (lambda d: f"{d.day} {d:%b}")
    return v4_card(inst, now, up=up, price=price, badge=badge, sub=sub, pts=pts if len(pts) >= 8 else [], ref=ref, ref_tag=ref_tag,
                   start_label=day_word(shown[0][0]) if shown else "", end_label=(f"Close {day_word(shown[-1][0])}" if shown else "Now"), src=("Hyperliquid perpetual" if perp(inst) else "Hyperliquid") + " · session closes",
                   empty_text=badge)


async def approve_stat(db: Session, settings: Any, client: Any, ev: NdEvent, now: datetime, reader: Any = None) -> dict[str, Any]:
    """The owner approved a statistic: re-read the closes, recompute, post only if it still says the same."""
    from app import alerts
    from app.members.telegram_missions import channel_handle
    from app.newsdesk import telegram as tgl

    if ev.status != "lane_stat" or ev.tg_status not in ("approval", "held"):
        return {"ok": False, "why": f"not waiting for approval ({ev.tg_status})"}
    if (stop := gate.stop_reason(db)):  # the owner's approval: the emergency stop holds it, the Terminal's pause doesn't
        return {"ok": False, "why": stop}
    inst = INSTRUMENTS.get(str((ev.facts or {}).get("asset")))
    st = (ev.facts or {}).get("stat") or {}
    if inst is None:
        return {"ok": False, "why": "unknown market"}
    reader = reader or Reader()
    closes = await asyncio.to_thread(session_closes, reader, inst, now)
    again = next((x for x in stats_for(inst, closes) if x["type"] == st.get("type") and x["day"] == st.get("day")), None)
    if again is None or again.get("headline") != st.get("headline") or again.get("body") != st.get("body"):
        ev.tg_status, ev.tg_note = "skipped", "re-checked at approval: the figures no longer match"
        db.commit()
        return {"ok": False, "why": ev.tg_note}
    htm, plain = stat_caption(ev)
    png = stat_card(ev, now, closes)
    if mode(settings) != "live":
        chat = alerts.owner_chat(db)
        if not chat or client is None:
            return {"ok": False, "why": "preview: no owner chat linked"}
        await client.send_photo(chat, png, caption="🔎 PREVIEW (not in the channel)\n" + htm, html=True, silent=True)
        ev.tg_status, ev.tg_note = "preview", "approved: sent to the owner's chat (preview)"
        db.commit()
        return {"ok": True, "preview": True}
    handle = channel_handle(db)
    try:
        rights, problem = await tgl.bot_rights(client, handle) if handle else (None, "no announcement channel")
    except Exception as e:  # noqa: BLE001 - owner, 2026-12-04: a rights check never raises out of a publishing path
        rights, problem = None, f"Telegram rights check failed ({type(e).__name__})"
    if rights is None:
        return {"ok": False, "why": problem}
    s = tgl.settings_row(db)
    post = await tgl.send(db, s, client, {"link": f"lane:{ev.id}", "title": ev.title, "headline": ev.headline, "plain": plain, "html": htm, "source": "Hyperliquid",
                                          "sources": ev.sources, "fingerprint": f"lane:{ev.key}"[:64], "writer": "market-lane-stat", "card": png}, handle, rights, now)
    if post is None:
        return {"ok": False, "why": (s.state or {}).get("problem") or "not delivered"}
    ev.tg_status, ev.tg_post_id, ev.tg_message_id, ev.tg_note, ev.released_at = "delivered", post.id, post.message_id, "approved by the owner", now
    db.commit()
    return {"ok": True, "message": post.message_id}


def overview(db: Session, settings: Any, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    state = dict(state_row(db).state or {})
    cal = state.get("cal") or {}
    insts = []
    for k, i in INSTRUMENTS.items():
        c = cal.get(k) or {}
        insts.append({"key": k, "name": i.name, "class": i.cls, "class_label": CLASSES[i.cls], "coin": i.coin, "open": is_open(i, now),
                      "windows": list(i.windows), "lines": c.get("lines") or {w: i.floors.get(WKEY[w]) for w in i.windows}, "typical": c.get("typical"),
                      "history_days": c.get("days"), "paused": paused(state, i, now), "last": (state.get("last") or {}).get(k)})
    recent = list(db.scalars(select(NdEvent).where(NdEvent.topic == "lane").order_by(NdEvent.id.desc()).limit(30)))
    stats = list(db.scalars(select(NdEvent).where(NdEvent.topic == "lane_stat").order_by(NdEvent.id.desc()).limit(40)))
    return {"mode": mode(settings), "class_pause": state.get("class_pause") or {}, "instruments": insts, "log": list(reversed(state.get("log") or []))[:40],
            "alerts": [{"id": e.id, "at": e.first_seen.isoformat() if e.first_seen else None, "headline": e.headline, "major": bool((e.facts or {}).get("major")),
                        "status": e.tg_status, "note": e.tg_note, "message": e.tg_message_id, "moves": (e.facts or {}).get("moves")} for e in recent],
            "stats": [{"id": e.id, "headline": e.headline, "body": e.summary, "status": e.tg_status, "note": e.tg_note, "asset": (e.facts or {}).get("asset"),
                       "at": e.first_seen.isoformat() if e.first_seen else None} for e in stats],
            "rules": {"confirm_seconds": LANE_CONFIRM, "mark_tolerance": MARK_TOLERANCE, "cooldown_hours": COOLDOWN.total_seconds() / 3600, "growth": GROWTH,
                      "major_multiple": MAJOR_MULTIPLE, "daily_target": DAILY_TARGET, "lane_gap_minutes": LANE_GAP.total_seconds() / 60, "per_asset_day": MAX_PER_ASSET_DAY,
                      "routine_per_day": ROUTINE_PER_DAY, "major_extra_per_day": MAJOR_EXTRA_PER_DAY, "channel_share": CHANNEL_SHARE,
                      "correlated_hours": CORRELATED.total_seconds() / 3600, "rebound_hours": REBOUND.total_seconds() / 3600},
            "delivery": {k: v for k, v in (state.get("delivery") or {}).items() if k != "retry"},
            "levels": _levels_overview(settings, state)}


def _levels_overview(settings: Any, state: dict[str, Any]) -> dict[str, Any]:
    from app.newsdesk import pricelevels as pl

    return {"mode": pl.mode(settings), "perps": pl.perps_on(settings), "channel": pl.channel(settings), "markets": pl.keys_for(settings),
            "steps": {k: pl.STEPS[k] for k in pl.keys_for(settings)}, "buffer": pl.BUFFER, "quiet_hours": pl.QUIET.total_seconds() / 3600,
            "hold_minutes": pl.HOLD.total_seconds() / 60, "queued": [x.get("phrase") for x in (state.get("lv") or {}).get("queue") or []]}


def set_pause(db: Session, which: str, on: bool, reason: str = "") -> dict[str, Any]:
    if which != "all" and which not in CLASSES:
        raise ValueError("unknown class")
    row = state_row(db)
    state = dict(row.state or {})
    cp = dict(state.get("class_pause") or {})
    if on:
        cp[which] = (reason or "paused by the owner")[:200]
    else:
        cp.pop(which, None)
    state["class_pause"] = cp
    row.state = state
    db.commit()
    return cp


def reject_stat(db: Session, ev: NdEvent, why: str = "") -> None:
    ev.tg_status, ev.tg_note = "rejected", (why or "rejected by the owner")[:300]
    db.commit()


__all__ = ["CLASSES", "INSTRUMENTS", "Reader", "approve_stat", "card", "caption", "confirm", "group", "is_open", "measure", "overview", "screen", "set_pause",
           "stats_for", "tick"]
