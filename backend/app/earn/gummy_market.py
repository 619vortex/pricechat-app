"""GUMMY on pricechat.live/earn/gummy (owner, 2026-12-01): the token's live market figures and GUMMY's mood from real trading.

Source: DEX Screener's public API (docs.dexscreener.com/api: commercial use allowed, no attribution required; we credit it anyway).
The token is the one DEX Screener lists with the official links (gummyonsol.com, x.com/gummyonsolana, t.me/thegummyonsolana).

Rules (owner): verified live data only; no fake counters, simulated volume or placeholder statistics; a figure we can't get is
None and the page hides it. Unique holders: DEX Screener doesn't give it and there is no verified free source wired yet, so it is None.
The live chart is built from our own samples of DEX Screener's price (one a minute, the last 24 hours, kept in ex_settings), so it
starts when sampling starts and never shows invented history.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.gummy_game import characters

log = logging.getLogger(__name__)

MINT = "H7bTHGb5Cvo5fGe5jBDNDPUv8KykQnzyZA3qZ8sH7yxw"
URL = f"https://api.dexscreener.com/tokens/v1/solana/{MINT}"
KEY = "earn.gummy.samples"
KEEP = timedelta(hours=24)
CACHE_SECONDS = 30
LINKS = {"website": "https://gummyonsol.com/", "x": "https://x.com/gummyonsolana", "telegram": "https://t.me/thegummyonsolana",
         "dexscreener": f"https://dexscreener.com/solana/{MINT}"}

# GUMMY's mood: real trades on the DEX in the last hour (buys + sells), the clearest organic signal DEX Screener gives
MOODS = ((0, "asleep"), (3, "stirring"), (12, "awake"), (40, "partying"))

_cache: dict[str, Any] = {}  # GUMMY's; another character's: _caches
_caches: dict[str, dict[str, Any]] = {}


def _c() -> dict[str, Any]:
    key = characters.current().key
    return _cache if key == "gummy" else _caches.setdefault(key, {})


def mood_of(trades_1h: int | None) -> str:
    n = int(trades_1h or 0)
    level = "asleep"
    for floor, name in MOODS:
        if n >= floor:
            level = name
    return level


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None  # NaN -> None


def summarise(pairs: list[dict[str, Any]]) -> dict[str, Any]:
    """The token's figures from DEX Screener's pairs: price, change and market cap from the most liquid pair; liquidity, volume and
    trade counts summed over every pair of this mint (as a buyer sees the whole market)."""
    pairs = [p for p in pairs or [] if str((p.get("baseToken") or {}).get("address")) == characters.current().mint]
    if not pairs:
        return {}
    main = max(pairs, key=lambda p: _num((p.get("liquidity") or {}).get("usd")) or 0)

    def total(get: Any) -> float | None:
        vals = [v for v in (get(p) for p in pairs) if v is not None]
        return sum(vals) if vals else None

    def tx(window: str, side: str) -> int | None:
        vals = [((p.get("txns") or {}).get(window) or {}).get(side) for p in pairs]
        vals = [int(v) for v in vals if isinstance(v, (int, float))]
        return sum(vals) if vals else None

    buys_1h, sells_1h = tx("h1", "buys"), tx("h1", "sells")
    trades_1h = (buys_1h or 0) + (sells_1h or 0) if buys_1h is not None or sells_1h is not None else None
    return {
        "price_usd": _num(main.get("priceUsd")),
        "market_cap_usd": _num(main.get("marketCap")) or _num(main.get("fdv")),
        "liquidity_usd": total(lambda p: _num((p.get("liquidity") or {}).get("usd"))),
        "volume_24h_usd": total(lambda p: _num((p.get("volume") or {}).get("h24"))),
        "volume_1h_usd": total(lambda p: _num((p.get("volume") or {}).get("h1"))),
        "change_24h_pct": _num((main.get("priceChange") or {}).get("h24")),
        "buys_24h": tx("h24", "buys"), "sells_24h": tx("h24", "sells"),
        "buys_1h": buys_1h, "sells_1h": sells_1h, "trades_1h": trades_1h,
        "pairs": len(pairs), "main_pair": str(main.get("pairAddress") or ""), "dex": str(main.get("dexId") or ""),
        "holders": None,  # no verified source yet: hidden on the page
    }


async def fetch(transport: httpx.AsyncBaseTransport | None = None) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(timeout=10, transport=transport, headers={"User-Agent": "PriceChat/1.0"}) as c:
        r = await c.get(f"https://api.dexscreener.com/tokens/v1/solana/{characters.current().mint}")
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else list(data.get("pairs") or [])


async def market(transport: httpx.AsyncBaseTransport | None = None, now: float | None = None) -> dict[str, Any]:
    """The figures, cached CACHE_SECONDS. On a failed read the last good figures are kept and marked stale; none ever invented."""
    now = now or time.time()
    cache = _c()
    if cache.get("at") and now - cache["at"] < CACHE_SECONDS:
        return cache["data"]
    try:
        data = summarise(await fetch(transport))
        if data:
            cache.update(at=now, data={**data, "updated_at": datetime.fromtimestamp(now, timezone.utc).isoformat(), "stale": False})
    except Exception as e:  # noqa: BLE001 - the page shows the last good figures, marked stale, or nothing
        log.info("earn %s: DEX Screener read failed (%s)", characters.current().key, type(e).__name__)
        if cache.get("data"):
            cache["data"] = {**cache["data"], "stale": True}
            cache["at"] = now
    return cache.get("data") or {}


def _store(db: Session, now: datetime) -> tuple[Any, dict[str, Any]]:
    from app.models.exchange import ExSetting

    key = characters.current().market_key
    st = db.get(ExSetting, key)
    if st is None:
        st = ExSetting(key=key, value={"points": []}, updated_at=now)
        db.add(st)
        db.flush()
    return st, dict(st.value or {"points": []})


def record(db: Session, data: dict[str, Any], now: datetime) -> int:
    """Add one sample [unix, price] (at most one a minute) and drop those older than KEEP. Returns the number kept."""
    price = data.get("price_usd")
    if price is None or data.get("stale"):
        return 0
    st, v = _store(db, now)
    pts = [p for p in v.get("points") or [] if p[0] >= (now - KEEP).timestamp()]
    if not pts or now.timestamp() - pts[-1][0] >= 55:
        pts.append([int(now.timestamp()), price])
    st.value = {"points": pts}
    st.updated_at = now
    db.commit()
    return len(pts)


def chart(db: Session) -> list[list[float]]:
    from app.models.exchange import ExSetting

    st = db.get(ExSetting, characters.current().market_key)
    return list((st.value or {}).get("points") or []) if st is not None else []


async def state(db: Session, transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    data = await market(transport)
    c = characters.current()
    return {"token": {"symbol": c.name, "name": c.name, "chain": "Solana", "mint": c.mint, "links": c.links},
            "market": data or None, "mood": mood_of((data or {}).get("trades_1h")) if data else None,
            "chart": chart(db), "source": {"name": "DEX Screener", "url": c.links["dexscreener"]}}


async def tick(db: Session, now: datetime, transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    """The sampler job (earn.gummy, every minute): one fresh read, one chart point."""
    _c().clear()
    data = await market(transport)
    return {"kept": record(db, data, now), "price": data.get("price_usd") if data else None}
