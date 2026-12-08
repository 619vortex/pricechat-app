"""pricechat.live/earn/gummy (owner, 2026-12-01): verified live DEX data only, hidden when unavailable, GUMMY's mood from real trades."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.earn import gummy_market as gm

PAIR = {"chainId": "solana", "dexId": "raydium", "pairAddress": "FMiecMsYhPdBf94zZKa7i6inK1GX7aypLf7QewNz1i6w",
        "baseToken": {"address": gm.MINT, "symbol": "GUMMY"}, "quoteToken": {"symbol": "SOL"}, "priceUsd": "0.0001878",
        "txns": {"h1": {"buys": 2, "sells": 1}, "h24": {"buys": 9, "sells": 12}}, "volume": {"h24": 2123.99, "h1": 80.5},
        "priceChange": {"h24": 13.4}, "liquidity": {"usd": 104980.44}, "fdv": 148862, "marketCap": 148862}
SMALL = {**PAIR, "pairAddress": "x2", "dexId": "orca", "priceUsd": "0.00019", "txns": {"h1": {"buys": 1, "sells": 0}, "h24": {"buys": 1, "sells": 1}},
         "volume": {"h24": 10.0, "h1": 1.0}, "liquidity": {"usd": 500.0}, "priceChange": {"h24": -50}}
OTHER = {**PAIR, "baseToken": {"address": "SomeOtherMint", "symbol": "GUMMY"}, "liquidity": {"usd": 9e9}}


def _transport(payload: Any, status: int = 200) -> httpx.MockTransport:
    return httpx.MockTransport(lambda req: httpx.Response(status, json=payload))


def test_figures_come_from_the_real_pairs_of_this_mint_only() -> None:
    s = gm.summarise([PAIR, SMALL, OTHER])
    assert s["price_usd"] == 0.0001878 and s["change_24h_pct"] == 13.4 and s["market_cap_usd"] == 148862  # the most liquid pair
    assert s["liquidity_usd"] == 104980.44 + 500.0 and s["volume_24h_usd"] == 2123.99 + 10.0  # summed over this mint's pairs
    assert (s["buys_24h"], s["sells_24h"], s["trades_1h"], s["pairs"]) == (10, 13, 4, 2)
    assert s["holders"] is None  # no verified source: hidden, never guessed


def test_missing_fields_stay_missing() -> None:
    bare = {"baseToken": {"address": gm.MINT}, "priceUsd": "0.0002", "txns": {}, "volume": {}, "priceChange": {}}
    s = gm.summarise([bare])
    assert s["price_usd"] == 0.0002 and s["liquidity_usd"] is None and s["volume_24h_usd"] is None and s["buys_24h"] is None
    assert s["market_cap_usd"] is None and s["change_24h_pct"] is None and s["trades_1h"] is None
    assert gm.summarise([OTHER]) == {}


def test_gummy_sleeps_when_nobody_trades_and_wakes_with_real_trades() -> None:
    assert [gm.mood_of(n) for n in (None, 0, 2, 3, 11, 12, 39, 40, 500)] == [
        "asleep", "asleep", "asleep", "stirring", "stirring", "awake", "awake", "partying", "partying"]


def test_a_failed_read_keeps_the_last_good_figures_marked_stale_and_never_invents_any() -> None:
    gm._cache.clear()
    assert asyncio.run(gm.market(_transport([], 500), now=1000.0)) == {}  # nothing yet: nothing shown
    good = asyncio.run(gm.market(_transport([PAIR]), now=2000.0))
    assert good["price_usd"] == 0.0001878 and good["stale"] is False
    assert asyncio.run(gm.market(_transport([], 500), now=2010.0))["price_usd"] == 0.0001878  # cached 30 s
    stale = asyncio.run(gm.market(_transport([], 500), now=2100.0))
    assert stale["price_usd"] == 0.0001878 and stale["stale"] is True
    gm._cache.clear()


def test_the_chart_is_our_own_samples_one_a_minute_for_24_hours(db: Session) -> None:
    t0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    data = gm.summarise([PAIR])
    assert gm.chart(db) == []  # no invented history
    gm.record(db, data, t0)
    gm.record(db, data, t0 + timedelta(seconds=20))  # same minute: not added
    gm.record(db, data, t0 + timedelta(minutes=1))
    assert len(gm.chart(db)) == 2
    assert gm.record(db, {**data, "stale": True}, t0 + timedelta(minutes=2)) == 0  # a stale read is never charted
    gm.record(db, data, t0 + timedelta(hours=24, minutes=1))  # the first point falls out of the window
    assert [p[0] for p in gm.chart(db)] == [int((t0 + timedelta(minutes=1)).timestamp()), int((t0 + timedelta(hours=24, minutes=1)).timestamp())]


def test_the_page_endpoint_is_public_and_shows_only_real_figures(client: TestClient, monkeypatch: Any) -> None:
    gm._cache.clear()

    async def fake_fetch(transport: Any = None) -> list[dict[str, Any]]:
        return [PAIR]

    monkeypatch.setattr(gm, "fetch", fake_fetch)
    client.cookies.clear()
    r = client.get("/api/earn/gummy")
    assert r.status_code == 200
    body = r.json()
    assert body["token"]["mint"] == gm.MINT and body["source"]["name"] == "DEX Screener"
    assert body["market"]["price_usd"] == 0.0001878 and body["market"]["holders"] is None and body["mood"] == "stirring"
    assert body["chart"] == []
    gm._cache.clear()
