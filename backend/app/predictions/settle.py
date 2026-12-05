"""Price Chat Predictions: verified settlement from Hyperliquid's daily candle (licence-cleared: app/growth/sources.py "hyperliquid").

Rules (shown to members in the Rules pop-up and on the Passport):
- The settlement price is the close of the Hyperliquid perpetual's daily candle for the call's day (00:00-24:00 UTC).
- The candle is read once it has closed (from 2 minutes after), then read again at least 10 minutes later. The call settles only when
  two reads match exactly; a mismatch keeps reading.
- Tie: a daily close exactly equal to the reference close settles as "tie": nobody is right or wrong, the participation XP still pays and
  streaks are unaffected. A weekly range boundary belongs to the range above it.
- Missing data: no matching reads 6 hours after the close (an outage, a missing candle) puts the call on hold; the owner resolves it by
  hand with a logged reason, or cancels it.
- Cancellation (owner): the call is void, nobody gets XP for it, and XP already written is reversed in the ledger.

Markets with their own close (stocks, indices, metals, energy; markets.py): the settlement price is the close of the Hyperliquid XYZ
perpetual's 5-minute candle that ENDS at the market's closing / settlement time (the last trade before it), read twice the same way.
That candle must hold trades, and it must sit within markets.ORACLE_TOLERANCE of the perpetual's oracle as the tick recorded it
within 3 minutes of that time. If the oracle wasn't recorded, or it disagrees, the call is held for the owner, never settled.
Hyperliquid keeps 5-minute candles for about 17 days, so a held call can be re-checked by hand from the same candle.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.predictions import PredQuestion
from app.predictions import markets, rules, service

log = logging.getLogger(__name__)
HL_API = "https://api.hyperliquid.xyz/info"
READ_AFTER = timedelta(minutes=2)

Reader = Callable[[str, date], "dict[str, Any] | None"]
AtReader = Callable[[str, datetime], "dict[str, Any] | None"]
OracleReader = Callable[[list[str]], "dict[str, float]"]


def read_daily(coin: str, day: date) -> dict[str, Any] | None:
    """The closed daily candle of `coin` for `day` from Hyperliquid, or None (not closed yet, missing, or the API failed)."""
    start = datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc)
    try:
        r = httpx.post(HL_API, json={"type": "candleSnapshot", "req": {"coin": coin, "interval": "1d", "startTime": int(start.timestamp() * 1000),
                                                                      "endTime": int((start + timedelta(days=1)).timestamp() * 1000) - 1}},
                       timeout=15.0, headers={"Content-Type": "application/json"})
        r.raise_for_status()
        rows = r.json() or []
    except (httpx.HTTPError, ValueError) as e:
        log.warning("predictions: Hyperliquid candle read failed: %s", type(e).__name__)
        return None
    for k in rows:
        try:
            t, close_t, c, n = int(k["t"]), int(k["T"]), float(k["c"]), int(k.get("n") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        if t == int(start.timestamp() * 1000) and n > 0 and c > 0:
            if close_t / 1000 > utcnow().timestamp():
                return None  # still open
            return {"coin": coin, "day": day.isoformat(), "open_time": t, "close_time": close_t, "close": c, "trades": n}
    return None


def read_at(coin: str, at: datetime) -> dict[str, Any] | None:
    """The closed 5-minute candle of `coin` that ends at `at` (its close is the last trade before `at`), or None (not closed yet,
    no trades in it, or the API failed)."""
    start = at - timedelta(minutes=5)
    t0 = int(start.timestamp() * 1000)
    try:
        r = httpx.post(HL_API, json={"type": "candleSnapshot", "req": {"coin": coin, "interval": "5m", "startTime": t0,
                                                                      "endTime": int(at.timestamp() * 1000) - 1}},
                       timeout=15.0, headers={"Content-Type": "application/json"})
        r.raise_for_status()
        rows = r.json() or []
    except (httpx.HTTPError, ValueError) as e:
        log.warning("predictions: Hyperliquid 5m candle read failed: %s", type(e).__name__)
        return None
    for k in rows:
        try:
            t, close_t, c, n = int(k["t"]), int(k["T"]), float(k["c"]), int(k.get("n") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        if t == t0 and n > 0 and c > 0:
            if close_t / 1000 > utcnow().timestamp():
                return None  # still open
            return {"coin": coin, "at": at.isoformat(), "open_time": t, "close_time": close_t, "close": c, "trades": n}
    return None


def read_oracle(coins: list[str]) -> dict[str, float]:
    """The current oracle price of each Hyperliquid XYZ coin ("xyz:GOLD" -> 3660.4); coins it doesn't list are left out."""
    out: dict[str, float] = {}
    try:
        r = httpx.post(HL_API, json={"type": "metaAndAssetCtxs", "dex": "xyz"}, timeout=15.0, headers={"Content-Type": "application/json"})
        r.raise_for_status()
        meta, ctxs = r.json()
        for u, c in zip(meta.get("universe") or [], ctxs or []):
            if u.get("name") in coins and c.get("oraclePx"):
                out[str(u["name"])] = float(c["oraclePx"])
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as e:
        log.warning("predictions: Hyperliquid oracle read failed: %s", type(e).__name__)
    return out


def reference_at(coin: str, at: datetime, reader: AtReader = read_at) -> float | None:
    c = reader(coin, at)
    return float(c["close"]) if c else None


def record_oracle(db: Session, now: datetime, oracle: OracleReader = read_oracle) -> int:
    """For each timed call whose settlement moment has just passed (within markets.ORACLE_WINDOW), record the perpetual's oracle
    once: the settlement check compares the candle with it."""
    todo = []
    for q in db.scalars(select(PredQuestion).where(PredQuestion.status.in_(("open", "locked")))):
        inst = markets.get(q.asset)
        if inst is None or not inst.timed or (q.evidence or {}).get("oracle"):
            continue
        at = service._aware(q.settles_at)
        if at is not None and at <= now < at + markets.ORACLE_WINDOW:
            todo.append((q, inst))
    if not todo:
        return 0
    px = oracle(sorted({inst.coin for _, inst in todo}))
    n = 0
    for q, inst in todo:
        if inst.coin in px:
            q.evidence = {**(q.evidence or {}), "oracle": {"px": px[inst.coin], "at": now.isoformat()}}
            n += 1
    db.commit()
    return n


_HISTORY: dict[tuple[str, date], list[float]] = {}


def history(coin: str, days: int = 30) -> list[float]:
    """The last `days` daily closes of `coin` from Hyperliquid (one request, cached per coin and day) for the cards' price line. [] when
    unreadable, and under the test runner (no network in tests)."""
    import os

    if "PYTEST_CURRENT_TEST" in os.environ:
        return []
    today = datetime.now(timezone.utc).date()
    key = (coin, today)
    if key in _HISTORY:
        return _HISTORY[key]
    start = datetime.combine(today - timedelta(days=days), datetime.min.time(), tzinfo=timezone.utc)
    try:
        r = httpx.post(HL_API, json={"type": "candleSnapshot", "req": {"coin": coin, "interval": "1d", "startTime": int(start.timestamp() * 1000),
                                                                      "endTime": int(datetime.now(timezone.utc).timestamp() * 1000)}},
                       timeout=8.0, headers={"Content-Type": "application/json"})
        r.raise_for_status()
        closes = [float(c["c"]) for c in (r.json() or []) if c.get("c")]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        log.info("predictions: price history for the card unavailable (%s)", type(e).__name__)
        closes = []
    if closes:
        _HISTORY[key] = closes
    return closes


def reference_close(coin: str, day: date, reader: Reader = read_daily) -> float | None:
    c = reader(coin, day)
    return float(c["close"]) if c else None


def try_settle(db: Session, q: PredQuestion, now: datetime, reader: Reader = read_daily, at_reader: AtReader = read_at) -> str:
    """One settlement attempt for a locked call: "waiting" | "read" | "settled" | "held"."""
    if now < service._aware(q.settles_at) + READ_AFTER:  # type: ignore[operator]
        return "waiting"
    inst = markets.get(q.asset)
    if inst is not None and inst.timed:
        return _try_settle_timed(db, q, inst, now, at_reader)
    ev = dict(q.evidence or {})
    reads = list(ev.get("reads") or [])
    c = reader(q.asset, q.settle_day)
    if c is not None:
        reads.append({"at": now.isoformat(), "close": c["close"], "close_time": c["close_time"], "trades": c["trades"]})
        reads = reads[-10:]
    ev.update(reads=reads, source="Hyperliquid candleSnapshot 1d", coin=q.asset, candle_day=q.settle_day.isoformat())
    q.evidence = ev
    match = _matching_pair(reads)
    if match is not None:
        service.finalize(db, q, match, now, how="verified")
        return "settled"
    if now >= service._aware(q.settles_at) + timedelta(hours=rules.HOLD_AFTER_HOURS):  # type: ignore[operator]
        return _hold(db, q, now, "no two matching reads within 6 hours of the close")
    db.commit()
    return "read"


def _try_settle_timed(db: Session, q: PredQuestion, inst: markets.Instrument, now: datetime, at_reader: AtReader) -> str:
    at = service._aware(q.settles_at)
    assert at is not None
    ev = dict(q.evidence or {})
    reads = list(ev.get("reads") or [])
    c = at_reader(inst.coin, at)
    if c is not None:
        reads.append({"at": now.isoformat(), "close": c["close"], "close_time": c["close_time"], "trades": c["trades"]})
        reads = reads[-10:]
    ev.update(reads=reads, source=f"Hyperliquid candleSnapshot 5m ending {at.isoformat()}", coin=inst.coin, settle_at=at.isoformat())
    q.evidence = ev
    match = _matching_pair(reads)
    if match is not None:
        oracle = (ev.get("oracle") or {}).get("px")
        if not oracle:
            return _hold(db, q, now, "the perpetual's oracle wasn't recorded at the settlement time, so the price can't be cross-checked")
        gap = abs(match - float(oracle)) / float(oracle)
        q.evidence = {**ev, "oracle_gap": round(gap, 6)}
        if gap > markets.ORACLE_TOLERANCE:
            return _hold(db, q, now, f"the settlement candle ({match}) is {gap:.2%} away from the oracle ({oracle})")
        service.finalize(db, q, match, now, how="verified")
        return "settled"
    if now >= at + timedelta(hours=rules.HOLD_AFTER_HOURS):
        return _hold(db, q, now, "no two matching reads within 6 hours of the settlement time")
    db.commit()
    return "read"


def _hold(db: Session, q: PredQuestion, now: datetime, reason: str) -> str:
    """Put a call on hold for the owner (Admin > Community > Predictions), with the reason logged on it."""
    q.status = "held"
    service._audit(q, "system", "held", now, reason=reason)
    db.commit()
    from app.services.activity import ActivityLogger

    try:
        from app.models.enums import ActivityLevel

        ActivityLogger(db).log("predictions_held", f"Prediction #{q.id} ({q.title}) is on hold: {reason}. "
                               "Resolve or cancel it in Admin › Community › Predictions.", level=ActivityLevel.WARNING)
    except Exception:  # noqa: BLE001 - the hold itself is what matters
        db.rollback()
    return "held"


def _matching_pair(reads: list[dict[str, Any]]) -> float | None:
    """Two reads at least SECOND_READ_AFTER_MIN apart with exactly the same close: that close."""
    gap = timedelta(minutes=rules.SECOND_READ_AFTER_MIN)
    for i in range(len(reads)):
        for j in range(i + 1, len(reads)):
            a, b = reads[i], reads[j]
            if a["close"] == b["close"] and datetime.fromisoformat(b["at"]) - datetime.fromisoformat(a["at"]) >= gap:
                return float(b["close"])
    return None


def due_to_settle(db: Session) -> list[PredQuestion]:
    """Locked calls to settle here. Market Battles settle in battles.try_settle (engine.battle_tick)."""
    return list(db.scalars(select(PredQuestion).where(PredQuestion.status == "locked", PredQuestion.qtype != "battle").order_by(PredQuestion.settles_at)))
