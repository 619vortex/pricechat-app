"""DETECT, continuously (owner, 2026-12-18: "Real-time independent event discovery across all available primary data sources ... The
engine must discover unexpected events independently ... Build a continuous intelligence loop, not a daily report generator").

Called by intel.investigate on EVERY pass (every 5 minutes), before cases are advanced. It opens cases (investigate.open_case, so every
detection is idempotent per case key and a repeat sighting attaches to the open case) from four inputs, none of them a news outlet:

  SWEEP      one live read of Hyperliquid's whole universe (main and xyz dex, metaAndAssetCtxs: mark, 24 h-ago price, volume, open interest,
             funding) -> the markets that moved unusually against THEIR OWN history (z-score of the 24 h move against the market's last 90
             daily moves, from its daily candles), crowded positioning (funding at an annualised extreme, open interest jumping within a day)
             and volume far above its own normal. Every liquid market, not just the lane's 23: the unexpected mover is the story nobody has.
  SIGNALS    the Terminal's real-time primary signals (terminal/signals.py writes ed_signals: SEC 8-K filings with material items every 2
             minutes, isolated / extreme moves and cross-market patterns from the lane's 5-minute readings). Read from a cursor, so each
             signal is offered once; nothing here polls those sources a second time.
  RELEASES   the official release calendars (Fed, ECB, BLS CPI / jobs, EIA) every pass: a case opens RELEASE_WAIT after the release (when
             its markets have reacted), the same day, not the next morning.
  BATCH      discovery's detector families when Market Memory has new data (growth.collect wrote rows since the last run), not once a day.

NEWSWORTHINESS: every trigger carries `score` (0-100): how unusual (z / ratio), how big, how isolated or broad, and how much readers care
about the market. investigate.tick advances the highest-scoring open cases first; a quiet hour of small moves never crowds out a shock.

Nothing here publishes, and nothing it reads is an outlet's story. Errors in one input never stop the others.
"""

from __future__ import annotations

import logging
import math
import statistics
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)

STATE_KEY = "intel.watch"
HL_API = "https://api.hyperliquid.xyz/info"

SWEEP_MIN_VOLUME = {"": 2_000_000.0, "xyz": 1_000_000.0}  # 24 h notional: a market people actually trade
SWEEP_CANDIDATES = 12  # the biggest raw movers whose own history is read each pass (one daily-candle read each)
Z_MOVE = 3.0  # a 24 h move this many standard deviations of the market's own daily moves
Z_RARE = 2.5  # ... or this many, when no bigger daily move happened in RARE_DAYS (or in all its history, if shorter, of at least 90 days)
RARE_DAYS = 180
MIN_MOVE_PCT = 2.0  # never a story below this, however quiet the market was
HISTORY_DAYS = 200
FUNDING_APR = 100.0  # |funding| annualised, percent: longs (or shorts) paying 100% a year to keep their position
OI_JUMP = 0.30  # open interest +30% against the reading about a day earlier
OI_MIN_USD = 5_000_000.0
VOLUME_SPIKE = 4.0  # 24 h volume this many times the market's median daily volume (30 days)
RELEASE_WAIT = timedelta(minutes=20)
RELEASE_LOOKBACK = timedelta(hours=8)
BATCH_MIN_GAP = timedelta(minutes=55)
SIGNAL_KINDS = ("filing", "market", "anomaly", "cross", "record")
MAX_OPEN_PER_PASS = 12

# what readers care about most, for the score (the owner's editorial priorities: big markets first)
CLASS_WEIGHT = {"crypto_major": 1.0, "metals": 1.0, "oil": 0.95, "macro": 1.0, "stock": 0.9, "fx_usd": 0.85, "fx_eur": 0.85, "gas": 0.8,
                "crypto": 0.65}
MAJORS = {"BTC", "ETH", "SOL", "XRP"}
XYZ_CLASS = {"GOLD": "metals", "SILVER": "metals", "COPPER": "metals", "PLATINUM": "metals", "PALLADIUM": "metals", "CL": "oil",
             "BRENTOIL": "oil", "NATGAS": "gas", "SP500": "macro", "XYZ100": "macro", "EUR": "fx_eur", "JPY": "fx_usd", "GBP": "fx_usd"}
XYZ_NAME = {"GOLD": "Gold", "SILVER": "Silver", "COPPER": "Copper", "PLATINUM": "Platinum", "PALLADIUM": "Palladium", "CL": "WTI crude oil",
            "BRENTOIL": "Brent crude oil", "NATGAS": "Natural gas", "SP500": "The S&P 500", "XYZ100": "The Nasdaq-100", "EUR": "The euro",
            "JPY": "The yen", "GBP": "The pound"}


def _utc(t: Any) -> datetime:
    if isinstance(t, datetime):
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    x = datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    return x if x.tzinfo else x.replace(tzinfo=timezone.utc)


# --- the live universe ----------------------------------------------------------------------------------------------------------------


def snapshot(fetch: Any) -> list[dict[str, Any]]:
    """Every market on Hyperliquid's main and xyz dex: one read each. Rows: coin ("BTC", "xyz:NVDA"), dex, mark, prev (the price 24 h
    ago), vol (24 h notional, USD), oi_usd, funding_apr (percent a year)."""
    out = []
    for dex in ("", "xyz"):
        try:
            meta, ctxs = fetch.post(HL_API, {"type": "metaAndAssetCtxs", **({"dex": dex} if dex else {})})
        except Exception as e:  # noqa: BLE001 - one dex unreadable: the other still counts
            log.warning("watch: Hyperliquid %s snapshot failed: %s", dex or "main", type(e).__name__)
            continue
        for u, c in zip((meta or {}).get("universe") or [], ctxs or []):
            try:
                mark, prev = float(c.get("markPx") or c["oraclePx"]), float(c["prevDayPx"])
                row = {"coin": str(u["name"]), "dex": dex, "mark": mark, "prev": prev, "vol": float(c.get("dayNtlVlm") or 0),
                       "oi_usd": float(c.get("openInterest") or 0) * mark, "funding_apr": float(c.get("funding") or 0) * 24 * 365 * 100}
            except (KeyError, TypeError, ValueError):
                continue
            if row["mark"] > 0 and row["prev"] > 0 and not u.get("isDelisted"):
                out.append(row)
    return out


def market_of(coin: str) -> dict[str, str]:
    """Name, class and the case subject for a Hyperliquid coin (the lane's own names where it watches the market)."""
    from app.newsdesk import marketlane as ml

    for inst in ml.INSTRUMENTS.values():
        if inst.coin == coin:
            from app.intel.investigate import LANE_CLASS, LANE_CLASS_BY_KEY

            return {"subject": inst.key, "name": inst.name, "cls": LANE_CLASS_BY_KEY.get(inst.key, LANE_CLASS.get(inst.cls, "macro"))}
    if coin.startswith("xyz:"):
        t = coin[4:]
        return {"subject": t, "name": XYZ_NAME.get(t, t), "cls": XYZ_CLASS.get(t, "stock")}
    return {"subject": coin, "name": coin, "cls": "crypto"}


def _daily(ctx: Any, coin: str, now: datetime) -> list[dict[str, Any]]:
    rows = ctx.candles(coin, "1d", now - timedelta(days=HISTORY_DAYS), now)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return [r for r in rows if r.get("n", 1) > 0 and r["t"] < today.timestamp() * 1000]  # complete UTC days only


def move_stats(pct: float, daily: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The 24 h move against the market's own daily moves: z (against the last 90), and how many days back a bigger one happened."""
    closes = [r["c"] for r in daily if r.get("c")]
    if len(closes) < 40:
        return None
    moves = [(b / a - 1) * 100 for a, b in zip(closes, closes[1:]) if a > 0]
    last90 = moves[-90:]
    sd = statistics.pstdev(last90)
    if sd <= 0:
        return None
    bigger = next((i for i, m in enumerate(reversed(moves)) if abs(m) >= abs(pct)), None)
    return {"z": round(abs(pct) / sd, 2), "sd": round(sd, 3), "days_since_bigger": (bigger + 1) if bigger is not None else len(moves),
            "history_days": len(moves)}


def score_move(z: float, pct: float, cls: str, subject: str, days_since_bigger: int, isolated: bool | None = None) -> float:
    w = CLASS_WEIGHT["crypto_major"] if (cls == "crypto" and subject in MAJORS) else CLASS_WEIGHT.get(cls, 0.7)
    s = 40 * min(z / 6, 1.0) + 25 * min(abs(pct) / 15, 1.0) + 20 * min(days_since_bigger / 365, 1.0) + (10 if isolated else 0)
    return round(min(100.0, s * w + 5), 1)


def peers(row: dict[str, Any], liquid: list[dict[str, Any]], k: int = 2) -> list[str]:
    """The k most traded other markets of the same class in the same snapshot: what an unexpected mover is read against over the same
    window (investigate.plan), so a stock nobody watches is compared with its own kind and not only with the index."""
    cls = market_of(row["coin"])["cls"]
    same = [r for r in liquid if r["coin"] != row["coin"] and r["dex"] == row["dex"] and market_of(r["coin"])["cls"] == cls]
    return [r["coin"] for r in sorted(same, key=lambda r: -r["vol"])[:k]]


def move_trigger(row: dict[str, Any], st: dict[str, Any], now: datetime) -> dict[str, Any]:
    from app.intel import investigate as INV

    m = market_of(row["coin"])
    pct = (row["mark"] / row["prev"] - 1) * 100
    end_ms = int(now.replace(minute=0, second=0, microsecond=0).timestamp() * 1000) - 3_600_000
    return {"kind": "move", "detector": "universe_sweep", "subject": m["subject"], "coin": row["coin"], "name": m["name"], "cls": m["cls"],
            "lane_class": "", "pct": round(pct, 4), "hours": 24, "start": INV._iso(now - timedelta(hours=24)), "t_move": INV._iso(now),
            "price": row["mark"], "ref": row["prev"], "line": round(Z_MOVE * st["sd"], 3), "direction": "up" if pct > 0 else "down",
            "t_end_ms": end_ms, "t_end": datetime.fromtimestamp(end_ms / 1000, tz=timezone.utc).isoformat(), "sources": [row.get("venue", "hyperliquid")],
            "z": st["z"], "days_since_bigger": st["days_since_bigger"], "volume_usd": round(row["vol"]),
            "score": score_move(st["z"], pct, m["cls"], m["subject"], st["days_since_bigger"])}


def crowding_trigger(row: dict[str, Any], detector: str, facts: dict[str, Any], now: datetime) -> dict[str, Any]:
    m = market_of(row["coin"])
    w = CLASS_WEIGHT["crypto_major"] if (m["cls"] == "crypto" and m["subject"] in MAJORS) else CLASS_WEIGHT.get(m["cls"], 0.7)
    size = {"funding_extreme": min(abs(row["funding_apr"]) / 300, 1.0), "oi_jump": min(facts.get("oi_change", 0) / 1.0, 1.0),
            "volume_spike": min(facts.get("volume_ratio", 0) / 12, 1.0)}[detector]
    big = min(math.log10(max(row["oi_usd"], 1)) / 9, 1.0)  # $1bn of open interest = 1
    return {"kind": "crowding", "detector": detector, "subject": m["subject"], "coin": row["coin"], "name": m["name"], "cls": m["cls"],
            "at": now.isoformat(), "day": now.date().isoformat(), "price": row["mark"], "pct_24h": round((row["mark"] / row["prev"] - 1) * 100, 3),
            "funding_apr": round(row["funding_apr"], 2), "oi_usd": round(row["oi_usd"]), "volume_usd": round(row["vol"]), **facts,
            "sources": ["hyperliquid"], "score": round(min(100.0, (45 * size + 35 * big + 10) * w), 1)}


def sweep(ctx: Any, rows: list[dict[str, Any]], state: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    """The unusual markets in one snapshot (see the module docstring). `state` keeps the open-interest readings of the last day."""
    liquid = [r for r in rows if r["vol"] >= SWEEP_MIN_VOLUME.get(r["dex"], 2e6)]
    out: list[dict[str, Any]] = []
    # price: the biggest raw movers, then each against its own history
    movers = sorted((r for r in liquid if abs(r["mark"] / r["prev"] - 1) * 100 >= MIN_MOVE_PCT), key=lambda r: -abs(r["mark"] / r["prev"] - 1))
    for r in movers[:SWEEP_CANDIDATES]:
        pct = (r["mark"] / r["prev"] - 1) * 100
        try:
            daily = _daily(ctx, r["coin"], now)
        except Exception as e:  # noqa: BLE001
            log.warning("watch: candles %s failed: %s", r["coin"], type(e).__name__)
            continue
        st = move_stats(pct, daily)
        if st and (st["z"] >= Z_MOVE or (st["z"] >= Z_RARE and st["days_since_bigger"] >= min(RARE_DAYS, st["history_days"]) and st["history_days"] >= 90)):
            out.append({**move_trigger(r, st, now), "peers": peers(r, liquid)})
        if st and daily and "v" in daily[-1]:
            med = statistics.median([d["c"] * d["v"] for d in daily[-30:]])
            if med > 0 and r["vol"] / med >= VOLUME_SPIKE:
                out.append(crowding_trigger(r, "volume_spike", {"volume_ratio": round(r["vol"] / med, 2), "volume_median_usd": round(med)}, now))
    # positioning: funding at an extreme; open interest jumping against the reading about a day ago
    oi_hist = dict(state.get("oi") or {})
    for r in liquid:
        if abs(r["funding_apr"]) >= FUNDING_APR and r["oi_usd"] >= OI_MIN_USD:
            out.append(crowding_trigger(r, "funding_extreme", {"side": "longs pay" if r["funding_apr"] > 0 else "shorts pay"}, now))
        past = [(t, v) for t, v in (oi_hist.get(r["coin"]) or []) if 20 * 3600 <= now.timestamp() - t <= 28 * 3600]
        if past and r["oi_usd"] >= OI_MIN_USD:
            t0, v0 = min(past, key=lambda p: abs(now.timestamp() - p[0] - 24 * 3600))
            if v0 > 0 and r["oi_usd"] / v0 - 1 >= OI_JUMP:
                out.append(crowding_trigger(r, "oi_jump", {"oi_change": round(r["oi_usd"] / v0 - 1, 4), "oi_before_usd": round(v0),
                                                           "oi_before_at": datetime.fromtimestamp(t0, tz=timezone.utc).isoformat()}, now))
    for r in liquid:  # one reading an hour per market, the last 30 hours
        h = [p for p in (oi_hist.get(r["coin"]) or []) if now.timestamp() - p[0] <= 30 * 3600]
        if not h or now.timestamp() - h[-1][0] >= 3500:
            h.append((int(now.timestamp()), round(r["oi_usd"])))
        oi_hist[r["coin"]] = h
    state["oi"] = {k: v for k, v in oi_hist.items() if v}
    return out


# --- the Terminal's real-time signals ---------------------------------------------------------------------------------------------------


def signal_trigger(sig: Any, tickers: dict[int, str] | None = None) -> dict[str, Any] | None:
    """One ed_signals row as a case trigger. Filings, isolated / extreme moves, cross-market patterns and records; exchange notices are
    an outlet's words about itself, not evidence, and are left to the editor."""
    from app.intel import investigate as INV
    from app.newsdesk import marketlane as ml

    f, at = dict(sig.facts or {}), _utc(sig.at)
    if sig.kind == "filing":
        cik = int(f.get("cik") or 0)
        tick = (tickers or {}).get(cik, "")
        items = f.get("items") or {}
        return {"kind": "filing", "detector": "sec_8k", "subject": tick or f.get("name") or str(cik), "ticker": tick, "cik": cik,
                "name": f.get("name") or f.get("company"), "company": f.get("company"), "form": f.get("form", "8-K"), "items": items,
                "accession": f.get("accession"), "url": sig.url, "at": at.isoformat(), "cls": "stock", "sources": ["sec_edgar"],
                "signal": sig.key, "score": round(min(100.0, 45 + 8 * len(items) + (15 if any(k in items for k in ("1.01", "2.01", "5.02", "1.03", "2.06", "4.02")) else 0)), 1)}
    if sig.kind in ("market", "anomaly") and f.get("asset") in ml.INSTRUMENTS:
        inst = ml.INSTRUMENTS[f["asset"]]
        hours = 1 if f.get("window") == "1h" else 24
        pct, price = float(f["pct"]), float(f["price"])
        t = INV.lane_trigger(inst, pct=pct, hours=hours, t_start=at - timedelta(hours=hours), t_move=at, price=price, ref=price / (1 + pct / 100),
                             line=float(f.get("line") or 0), t_end_ms=int(at.replace(minute=0, second=0, microsecond=0).timestamp() * 1000) - 3_600_000)
        t.update(detector=f"signal_{sig.kind}", isolated=bool(f.get("isolated")), ratio=f.get("ratio"), signal=sig.key,
                 score=score_move(float(f.get("ratio") or 1) * 2, pct, t["cls"], t["subject"], 0, bool(f.get("isolated"))))
        return t
    if sig.kind == "cross":
        assets = f.get("assets") or []
        return {"kind": "cross", "detector": f"signal_{f.get('pattern', 'cross')}", "subject": "+".join(a["asset"] for a in assets[:4]),
                "pattern": f.get("pattern"), "window": f.get("window"), "assets": assets, "classes": f.get("classes") or [], "at": at.isoformat(),
                "title": sig.title, "cls": "macro", "sources": ["hyperliquid"], "signal": sig.key,
                "score": round(min(100.0, 40 + 8 * len(assets) + 10 * len(f.get("classes") or [])), 1)}
    return None


def new_signals(db: Session, state: dict[str, Any], limit: int = 200) -> list[Any]:
    from app.models.benchmark import EdSignal

    cursor = int(state.get("signal_id") or 0)
    if cursor == 0:  # first pass: start from now, never replay the whole history
        state["signal_id"] = int(db.scalar(select(func.max(EdSignal.id))) or 0)
        return []
    rows = list(db.scalars(select(EdSignal).where(EdSignal.id > cursor, EdSignal.kind.in_(SIGNAL_KINDS)).order_by(EdSignal.id).limit(limit)))
    if rows:
        state["signal_id"] = rows[-1].id
    return rows


# --- the pass --------------------------------------------------------------------------------------------------------------------------


def batch_due(db: Session, state: dict[str, Any], now: datetime) -> bool:
    """Market Memory has rows newer than the last batch run (and the last run is BATCH_MIN_GAP old)."""
    from app.models.market_memory import MmSeries

    newest = db.scalar(select(func.max(MmSeries.fetched_at)))
    last = state.get("batch_at")
    if newest is None:
        return False
    if last and (now - _utc(last)) < BATCH_MIN_GAP:
        return False
    if last and _utc(newest) <= _utc(state.get("batch_data") or last):
        return False
    state["batch_at"], state["batch_data"] = now.isoformat(), _utc(newest).isoformat()
    return True


def watch(db: Session, ctx: Any, settings: Any, now: datetime, *, discover: Any = None) -> dict[str, Any]:
    """One continuous-detection pass. Returns counts per input and the opened case ids. `discover(now)` -> [(trigger, finding)] runs the
    batch detector families (investigate.tick passes it)."""
    from app.intel import investigate as INV
    from app.terminal.signals import _setting

    st_row, state = _setting(db, STATE_KEY, now)
    db.commit()  # the network reads below take a while: hold no write lock over them
    counts = {"sweep": 0, "signals": 0, "releases": 0, "batch": 0, "errors": 0}
    trigs: list[tuple[str, dict[str, Any], Any]] = []
    try:
        trigs += [("sweep", t, None) for t in sweep(ctx, snapshot(ctx.fetch), state, now)]
    except Exception as e:  # noqa: BLE001
        counts["errors"] += 1
        log.warning("watch: sweep failed: %s", e)
    try:
        sigs = new_signals(db, state)
        ticks = {}
        if any(s.kind == "filing" for s in sigs):
            try:
                t2c = ctx.tickers()[0]
                ticks = {cik: t for t, cik in t2c.items()}
            except Exception:  # noqa: BLE001
                ticks = {}
        trigs += [("signals", t, None) for t in (signal_trigger(s, ticks) for s in sigs) if t]
    except Exception as e:  # noqa: BLE001
        counts["errors"] += 1
        log.warning("watch: signals failed: %s", e)
    try:
        trigs += [("releases", t, None) for t in INV.release_triggers(ctx, now - RELEASE_LOOKBACK, now - RELEASE_WAIT)]
    except Exception as e:  # noqa: BLE001
        counts["errors"] += 1
        log.warning("watch: releases failed: %s", e)
    if discover is not None and batch_due(db, state, now):
        try:
            trigs += [("batch", t, f) for t, f in discover(now)]
        except Exception as e:  # noqa: BLE001
            counts["errors"] += 1
            log.warning("watch: batch detection failed: %s", e)
    opened: list[int] = []
    for src, t, finding in sorted(trigs, key=lambda x: -float(x[1].get("score") or 0)):
        if len(opened) >= MAX_OPEN_PER_PASS:
            break
        c, new = INV.open_case(db, t, finding=finding, origin=f"watch:{src}", now=now)
        if new:
            counts[src] += 1
            opened.append(c.id)
    st_row.value = state
    st_row.updated_at = now
    db.commit()
    return {**counts, "opened": opened, "seen": len(trigs)}
