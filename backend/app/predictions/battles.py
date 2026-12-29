"""Price Chat Market Battles (owner-approved 2026-12-05): one daily call, "Which market performs best over the next session?", built
on the Predictions engine. Behind PREDICTIONS_BATTLES (off | preview | live). A battle is an ordinary pred_questions row (no migration):

    kind="battle" (the main six-way battle) or "special" (a preset two-way battle), qtype="battle", asset="BATTLE",
    options=[{key, label, emoji, note, legs: [{coin, weight, invert, rolled}]}]   frozen when the row is created, never edited afterwards
    ref_day = the battle day (the NYSE session whose close starts it), settle_day = the next NYSE session (whose close ends it)
    evidence={"window": {...}, "snaps": {name: snapshot}, "battle": {returns, void, ranking, winners, roll}}

The owner's rules (binding):
- Six categories: Crypto = BTC; Precious Metals = 50% gold + 50% silver; Energy = 50% WTI + 50% natural gas; S&P 500; AI & Tech =
  20% each Nvidia, Microsoft, Alphabet, Meta, AMD; US Dollar = 50% USD vs euro (inverse of xyz:EUR, quoted EUR/USD: 1.0844 on
  2026-12-05) + 50% USD vs yen (xyz:JPY, quoted USD/JPY, yen per dollar: 160.44). The US Dollar basket is NOT the DXY index.
- Raw % return; a basket is the simple average of its legs' returns. Returns are compared rounded to 0.01% (what the card shows); every
  option tied for first wins.
- The window is identical for every option: the NYSE close (16:00 New York, 13:00 on an early close) of the battle day to the next
  NYSE session's close. Friday runs to Monday (a weekend battle). No battle starts on a weekend or NYSE holiday; a battle whose next
  session comes after a holiday runs to that session's close. Calendar: markets.HOLIDAYS / EARLY_CLOSES (to markets.CALENDAR_UNTIL).
- Voting opens 13:30 UTC and closes 30 minutes before the window starts. One active pick per player, changeable until voting closes;
  the community split is shown only after voting closes.
- A snapshot price is the mean of the five 1-minute closes ending at the snapshot (a minute without a trade carries the last close
  forward, from at most 60 minutes back; no trade at all in that hour = unpriced). It is read twice at least 10 minutes apart and the reads must match, and it
  must sit within markets.ORACLE_TOLERANCE of the perpetual's oracle over the same five minutes (the mean of the oracle readings the
  tick records during them, ORACLE_MIN_SAMPLES or more; with fewer, the single oracle recorded within 3 minutes after the snapshot) (xyz
  legs, where the engine already checks; rolled energy legs within ROLLED_ORACLE_TOLERANCE, see there). A mismatch, an oracle gap or a
  missing oracle holds the battle for the owner (settle._hold, Admin > Community > Predictions).
  Like for like (2026-12-18): a 5-minute mean compared with one oracle reading taken after the bell held 5 battles in a row (10-16 Dec)
  on stocks that moved into the close (AMD 16 Dec: 459.8 at 15:50, 453.9 at 16:00; the perpetual's 15:55-16:00 mean 456.998 matched the
  stock's own 456.85, the oracle at 16:00-16:01 read 453.0). Same tolerance, the reference now covers the same minutes.
- Energy rolls: trade.xyz moves its WTI / natural gas contract weights during the CME daily break on business days 5-10 of the
  month. On those evenings only, the rolled legs' return is chain-linked around the break (17:00 -> 18:05 New York of the battle day),
  so a weight shift is never counted as performance. Every other evening is measured straight through: the validation on real
  Hyperliquid candles (2026-12-05) showed the break carries real moves on normal evenings (mean |0.13-0.26%|, up to 4.5%) and the
  weekend reopening gap (mean |1.3-1.7%|, up to 6.4%), which chain-linking every evening would have removed from Energy alone.
- A leg that cannot be priced (no trade) voids its whole category (never silently a smaller basket): its pickers get the play XP and
  their streak is untouched. Three or more void categories void the battle (service.cancel). A special battle with a void side is void.
- XP (the predictor ledger only): play 2, right 20, +4 contrarian when right and under 15% of players picked it; special battles play 2,
  right 8. Leaderboard points: battle right 25, special right 10.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Callable

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.predictions import PredQuestion, PredVote
from app.predictions import markets, rules, service

log = logging.getLogger(__name__)
NY = markets.NY
UTC = markets.UTC
HL_API = "https://api.hyperliquid.xyz/info"
ASSET = "BATTLE"
VOTE_OPENS = time(13, 30)  # UTC
LOCK_BEFORE_START = timedelta(minutes=30)
TWAP_MINUTES = 5
STALE_LOOKBACK = timedelta(minutes=60)  # a minute without a trade carries forward the last close from at most this far back (xyz:JPY
# had no trade in the 5 minutes before the NYSE close on 4 of 12 sessions, none in 15 minutes on 1 of 12; the oracle check guards it)
READ_AFTER = timedelta(minutes=2)
SPECIAL_MIN_VOTING = timedelta(minutes=30)  # a special battle needs at least this much voting time left
CME_BREAK = (time(17, 0), time(18, 5))  # New York: the last price before the break, the five minutes after the reopen
ROLL_DAYS = range(5, 11)  # trade.xyz moves the weights on the evenings of business days 5..10 (the wider of its two pages)
MAX_VOID = 2  # a main battle with more void categories than this is void
# The oracle cross-check (markets.ORACLE_TOLERANCE, 0.25%) applies where the engine already checks: the xyz perpetuals. Not BTC (its
# daily call never had one). Rolled energy legs get a sanity bound only: around trade.xyz rolls their perpetuals trade far from the
# oracle (funding premium at the NYSE close: natural gas +0.8% to +3.5% on 5-12 Nov 2026, WTI -0.3%), so 0.25% would hold every
# battle of a roll week (7 of the 20 replayed sessions).
ROLLED_ORACLE_TOLERANCE = 0.05
ORACLE_MIN_SAMPLES = 3  # oracle readings inside the snapshot's five minutes needed for the like-for-like reference (the tick is ~1/min)
TIE_ROUND = 2  # percent, two decimals (0.01%)


@dataclass(frozen=True)
class Leg:
    coin: str  # Hyperliquid coin
    weight: float
    invert: bool = False  # EUR/USD quoted: the dollar's return is the inverse
    rolled: bool = False  # chain-linked around the CME break on roll evenings


@dataclass(frozen=True)
class Sector:
    key: str
    label: str
    emoji: str
    legs: tuple[Leg, ...]
    note: str = ""


USD_NOTE = "Not the DXY index: 50% US dollar vs euro + 50% US dollar vs yen."
SECTORS: tuple[Sector, ...] = (
    Sector("crypto", "Crypto", "₿", (Leg("BTC", 1.0),), "Bitcoin (Hyperliquid BTC perpetual)"),
    Sector("metals", "Precious Metals", "🥇", (Leg("xyz:GOLD", 0.5), Leg("xyz:SILVER", 0.5)), "50% gold + 50% silver"),
    Sector("energy", "Energy", "🛢️", (Leg("xyz:CL", 0.5, rolled=True), Leg("xyz:NATGAS", 0.5, rolled=True)),
           "50% WTI crude + 50% natural gas (rolled futures; roll shifts excluded)"),
    Sector("stocks", "S&P 500", "📈", (Leg("xyz:SP500", 1.0),), "S&P 500 index perpetual"),
    Sector("ai", "AI & Tech", "🤖", tuple(Leg(f"xyz:{t}", 0.2) for t in ("NVDA", "MSFT", "GOOGL", "META", "AMD")),
           "20% each: Nvidia, Microsoft, Alphabet, Meta, AMD"),
    Sector("usd", "US Dollar", "💵", (Leg("xyz:EUR", 0.5, invert=True), Leg("xyz:JPY", 0.5)), USD_NOTE),
)
SECTOR = {s.key: s for s in SECTORS}
ROLLED_COINS = frozenset(g.coin for s in SECTORS for g in s.legs if g.rolled)

SPECIALS: dict[str, tuple[Sector, Sector]] = {  # preset two-way battles; the owner picks one, never a free-form instrument
    "btc_gold": (Sector("btc", "Bitcoin", "₿", (Leg("BTC", 1.0),)), Sector("gold", "Gold", "🥇", (Leg("xyz:GOLD", 1.0),))),
    "nvda_amd": (Sector("nvda", "Nvidia", "🟩", (Leg("xyz:NVDA", 1.0),)), Sector("amd", "AMD", "🟥", (Leg("xyz:AMD", 1.0),))),
    "oil_gas": (Sector("oil", "Oil", "🛢️", (Leg("xyz:CL", 1.0, rolled=True),)),
                Sector("gas", "Natural Gas", "🔥", (Leg("xyz:NATGAS", 1.0, rolled=True),))),
}
SPECIAL_TITLES = {k: f"{a.label} vs {b.label}" for k, (a, b) in SPECIALS.items()}


# --- the flag ----------------------------------------------------------------------------------------------------------------------


def mode(settings: Any) -> str:
    return str(getattr(settings, "predictions_battles", "off") or "off")


def on(settings: Any) -> bool:
    return mode(settings) in ("preview", "live")


def retires_old(settings: Any) -> bool:
    """Owner: with battles live, the old higher / lower calls are no longer posted to Telegram (history and the Passport stay)."""
    return mode(settings) == "live"


def chat(settings: Any) -> str | None:
    """Where battle posts go: preview = the predictions preview chat only (never the group); live = where Predictions posts
    (the group when PREDICTIONS_MODE is live, the preview chat while Predictions itself is still in preview)."""
    from app.predictions import telegram as tg

    m = mode(settings)
    if m == "live":
        return tg.group_chat(settings)
    if m == "preview":
        return str(getattr(settings, "predictions_preview_chat", "") or "").strip() or None
    return None


def visible_to(settings: Any, member: Any) -> bool:
    """The Passport: everyone who sees Predictions once live; only PREDICTIONS_PREVIEW_MEMBERS in preview."""
    m = mode(settings)
    if m == "live":
        return True
    if m == "preview" and member is not None:
        from app.predictions import telegram as tg

        return (member.username or "").lower() in tg.preview_members(settings)
    return False


# --- the calendar ----------------------------------------------------------------------------------------------------------------


def nyse_close(d: date) -> datetime:
    t = markets.EARLY_CLOSE if d in markets.EARLY_CLOSES else time(16, 0)
    return datetime.combine(d, t, tzinfo=NY).astimezone(UTC)


def next_session(d: date) -> date:
    n = d + timedelta(days=1)
    while not markets.is_business_day(n):
        n += timedelta(days=1)
    return n


def roll_evening(d: date) -> bool:
    """trade.xyz shifts the WTI / natural gas weights during this day's CME break (business days 5..10 of a roll month)."""
    idx = markets.business_day_index(d)
    return idx is not None and idx in ROLL_DAYS and markets.roll_month(markets.INSTRUMENTS["WTI"], d)


def window(d: date) -> dict[str, Any] | None:
    """The battle opened on NYSE trading day d, or None (weekend / holiday / calendar not loaded that far)."""
    if not markets.is_business_day(d):
        return None
    end_day = next_session(d)
    if end_day > markets.CALENDAR_UNTIL:
        return None
    start = nyse_close(d)
    return {"day": d, "opens_at": datetime.combine(d, VOTE_OPENS, tzinfo=UTC), "locks_at": start - LOCK_BEFORE_START,
            "start": start, "end": nyse_close(end_day), "end_day": end_day,
            "weekend": any((d + timedelta(days=k)).weekday() >= 5 for k in range(1, (end_day - d).days)),
            "early_start": d in markets.EARLY_CLOSES, "early_end": end_day in markets.EARLY_CLOSES, "roll": roll_evening(d)}


def snapshot_times(q: PredQuestion) -> dict[str, datetime]:
    w = (q.evidence or {}).get("window") or {}
    out = {"start": datetime.fromisoformat(w["start"]), "end": datetime.fromisoformat(w["end"])}
    if w.get("roll") and any(leg.get("rolled") for o in q.options for leg in o["legs"]):
        d = q.ref_day
        out["pre"] = datetime.combine(d, CME_BREAK[0], tzinfo=NY).astimezone(UTC)  # type: ignore[arg-type]
        out["post"] = datetime.combine(d, CME_BREAK[1], tzinfo=NY).astimezone(UTC)  # type: ignore[arg-type]
    return out


def snapshot_coins(q: PredQuestion, name: str) -> list[str]:
    legs = [leg for o in q.options for leg in o["legs"]]
    if name in ("pre", "post"):
        legs = [leg for leg in legs if leg.get("rolled")]
    return sorted({str(leg["coin"]) for leg in legs})


# --- making a battle ---------------------------------------------------------------------------------------------------------------


def slot(d: date, special: str | None = None) -> str:
    return f"battle:{special or 'main'}:{d.isoformat()}"


def _option(s: Sector) -> dict[str, Any]:
    return {"key": s.key, "label": s.label, "emoji": s.emoji, "note": s.note,
            "legs": [{"coin": g.coin, "weight": g.weight, "invert": g.invert, "rolled": g.rolled} for g in s.legs]}


def make_battle(d: date, special: str | None = None, now: datetime | None = None) -> PredQuestion | None:
    w = window(d)
    if w is None or (special is not None and special not in SPECIALS):
        return None
    sectors = SPECIALS[special] if special else SECTORS
    kind = "special" if special else "battle"
    span = "the weekend" if w["weekend"] else "the next session"
    title = f"{SPECIAL_TITLES[special]}: which does better?" if special else f"Which market performs best over {span}?"
    opens = max(w["opens_at"], now) if (special and now is not None) else w["opens_at"]
    ev = {"window": {"start": w["start"].isoformat(), "end": w["end"].isoformat(), "end_day": w["end_day"].isoformat(),
                     "weekend": w["weekend"], "early_start": w["early_start"], "early_end": w["early_end"], "roll": w["roll"]},
          "preset": special}
    return PredQuestion(slot=slot(d, special), kind=kind, qtype="battle", asset=ASSET, title=title, options=[_option(s) for s in sectors],
                        ref_price=None, ref_day=d, settle_day=w["end_day"], opens_at=opens, locks_at=w["locks_at"], settles_at=w["end"],
                        status="open", evidence=ev, audit=[])


def is_battle(q: PredQuestion) -> bool:
    return q.qtype == "battle"


def schedule(db: Session, now: datetime) -> PredQuestion | None:
    """Open today's main battle at 13:30 UTC on an NYSE trading day (idempotent by slot)."""
    w = window(now.date())
    if w is None or not (w["opens_at"] <= now < w["locks_at"]):
        return None
    if db.scalar(select(PredQuestion.id).where(PredQuestion.slot == slot(now.date()))) is not None:
        return None
    q = make_battle(now.date())
    assert q is not None
    service._audit(q, "system", "opened", now)
    db.add(q)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return None
    return q


def start_special(db: Session, preset: str, now: datetime, who: str = "owner", settings: Any = None) -> PredQuestion:
    """The admin button: one preset two-way battle today, same window and rules as the main battle. At most one a day."""
    if settings is not None and not on(settings):
        raise service.PredictionError(409, "Market Battles are off (PREDICTIONS_BATTLES).")
    if preset not in SPECIALS:
        raise service.PredictionError(422, "Unknown preset.")
    d = now.date()
    w = window(d)
    if w is None:
        raise service.PredictionError(409, "No battle today: the NYSE is closed (weekend or holiday).")
    if now >= w["locks_at"] - SPECIAL_MIN_VOTING:
        raise service.PredictionError(409, "Too late today: voting would close in under 30 minutes.")
    if db.scalar(select(PredQuestion.id).where(PredQuestion.qtype == "battle", PredQuestion.kind == "special",
                                               PredQuestion.ref_day == d)) is not None:
        raise service.PredictionError(409, "Today's special battle has already been started (one a day).")
    q = make_battle(d, preset, now)
    assert q is not None
    q.created_by = who
    service._audit(q, who, "opened", now, preset=preset)
    db.add(q)
    db.commit()
    return q


# --- prices --------------------------------------------------------------------------------------------------------------------------

MinuteReader = Callable[[str, datetime], "list[dict[str, Any]] | None"]
OracleReader = Callable[[list[str]], "dict[str, float]"]


def read_minutes(coin: str, at: datetime) -> list[dict[str, Any]] | None:
    """The 1-minute candles of `coin` in [at - 60 min, at) from Hyperliquid, or None when the API failed. Hyperliquid keeps only the
    last 5000 one-minute candles (about 3.5 days), so snapshots are read and stored within minutes of their time."""
    start = at - STALE_LOOKBACK
    try:
        r = httpx.post(HL_API, json={"type": "candleSnapshot", "req": {"coin": coin, "interval": "1m", "startTime": int(start.timestamp() * 1000),
                                                                      "endTime": int(at.timestamp() * 1000) - 1}},
                       timeout=15.0, headers={"Content-Type": "application/json"})
        r.raise_for_status()
        rows = r.json() or []
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("battles: Hyperliquid 1m read failed for %s: %s", coin, type(exc).__name__)
        return None
    return [k for k in rows if isinstance(k, dict)]


def twap(candles: list[dict[str, Any]], at: datetime) -> dict[str, Any] | None:
    """The mean of the five 1-minute closes ending at `at`. A minute without a trade (no candle) carries the last close forward (from
    at most STALE_LOOKBACK back): the standard forward-filled 1-minute series. None (unpriced) when there is no trade at all in that
    lookback. A carried price still has to pass the oracle check, so a stale price is held, never settled."""
    at_ms = int(at.timestamp() * 1000)
    first = at_ms - TWAP_MINUTES * 60_000
    by_t: dict[int, float] = {}
    trades = 0
    for k in candles:
        try:
            t, c, n = int(k["t"]), float(k["c"]), int(k.get("n") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        if c > 0 and n > 0 and at_ms - int(STALE_LOOKBACK.total_seconds() * 1000) <= t < at_ms:
            by_t[t] = c
            if t >= first:
                trades += n
    if not by_t:
        return None
    before = [t for t in by_t if t < first]
    last = by_t[max(before)] if before else None
    closes: list[float] = []
    for m in range(TWAP_MINUTES, 0, -1):
        t = at_ms - m * 60_000
        if t in by_t:
            last = by_t[t]
        if last is None:
            return None
        closes.append(last)
    return {"px": round(sum(closes) / len(closes), 10), "closes": closes, "trades": trades}


def read_oracles(coins: list[str]) -> dict[str, float]:
    """Oracle prices: xyz coins from the "xyz" dex (settle.read_oracle), main-dex coins (BTC) from the main metaAndAssetCtxs."""
    from app.predictions import settle

    xyz = [c for c in coins if c.startswith("xyz:")]
    out = settle.read_oracle(xyz) if xyz else {}
    main = [c for c in coins if not c.startswith("xyz:")]
    if main:
        try:
            r = httpx.post(HL_API, json={"type": "metaAndAssetCtxs"}, timeout=15.0, headers={"Content-Type": "application/json"})
            r.raise_for_status()
            meta, ctxs = r.json()
            for u, c in zip(meta.get("universe") or [], ctxs or []):
                if u.get("name") in main and c.get("oraclePx"):
                    out[str(u["name"])] = float(c["oraclePx"])
        except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
            log.warning("battles: Hyperliquid main oracle read failed: %s", type(exc).__name__)
    return out


def _snap(q: PredQuestion, name: str) -> dict[str, Any]:
    return dict(((q.evidence or {}).get("snaps") or {}).get(name) or {})


def _save_snap(q: PredQuestion, name: str, snap: dict[str, Any]) -> None:
    ev = dict(q.evidence or {})
    snaps = dict(ev.get("snaps") or {})
    snaps[name] = snap
    ev["snaps"] = snaps
    q.evidence = ev


def capture(db: Session, q: PredQuestion, now: datetime, minutes: MinuteReader = read_minutes, oracle: OracleReader = read_oracles) -> dict[str, str]:
    """Advance every snapshot that is due: record the oracle within 3 minutes of the snapshot, then read each coin's 5-minute mean
    from 2 minutes after it, again every 10 minutes, until two reads match (fixed) or 6 hours pass (missing / disagree).
    Returns {snapshot: "waiting" | "reading" | "done"}."""
    state: dict[str, str] = {}
    gap = timedelta(minutes=rules.SECOND_READ_AFTER_MIN)
    for name, at in snapshot_times(q).items():
        if now < at:
            if now >= at - timedelta(minutes=TWAP_MINUTES):  # the snapshot's own five minutes: sample the oracle (the like-for-like reference)
                _sample_oracle(q, name, now, oracle)
            state[name] = "waiting"
            continue
        s = _snap(q, name)
        if s.get("done"):
            state[name] = "done"
            continue
        coins = snapshot_coins(q, name)
        s.setdefault("at", at.isoformat())
        s["reads"] = dict(s.get("reads") or {})
        s["px"] = dict(s.get("px") or {})
        s["missing"] = dict(s.get("missing") or {})
        if "oracle" not in s and now < at + markets.ORACLE_WINDOW:
            try:
                s["oracle"] = {c: float(v) for c, v in (oracle(coins) or {}).items() if c in coins}
                s["oracle_at"] = now.isoformat()
            except Exception as exc:  # noqa: BLE001 - a failed oracle read is a missing oracle (held at settlement)
                log.warning("battles: oracle read failed (%s)", type(exc).__name__)
        if now >= at + READ_AFTER:
            for coin in coins:
                if coin in s["px"] or coin in s["missing"]:
                    continue
                reads = list(s["reads"].get(coin) or [])
                if reads and now - datetime.fromisoformat(reads[-1]["at"]) < gap:
                    continue
                rows = minutes(coin, at)
                t = twap(rows, at) if rows is not None else None
                reads.append({"at": now.isoformat(), "px": t["px"] if t else None, "trades": t["trades"] if t else 0, "api": rows is not None})
                s["reads"][coin] = reads[-8:]
                match = _matching(s["reads"][coin])
                if match is not None:
                    s["px"][coin] = match
            if now >= at + timedelta(hours=rules.HOLD_AFTER_HOURS):
                for coin in coins:
                    if coin in s["px"] or coin in s["missing"]:
                        continue
                    reads = s["reads"].get(coin) or []
                    if any(r.get("px") is not None for r in reads):
                        s["missing"][coin] = "disagree"  # reads that never matched: held for the owner
                    elif any(r.get("api") for r in reads):
                        s["missing"][coin] = "no trades"  # Hyperliquid answered, with no trade at all: the category is void
                    else:
                        s["missing"][coin] = "api"  # never readable: held for the owner (an outage is not a market fact)
        s["done"] = all(c in s["px"] or c in s["missing"] for c in coins)
        _save_snap(q, name, s)
        state[name] = "done" if s["done"] else "reading"
    db.commit()
    return state


def _sample_oracle(q: PredQuestion, name: str, now: datetime, oracle: OracleReader) -> None:
    """One oracle reading during the snapshot's averaging window, kept as s["oracle_window"]: [{at, px: {coin: price}}]."""
    coins = snapshot_coins(q, name)
    try:
        px = {c: float(v) for c, v in (oracle(coins) or {}).items() if c in coins}
    except Exception as exc:  # noqa: BLE001 - a missed sample only means fewer samples (fewer than ORACLE_MIN_SAMPLES: the single reading)
        log.warning("battles: oracle sample failed (%s)", type(exc).__name__)
        return
    if not px:
        return
    s = _snap(q, name)
    s["oracle_window"] = [*(s.get("oracle_window") or []), {"at": now.isoformat(), "px": px}][-12:]
    _save_snap(q, name, s)


def oracle_reference(s: dict[str, Any], coin: str, at: datetime) -> tuple[float | None, str]:
    """The oracle a snapshot price is checked against, and how it was taken: the mean of the oracle readings recorded during the same
    five minutes the snapshot averages ([at - TWAP_MINUTES, at)), when there are ORACLE_MIN_SAMPLES of them; otherwise the single
    reading recorded within markets.ORACLE_WINDOW after the snapshot (the earlier check, unchanged). The tolerance is the same."""
    first = at - timedelta(minutes=TWAP_MINUTES)
    vals = [float(r["px"][coin]) for r in s.get("oracle_window") or []
            if coin in (r.get("px") or {}) and first <= datetime.fromisoformat(r["at"]) < at]
    if len(vals) >= ORACLE_MIN_SAMPLES:
        return sum(vals) / len(vals), "5-minute mean"
    orc = (s.get("oracle") or {}).get(coin)
    return (float(orc) if orc else None), "reading"


def _matching(reads: list[dict[str, Any]]) -> float | None:
    gap = timedelta(minutes=rules.SECOND_READ_AFTER_MIN)
    priced = [r for r in reads if r.get("px") is not None]
    for i in range(len(priced)):
        for j in range(i + 1, len(priced)):
            a, b = priced[i], priced[j]
            if a["px"] == b["px"] and datetime.fromisoformat(b["at"]) - datetime.fromisoformat(a["at"]) >= gap:
                return float(b["px"])
    return None


# --- returns and the ranking ---------------------------------------------------------------------------------------------------------


def leg_return(leg: dict[str, Any], start: float, end: float, pre_break: float | None = None, post_break: float | None = None) -> float:
    if leg.get("rolled") and pre_break and post_break:  # chain-linked around the CME break: the roll weight shift is excluded
        r = (pre_break / start) * (end / post_break) - 1
    else:
        r = end / start - 1
    return (1 / (1 + r) - 1) if leg.get("invert") else r


def rank(q: PredQuestion, prices: dict[str, dict[str, float | None]], roll: bool | None = None) -> dict[str, Any]:
    """prices: coin -> {start, end, pre_break?, post_break?}. `roll`: the battle spans a roll evening (default: the window's flag);
    then every rolled leg needs its pre/post-break prices. Returns {returns: {key: pct}, void: {key: why}, ranking: [keys],
    winners: [keys], outcome: key | "tie" | "void"}. Returns are percent, rounded to 0.01 (what the card shows); every option tied
    for first wins (a two-way tie: both)."""
    if roll is None:
        roll = bool(((q.evidence or {}).get("window") or {}).get("roll"))
    returns: dict[str, float] = {}
    void: dict[str, str] = {}
    for o in q.options:
        total = 0.0
        for leg in o["legs"]:
            p = prices.get(leg["coin"]) or {}
            need_break = bool(roll and leg.get("rolled"))
            if not p.get("start") or not p.get("end") or (need_break and not (p.get("pre_break") and p.get("post_break"))):
                void[o["key"]] = f"no verified price for {leg['coin']}"
                break
            pre, post = (p.get("pre_break"), p.get("post_break")) if need_break else (None, None)
            total += float(leg["weight"]) * leg_return(leg, float(p["start"]), float(p["end"]), pre, post)  # type: ignore[arg-type]
        else:
            returns[o["key"]] = round(total * 100, TIE_ROUND)
    ranking = sorted(returns, key=lambda k: -returns[k])
    if len(void) > (MAX_VOID if len(q.options) > 2 else 0) or not ranking:
        return {"returns": returns, "void": void, "ranking": ranking, "winners": [], "outcome": "void"}
    best = returns[ranking[0]]
    winners = [k for k in ranking if returns[k] == best]
    return {"returns": returns, "void": void, "ranking": ranking, "winners": winners, "outcome": winners[0] if len(winners) == 1 else "tie"}


def is_right(option: str, result: dict[str, Any]) -> bool | None:
    """True / False for a pick; None when it earns the play XP only (its category void, or the battle void)."""
    if result.get("outcome") == "void" or option in (result.get("void") or {}):
        return None
    return option in (result.get("winners") or [])


def prices_from(q: PredQuestion) -> tuple[dict[str, dict[str, float | None]], list[str]]:
    """The captured prices by coin, and the reasons the battle must be held for the owner (empty: settle it)."""
    snaps = (q.evidence or {}).get("snaps") or {}
    out: dict[str, dict[str, float | None]] = {}
    hold: list[str] = []
    field = {"start": "start", "end": "end", "pre": "pre_break", "post": "post_break"}
    for name, at in snapshot_times(q).items():
        s = snaps.get(name) or {}
        for coin in snapshot_coins(q, name):
            px = (s.get("px") or {}).get(coin)
            why = (s.get("missing") or {}).get(coin)
            if px is None:
                if why in ("disagree", "api"):
                    hold.append(f"{coin} at the {name} snapshot: " + ("two reads never matched" if why == "disagree" else "Hyperliquid unreadable"))
                out.setdefault(coin, {})[field[name]] = None
                continue
            orc, how = oracle_reference(s, coin, at)
            if not coin.startswith("xyz:"):
                pass  # BTC: two matching reads, as its daily call (no oracle check there)
            elif not orc:
                hold.append(f"{coin} at the {name} snapshot: the oracle wasn't recorded, so the price can't be cross-checked")
            else:
                gap = abs(float(px) - orc) / orc
                tol = ROLLED_ORACLE_TOLERANCE if coin in ROLLED_COINS else markets.ORACLE_TOLERANCE
                if gap > tol:
                    ref = f"its 5-minute mean, {round(orc, 4)}" if how == "5-minute mean" else str(orc)
                    hold.append(f"{coin} at the {name} snapshot: {px} is {gap:.2%} away from the oracle ({ref})")
            out.setdefault(coin, {})[field[name]] = float(px)
    return out, hold


def roll_effect(prices: dict[str, dict[str, float | None]]) -> dict[str, float]:
    """The break move left out of each rolled leg on a roll evening, in percent (kept in the evidence, shown in the admin)."""
    out = {}
    for coin, p in prices.items():
        if p.get("pre_break") and p.get("post_break"):
            out[coin] = round((float(p["post_break"]) / float(p["pre_break"]) - 1) * 100, 3)  # type: ignore[arg-type]
    return out


def try_settle(db: Session, q: PredQuestion, now: datetime, minutes: MinuteReader = read_minutes, oracle: OracleReader = read_oracles,
               force: bool = False, who: str = "system", reason: str = "") -> str:
    """One settlement step for a locked battle: "waiting" | "reading" | "settled" | "void" | "held". `force` (the owner's release of
    a held battle, with a reason): settle from what was captured, without the oracle / matching checks."""
    if not force:
        state = capture(db, q, now, minutes, oracle)
        if any(v != "done" for v in state.values()):
            return "waiting" if now < service._aware(q.settles_at) else "reading"  # type: ignore[operator]
    prices, hold = prices_from(q)
    if hold and not force:
        from app.predictions import settle

        return settle._hold(db, q, now, "; ".join(hold[:4]) + (f" (+{len(hold) - 4} more)" if len(hold) > 4 else ""))
    result = rank(q, prices)
    result["roll"] = roll_effect(prices)
    q.evidence = {**(q.evidence or {}), "battle": result, "how": "owner" if force else "verified", **({"reason": reason} if reason else {})}
    if result["outcome"] == "void":
        why = ", ".join(f"{label_of(q, k)} ({v})" for k, v in result["void"].items()) or "no market could be priced"
        service.cancel(db, q, f"Battle void: {len(result['void'])} markets without a verified price: {why}"[:300], who, now)
        return "void"
    q.outcome, q.status, q.settled_at = result["outcome"], "settled", now
    service._audit(q, who, "settled", now, winners=result["winners"], returns=result["returns"], void=result["void"],
                   **({"reason": reason} if reason else {}))
    db.commit()
    return "settled"


def due(db: Session) -> list[PredQuestion]:
    return list(db.scalars(select(PredQuestion).where(PredQuestion.qtype == "battle", PredQuestion.status == "locked")
                           .order_by(PredQuestion.settles_at)))


def label_of(q: PredQuestion, key: str) -> str:
    return next((str(o["label"]) for o in q.options if o["key"] == key), key)


def emoji_of(q: PredQuestion, key: str) -> str:
    return next((str(o.get("emoji") or "") for o in q.options if o["key"] == key), "")


# --- players: picks, streaks, accuracy, the weekly championship -------------------------------------------------------------------


def option_share(db: Session, q: PredQuestion, option: str) -> float | None:
    t = service.tallies(db, q)
    total = sum(t.values())
    return (t.get(option, 0) / total) if total else None


def battle_votes(db: Session, voter_key: str, kind: str = "battle") -> list[tuple[PredVote, PredQuestion]]:
    return list(db.execute(select(PredVote, PredQuestion).join(PredQuestion, PredQuestion.id == PredVote.question_id).where(
        PredVote.voter_key == voter_key, PredVote.status == "counted", PredQuestion.qtype == "battle", PredQuestion.kind == kind,
        PredQuestion.status.in_(("settled", "void"))).order_by(PredQuestion.settles_at, PredQuestion.id)))


def streak(pairs: list[tuple[PredVote, PredQuestion]]) -> tuple[int, int]:
    """(current, best) run of right picks. A void pick or a void battle neither breaks nor extends it."""
    cur = best = 0
    for v, q in pairs:
        ok = service.verdict(v, q)
        if ok is None:
            continue
        cur = cur + 1 if ok else 0
        best = max(best, cur)
    return cur, best


def player(db: Session, voter_key: str) -> dict[str, Any]:
    """A player's main-battle record: played, settled (right or wrong), right, accuracy (shown from the first settled pick; ranked
    from rules.BATTLE_MIN_FOR_ACCURACY settled picks), current and best streak."""
    pairs = battle_votes(db, voter_key)
    verdicts = [service.verdict(v, q) for v, q in pairs]
    settled = [x for x in verdicts if x is not None]
    right = sum(1 for x in settled if x)
    cur, best = streak(pairs)
    return {"played": len(pairs), "settled": len(settled), "right": right, "accuracy": round(right / len(settled), 4) if settled else None,
            "ranked": len(settled) >= rules.BATTLE_MIN_FOR_ACCURACY, "min_for_ranking": rules.BATTLE_MIN_FOR_ACCURACY,
            "streak": cur, "best_streak": best}


def week_battles(db: Session, monday: date) -> list[PredQuestion]:
    return list(db.scalars(select(PredQuestion).where(PredQuestion.qtype == "battle", PredQuestion.kind == "battle",
                                                      PredQuestion.ref_day >= monday, PredQuestion.ref_day <= monday + timedelta(days=4))
                           .order_by(PredQuestion.ref_day)))


def championship(db: Session, monday: date) -> dict[str, Any]:
    """The weekly championship: the Monday-Friday main battles (Friday's settles on Monday). Ranked by right picks, then right picks
    against the crowd (under 15% picked it), then accuracy (fewer misses); still level: co-champions. At least one right pick to win.
    {"rows": [...], "champions": [...], "complete": every battle of the week settled or void, "battles": n}"""
    qs = week_battles(db, monday)
    rows: dict[str, dict[str, Any]] = {}
    shares: dict[tuple[int, str], float | None] = {}
    for q in qs:
        if q.status != "settled":
            continue
        for v in db.scalars(select(PredVote).where(PredVote.question_id == q.id, PredVote.status == "counted").order_by(PredVote.id)):
            r = rows.setdefault(v.voter_key, {"voter_key": v.voter_key, "member_id": v.member_id, "tg_user_id": v.tg_user_id,
                                              "played": 0, "settled": 0, "right": 0, "crowd": 0})
            r["played"] += 1
            ok = service.verdict(v, q)
            if ok is None:
                continue
            r["settled"] += 1
            if ok:
                r["right"] += 1
                key = (q.id, v.option)
                if key not in shares:
                    shares[key] = option_share(db, q, v.option)
                s = shares[key]
                if s is not None and s < rules.BATTLE_CONTRARIAN_SHARE:
                    r["crowd"] += 1
    out = list(rows.values())
    for r in out:
        r["accuracy"] = round(r["right"] / r["settled"], 4) if r["settled"] else 0.0
    out.sort(key=lambda r: (-r["right"], -r["crowd"], -r["accuracy"], r["voter_key"]))
    top = out[0] if out else None
    champs = [r for r in out if top is not None and top["right"] >= 1 and
              (r["right"], r["crowd"], r["accuracy"]) == (top["right"], top["crowd"], top["accuracy"])]
    pos, prev = 0, None
    for i, r in enumerate(out):
        k = (r["right"], r["crowd"], r["accuracy"])
        if k != prev:
            pos, prev = i + 1, k
        r["position"] = pos
    days = [monday + timedelta(days=k) for k in range(5) if markets.is_business_day(monday + timedelta(days=k))]
    complete = bool(qs) and bool(days) and qs[-1].ref_day == days[-1] and all(q.status in ("settled", "void") for q in qs)
    return {"week": monday.isoformat(), "rows": out, "champions": champs, "complete": complete, "battles": len(qs)}


# --- what members see ------------------------------------------------------------------------------------------------------------


def current(db: Session, now: datetime) -> list[PredQuestion]:
    """The battles to show now: open / locked / held ones (main first), then the latest two settled or void."""
    qs = list(db.scalars(select(PredQuestion).where(PredQuestion.qtype == "battle", PredQuestion.settle_day >= now.date() - timedelta(days=5))
                         .order_by(PredQuestion.ref_day.desc(), PredQuestion.id.desc())))
    live = [q for q in qs if q.status in ("open", "locked", "held")]
    done = [q for q in qs if q.status in ("settled", "void")][:2]
    return sorted(live, key=lambda q: (q.kind != "battle", q.ref_day)) + done


def public(db: Session, q: PredQuestion, voter: service.Voter | None, now: datetime) -> dict[str, Any]:
    """A battle for the Passport (and the admin). The split only after voting closes."""
    t = service.tallies(db, q)
    total = sum(t.values())
    mine = service.my_vote(db, q, voter) if voter is not None and (voter.member is not None or voter.tg_user_id) else None
    ev = q.evidence or {}
    w = ev.get("window") or {}
    reveal = q.status != "open" or now >= service._aware(q.locks_at)  # type: ignore[operator]
    res = ev.get("battle") if q.status in ("settled", "void") else None
    return {"id": q.id, "kind": q.kind, "title": q.title, "status": q.status, "day": q.ref_day.isoformat() if q.ref_day else None,
            "end_day": q.settle_day.isoformat(), "weekend": bool(w.get("weekend")), "opens_at": service._aware(q.opens_at).isoformat(),  # type: ignore[union-attr]
            "locks_at": service._aware(q.locks_at).isoformat(), "start": w.get("start"), "end": w.get("end"),  # type: ignore[union-attr]
            "options": [{"key": o["key"], "label": o["label"], "emoji": o.get("emoji", ""), "note": o.get("note", "")} for o in q.options],
            "players": total, "split": ({k: (v / total if total else 0.0) for k, v in t.items()} if reveal else None),
            "my_pick": mine.option if mine else None,
            "result": ({"returns": res.get("returns"), "void": res.get("void"), "winners": res.get("winners"), "ranking": res.get("ranking")}
                       if res else None),
            "void_reason": q.void_reason, "usd_note": USD_NOTE,
            "xp": {"play": rules.XP[f"predictions.{q.kind}_play"], "right": rules.XP[f"predictions.{q.kind}_right"],
                   "contrarian": rules.XP["predictions.contrarian"] if q.kind == "battle" else 0}}


RULES = {
    "what": "Pick the market you think performs best. Every market is measured over the same window, by its raw % return.",
    "window": "From the NYSE close on the battle day (4 pm New York; 1 pm on early-close days) to the next NYSE session's close. "
              "Friday's battle runs to Monday's close (the weekend battle). No battle on weekends or NYSE holidays.",
    "voting": "Voting opens 13:30 UTC and closes 30 minutes before the window starts. One pick each; change it until voting closes. "
              "The community split is shown after voting closes.",
    "markets": "Crypto = Bitcoin. Precious Metals = 50% gold + 50% silver. Energy = 50% WTI crude + 50% natural gas. S&P 500 = the index "
               "perpetual. AI & Tech = 20% each Nvidia, Microsoft, Alphabet, Meta, AMD. US Dollar = 50% dollar vs euro + 50% dollar vs yen.",
    "dollar": "The US Dollar basket is NOT the DXY index: it is the dollar against the euro and the yen only, half each.",
    "prices": "Prices are Hyperliquid perpetuals (XYZ for metals, energy, stocks and FX): the average of the five 1-minute closes ending "
              "at each moment, read twice 10 minutes apart and checked against the perpetual's oracle. Not official exchange closes.",
    "rolls": "Oil and gas follow rolled futures: on the evenings their contract weights move, the CME break is left out, so a roll "
             "never counts as performance.",
    "ties": "Returns are compared to 0.01%. Every market tied for first wins.",
    "void": "A market without a verified price is void: its pickers keep their play XP and their streak. Three or more void markets "
            "cancel the battle (no XP). A price that fails the checks is held and checked by hand.",
    "xp": "Play 2 XP, right 20 XP, +4 when right and under 15% of players picked it. Special battles: play 2, right 8. Predictor XP "
          "only: never the Price Chat rank, never money.",
    "money": "Free to play. No stakes, no prizes, no wagering. Not financial advice.",
}
TG_RULES = ("Pick the best % return, NYSE close to next close (Fri→Mon). Change until voting closes. Ties: all win. "
            "💵 = euro+yen basket, not DXY. Free XP game, not advice.")
