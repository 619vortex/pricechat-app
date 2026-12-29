"""Price Chat Predictions beyond crypto: the instruments, their market calendars, settlement times and futures rolls.

Data audit (2026-11-29, docs/predictions/2026-11-29-multi-asset.md):
- The only licence-cleared source with prices for all four categories is Hyperliquid's public info API (app/growth/sources.py
  "hyperliquid"). Crypto calls use the main perpetuals (BTC, ETH, SOL). Metals, stocks, indices and energy use the "xyz" (trade.xyz,
  HIP-3) perpetuals. Their oracle follows the underlying market while it is open.
- None of the cleared sources has OFFICIAL exchange closes (NYSE/Nasdaq closing auction, COMEX/NYMEX/ICE settlements, LBMA). EIA's
  oil and gas spot prices are public domain but arrive days late. FRED's S&P 500 series may not be reproduced. So no call here
  settles on an official close. Every call settles on the Hyperliquid perpetual's price at the underlying market's own closing or
  settlement time. Every label says so ("Hyperliquid XYZ Gold perpetual at the 1:30 pm New York settle").
- A settlement is verified three ways: the 5-minute candle that ends at the settlement time is read twice, at least 10 minutes apart,
  and the two reads must match. That candle must have trades in it. The perpetual's oracle, recorded by the tick within 3 minutes of
  the settlement time, must agree to within ORACLE_TOLERANCE. If any check fails, the call is held for the owner and never settles
  on its own.
- Copper is too thin on Hyperliquid to settle fairly (0-12 trades in the final 5 minutes, live check 2026-11-29). It is listed
  disabled ("needs_owner").
- The Nasdaq-100 isn't available: xyz:XYZ100 is trade.xyz's own "XYZ U.S. 100" index, not the Nasdaq-100. It is listed here
  disabled ("needs_owner"), under its own name. It is never called the Nasdaq-100.

Calendars: "crypto" means every day, settling at the 00:00 UTC daily close, exactly as the live Bitcoin call does. "nyse" means
full NYSE trading days. On an early close it settles at 13:00 New York time. "cme" is used for metals and energy: full NYSE days
only, so US holidays and early-close days have no call. The holiday lists below run to the end of CALENDAR_UNTIL. After that date
no call opens for those markets (fail closed) until the list is extended.

Rolls: WTI, Brent, natural gas and copper track designated futures contracts. trade.xyz moves the weights 20% a day on business
days 5-10 of a roll month, from the evening (17:30-18:00 New York) of business day 5. A daily call whose window spans one of those
evenings would mix two contracts, so no call opens on business days 6-11 of a roll month. A roll month is one in which the
designated contract changes (from trade.xyz's roll table, read 2026-11-29). trade.xyz's two pages disagree (5th-9th vs 5th-10th
business day; 17:30 vs 18:00 New York); the wider reading is used.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
UTC = timezone.utc
ORACLE_TOLERANCE = 0.0025  # a settlement candle more than 0.25% away from the recorded oracle is held
ORACLE_WINDOW = timedelta(minutes=3)  # the oracle must be recorded within this long after the settlement time
ROLL_SKIP = range(6, 12)  # business days 6..11 of a roll month have no call: their windows span the evenings (days 5..10) the weights move
CALENDAR_UNTIL = date(2027, 12, 31)

CATEGORIES: dict[str, str] = {"crypto": "Crypto", "metals": "Metals", "stocks": "Stocks & indices", "energy": "Energy"}

# Full-day NYSE closures. Source: NYSE holiday calendar (2026 confirmed; 2027 as NYSE has published it, re-check every December)
HOLIDAYS: frozenset[date] = frozenset(date.fromisoformat(d) for d in (
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26",
    "2026-12-25",
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25",
    "2027-12-24",
))
EARLY_CLOSES: frozenset[date] = frozenset(date.fromisoformat(d) for d in ("2026-11-27", "2026-12-24", "2027-11-26"))
EARLY_CLOSE = time(13, 0)

# The designated futures contract at the start of each month (trade.xyz roll table), month 1..12 -> contract month letter
_ENERGY = dict(zip(range(1, 13), "GHJKMNQUVXZF"))
_BRENT = dict(zip(range(1, 13), "HJKMNQUVXZFG"))
_COPPER = dict(zip(range(1, 13), "HHKKNNUUZZZH"))


@dataclass(frozen=True)
class Instrument:
    key: str  # the asset key on a call (pred_questions.asset) and in its slot
    name: str  # "Gold"
    category: str  # a CATEGORIES key
    coin: str  # the Hyperliquid coin read for prices
    calendar: str  # crypto | nyse | cme
    settle_ny: time | None  # the underlying's own close / settlement time (New York); None: the 00:00 UTC daily close
    settle_words: str  # how labels name that moment
    underlying: str  # what the perpetual tracks (from trade.xyz's specification index)
    decimals: int = 2
    roll: dict[int, str] | None = None
    status: str = "ready"  # ready | needs_owner (the owner may switch it on) | needs_data (no source: never scheduled)
    note: str = ""
    mark: str = ""  # a short symbol for buttons and the card ("BTC", "XAU")
    tags: tuple[str, ...] = field(default_factory=tuple)

    @property
    def timed(self) -> bool:
        return self.settle_ny is not None

    @property
    def source(self) -> str:
        venue = "Hyperliquid" if not self.coin.startswith("xyz:") else "Hyperliquid XYZ"
        return f"{venue} {self.name} perpetual, {self.settle_words}"


INSTRUMENTS: dict[str, Instrument] = {i.key: i for i in (
    Instrument("BTC", "Bitcoin", "crypto", "BTC", "crypto", None, "daily close 00:00 UTC", "Bitcoin perpetual", 0, mark="BTC"),
    Instrument("ETH", "Ether", "crypto", "ETH", "crypto", None, "daily close 00:00 UTC", "Ether perpetual", 2, mark="ETH"),
    Instrument("SOL", "Solana", "crypto", "SOL", "crypto", None, "daily close 00:00 UTC", "Solana perpetual", 2, mark="SOL"),
    Instrument("GOLD", "Gold", "metals", "xyz:GOLD", "cme", time(13, 30), "at the 1:30 pm New York settle",
               "USD spot price of 1 troy ounce of gold (XAU/USD)", 2, mark="XAU"),
    Instrument("SILVER", "Silver", "metals", "xyz:SILVER", "cme", time(13, 25), "at the 1:25 pm New York settle",
               "USD spot price of 1 troy ounce of silver (XAG/USD)", 3, mark="XAG"),
    Instrument("COPPER", "Copper", "metals", "xyz:COPPER", "cme", time(13, 0), "at the 1:00 pm New York settle",
               "1 pound of high-grade copper (designated COMEX futures, rolled)", 4, roll=_COPPER, status="needs_owner",
               note="Too thin to settle fairly: 0-12 trades in the final 5 minutes over the last 10 sessions (none on Nov 23), "
                    "so one print could decide a call. Off unless the owner accepts that or a licensed COMEX settlement is bought.",
               mark="HG"),
    Instrument("SPX", "S&P 500", "stocks", "xyz:SP500", "nyse", time(16, 0), "at the 4 pm New York close",
               "S&P 500 index (licensed to trade.xyz by S&P Dow Jones Indices)", 2, mark="SPX"),
    Instrument("NVDA", "Nvidia", "stocks", "xyz:NVDA", "nyse", time(16, 0), "at the 4 pm New York close", "NVIDIA Corp. shares", 2, mark="NVDA"),
    Instrument("TSLA", "Tesla", "stocks", "xyz:TSLA", "nyse", time(16, 0), "at the 4 pm New York close", "Tesla Inc. shares", 2, mark="TSLA"),
    Instrument("XYZ100", "XYZ US 100", "stocks", "xyz:XYZ100", "nyse", time(16, 0), "at the 4 pm New York close",
               "trade.xyz's own index of 100 large US non-financial stocks (NOT the Nasdaq-100)", 1, status="needs_owner",
               note="Not the Nasdaq-100 (the owner chose QQQ for that, skipped for now). XYZ100 is trade.xyz's own index; "
                    "off unless the owner approves it under its own name.", mark="XYZ100"),
    Instrument("QQQ", "QQQ", "stocks", "", "nyse", time(16, 0), "at the 4 pm New York close",
               "Invesco QQQ Trust (ETF tracking the Nasdaq-100)", 2, status="needs_data",
               note="Owner chose QQQ in place of the Nasdaq 100 (2026-11-29), then chose to skip it for now: Hyperliquid has no QQQ market "
                    "(TQQQ had a trade in the final 5 minutes on 1 of 10 sessions). Needs a paid end-of-day feed (Twelve Data Venture "
                    "$149/mo) with official closes; never scheduled until one is built.", mark="QQQ"),
    Instrument("WTI", "WTI crude", "energy", "xyz:CL", "cme", time(14, 30), "at the 2:30 pm New York settle",
               "1 barrel of WTI light sweet crude (designated NYMEX futures, rolled)", 2, roll=_ENERGY, mark="WTI"),
    Instrument("BRENT", "Brent crude", "energy", "xyz:BRENTOIL", "cme", time(14, 30), "at the 2:30 pm New York settle",
               "1 barrel of Brent crude (designated ICE futures, rolled)", 2, roll=_BRENT, mark="BRENT"),
    Instrument("NATGAS", "Natural gas", "energy", "xyz:NATGAS", "cme", time(14, 30), "at the 2:30 pm New York settle",
               "1 MMBtu of Henry Hub natural gas (designated NYMEX futures, rolled)", 3, roll=_ENERGY, mark="NG"),
)}

DAILY_OPEN = time(13, 30)  # UTC, every instrument (the one consolidated Telegram post goes out then)
DAILY_LOCK = time(20, 0)  # UTC, at the latest
LOCK_BEFORE_SETTLE = timedelta(hours=2)  # a timed call locks this long before its settlement, if that is earlier than 20:00 UTC


def get(key: str) -> Instrument | None:
    return INSTRUMENTS.get(key)


def name(key: str) -> str:
    i = INSTRUMENTS.get(key)
    return i.name if i else key


def category_of(key: str) -> str:
    i = INSTRUMENTS.get(key)
    return i.category if i else "crypto"


def mode(settings: Any) -> str:
    return str(getattr(settings, "predictions_multi_mode", "off") or "off")


def active_keys(settings: Any) -> tuple[str, ...]:
    """The instruments the tick schedules. Off: Bitcoin only (unchanged from the launch). Preview/live: every ready instrument, or
    the PREDICTIONS_MULTI_ASSETS list (which may name a needs_owner instrument: that is the owner's approval)."""
    if mode(settings) == "off":
        return ("BTC",)
    wanted = [k.strip().upper() for k in str(getattr(settings, "predictions_multi_assets", "") or "").split(",") if k.strip()]
    keys = [k for k in wanted if k in INSTRUMENTS and INSTRUMENTS[k].status != "needs_data"] if wanted else [k for k, i in INSTRUMENTS.items() if i.status == "ready"]
    return tuple(dict.fromkeys(["BTC", *keys]))


def public_keys(settings: Any) -> tuple[str, ...]:
    """What everyone sees: all active instruments once live; Bitcoin only while the expansion is off or in preview. Market Battles
    (asset "BATTLE") count on the boards and stats once PREDICTIONS_BATTLES is live."""
    keys = active_keys(settings) if mode(settings) == "live" else ("BTC",)
    return (*keys, "BATTLE") if str(getattr(settings, "predictions_battles", "off") or "off") == "live" else keys


def by_category(keys: tuple[str, ...] | list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {c: [] for c in CATEGORIES}
    for k in keys:
        out[category_of(k)].append(k)
    return {c: v for c, v in out.items() if v}


# --- calendars -------------------------------------------------------------------------------------------------------------------


def is_business_day(d: date) -> bool:
    return d.weekday() < 5 and d not in HOLIDAYS


def trading_day(inst: Instrument, d: date) -> bool:
    """A day with a call for this instrument (before roll suspension)."""
    if inst.calendar == "crypto":
        return True
    if d > CALENDAR_UNTIL or not is_business_day(d):
        return False
    return not (inst.calendar == "cme" and d in EARLY_CLOSES)


def previous_trading_day(inst: Instrument, d: date) -> date:
    p = d - timedelta(days=1)
    while not trading_day(inst, p) and inst.calendar != "crypto":
        p -= timedelta(days=1)
        if (d - p).days > 15:
            raise ValueError("no trading day in the last 15 days")
    return p


def business_day_index(d: date) -> int | None:
    """1-based business day of d's month, or None when d isn't a business day."""
    if not is_business_day(d):
        return None
    n, x = 0, d.replace(day=1)
    while x <= d:
        n += is_business_day(x)
        x += timedelta(days=1)
    return n


def roll_month(inst: Instrument, d: date) -> bool:
    if not inst.roll:
        return False
    nxt = 1 if d.month == 12 else d.month + 1
    return inst.roll[d.month] != inst.roll[nxt]


def roll_suspended(inst: Instrument, d: date) -> bool:
    if not roll_month(inst, d):
        return False
    idx = business_day_index(d)
    return idx is not None and idx in ROLL_SKIP


def settles_at(inst: Instrument, d: date) -> datetime:
    """The UTC moment whose price settles a call made for day d."""
    if not inst.timed:
        return datetime.combine(d + timedelta(days=1), time(0, 0), tzinfo=UTC)
    t = EARLY_CLOSE if (d in EARLY_CLOSES and inst.calendar == "nyse") else inst.settle_ny
    return datetime.combine(d, t, tzinfo=NY).astimezone(UTC)  # type: ignore[arg-type]


def opens_at(d: date) -> datetime:
    return datetime.combine(d, DAILY_OPEN, tzinfo=UTC)


def locks_at(inst: Instrument, d: date) -> datetime:
    latest = datetime.combine(d, DAILY_LOCK, tzinfo=UTC)
    return min(latest, settles_at(inst, d) - LOCK_BEFORE_SETTLE) if inst.timed else latest


def why_no_call(inst: Instrument, d: date) -> str | None:
    """None when inst has a daily call on d; else the reason shown to members ("US market holiday")."""
    if inst.calendar == "crypto":
        return None
    if d > CALENDAR_UNTIL:
        return "market calendar not loaded past " + CALENDAR_UNTIL.isoformat()
    if d.weekday() >= 5:
        return "weekend: market closed"
    if d in HOLIDAYS:
        return "US market holiday"
    if inst.calendar == "cme" and d in EARLY_CLOSES:
        return "early close: no settlement call"
    if roll_suspended(inst, d):
        return "futures roll: no call while the contract changes"
    return None


def schedule_for(inst: Instrument, d: date) -> dict[str, Any] | None:
    """The daily call plan for inst on day d, or None. The reference is the previous trading day's price at the same moment."""
    if why_no_call(inst, d) is not None:
        return None
    ref_day = previous_trading_day(inst, d)
    return {"day": d, "ref_day": ref_day, "opens_at": opens_at(d), "locks_at": locks_at(inst, d), "settles_at": settles_at(inst, d),
            "ref_at": settles_at(inst, ref_day)}


def upcoming(inst: Instrument, start: date, days: int = 14) -> list[dict[str, Any]]:
    """The next `days` days for the coverage report: each day with its call times, or the reason it has none."""
    out = []
    for k in range(days):
        d = start + timedelta(days=k)
        why = why_no_call(inst, d)
        row: dict[str, Any] = {"day": d.isoformat(), "call": why is None, "why": why}
        if why is None:
            row.update(locks_at=locks_at(inst, d).isoformat(), settles_at=settles_at(inst, d).isoformat())
        out.append(row)
    return out


def fmt_price(key: str, v: float | None) -> str:
    if v is None:
        return "—"
    i = INSTRUMENTS.get(key)
    dec = i.decimals if i else 0
    return f"${v:,.{dec}f}"


def time_label(t: datetime) -> str:
    return f"{t.astimezone(UTC):%H:%M} UTC"


def registry(settings: Any = None) -> list[dict[str, Any]]:
    active = set(active_keys(settings)) if settings is not None else set()
    return [{"key": i.key, "name": i.name, "category": i.category, "category_label": CATEGORIES[i.category], "coin": i.coin,
             "calendar": i.calendar, "settle": i.settle_words, "source": i.source, "underlying": i.underlying, "status": i.status,
             "note": i.note, "rolls": bool(i.roll), "decimals": i.decimals, "mark": i.mark, "active": i.key in active}
            for i in INSTRUMENTS.values()]
