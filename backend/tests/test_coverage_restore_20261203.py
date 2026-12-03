"""Coverage restored without Telegram reads (owner, 2026-12-03: t.me/s previews paused for Telegram's terms).

1. OKX and Bybit listing / delisting / halt notices come from each exchange's own public announcement API (fixtures: replies recorded on
   2026-12-03 from api.bybit.com/v5/announcements/index and www.okx.com/api/v5/support/announcements, trimmed to a few notices).
2. No t.me request is made anywhere: every job that used to read a Telegram preview runs against a transport that fails on t.me hosts."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from sqlalchemy.orm import Session

from app.terminal import signals as sg

UTC = timezone.utc
FIX = Path(__file__).parent / "fixtures" / "exchange_announcements"
BYBIT = json.loads((FIX / "bybit_20261203.json").read_text(encoding="utf-8"))
OKX = json.loads((FIX / "okx_20261203.json").read_text(encoding="utf-8"))


class NoTelegram(httpx.AsyncBaseTransport):
    """Answers the exchanges' APIs from the fixtures, every other host 404; any Telegram host fails the test."""

    def __init__(self) -> None:
        self.urls: list[str] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host in ("t.me", "telegram.me", "telegram.org") or host.endswith(".t.me") or host.endswith(".telegram.org"):
            raise AssertionError(f"no Telegram read may be made: {request.url}")
        self.urls.append(str(request.url))
        if host == "api.bybit.com":
            return httpx.Response(200, json=BYBIT)
        if host == "www.okx.com":
            return httpx.Response(200, json=OKX)
        return httpx.Response(404)


# ------------------------------------------------------------------ the exchanges' own APIs

def test_bybit_parser_on_the_real_reply_keeps_listings_and_delistings_only() -> None:
    got = sg.bybit_signals(BYBIT)
    titles = [s["title"] for s in got]
    assert titles == ["Bybit: New listing: Listing of YINNUSDT on Bybit TradFi Perpetual on Dec 1, 2026, 10:00AM UTC",
                      "Bybit: New listing: Listing of BILIUSDT on Bybit TradFi Perpetual on Dec 1, 2026, 10:00AM UTC",
                      "Bybit: Bybit to Delist 2 Token(s) on Dec 8, 2026",
                      "Bybit: Delisting of STORJUSDT Perpetual Contract"]  # the campaign and the network upgrade are not exchange events
    first = got[0]
    assert first["facts"] == {"exchange": "Bybit", "type": "listing", "ticker": "YINN", "category": "new_crypto", "tags": ["Derivatives", "Institutions"]}
    assert first["url"].startswith("https://announcements.bybit.com/en-US/article/new-listing-listing-of-yinnusdt")
    assert first["at"] == datetime.fromtimestamp(BYBIT["result"]["list"][2]["publishTime"] / 1000, UTC)  # publishTime, ms
    assert first["key"].startswith("bybit:new-listing-listing-of-yinnusdt") and "t.me" not in first["url"]
    assert [s["facts"]["type"] for s in got[2:]] == ["delisting", "delisting"]
    assert got[2]["facts"]["ticker"] is None and got[3]["facts"]["ticker"] == "STORJ"


def test_okx_parser_on_the_real_reply() -> None:
    got = sg.okx_signals(OKX)
    assert [(s["title"], s["facts"]["type"], s["facts"]["ticker"]) for s in got] == [
        ("OKX: OKX Event Contract — Phased Suspension of New Hit & Between Events", "suspension", None),
        ("OKX: OKX to list SLX/USDT (Solstice) for spot trading", "listing", "SLX"),
        ("OKX: OKX will launch PROS/USD and PROS/EUR for spot trading", "listing", "PROS"),
        ("OKX: OKX to delist perpetual futures for KITEUSDT", "delisting", "KITE")]  # the P2P promo and the options notice are not
    assert got[1]["facts"]["exchange"] == "OKX" and got[1]["facts"]["category"] == "announcements-new-listings"
    assert got[1]["at"] == datetime.fromtimestamp(int(OKX["data"][0]["details"][3]["pTime"]) / 1000, UTC)  # pTime: ms, as a string
    assert got[1]["url"].startswith("https://www.okx.com/") and got[1]["key"] == "okx:okx-to-list-slx-usdt-solstice-for-spot-trading"


def test_an_error_reply_is_an_error_not_an_empty_list() -> None:
    for parse, body in ((sg.bybit_signals, {"retCode": 10006, "retMsg": "Too many visits!"}), (sg.okx_signals, {"code": "50011", "msg": "Rate limit"})):
        try:
            parse(body)
        except ValueError as e:
            assert "Too many" in str(e) or "Rate limit" in str(e)
        else:
            raise AssertionError("an error reply must raise")


def test_classification_is_the_one_the_channels_used() -> None:
    assert sg.exchange_kind("Bybit will list MEGA for spot trading") == "listing"
    assert sg.exchange_kind("OKX to delist WBTC, JST and BTT spot trading pairs") == "delisting"
    assert sg.exchange_kind("Bybit temporarily halts deposits and withdrawals on the Solana network") == "suspension"
    assert sg.exchange_kind("Join the trading competition: listing rewards up to 50,000 USDT") is None  # a campaign
    assert sg.exchange_kind("How to set up a Bitcoin savings plan on OKX") is None


def test_the_job_reads_the_apis_never_telegram_and_reports_health(db: Session) -> None:
    now = datetime.fromtimestamp(BYBIT["result"]["list"][2]["publishTime"] / 1000, UTC) + timedelta(hours=1)
    transport = NoTelegram()

    async def run() -> list:
        async with httpx.AsyncClient(transport=transport) as c:
            state: dict = {}
            out = await sg.read_sources(db, c, now, state)
            return [out, state]

    found, state = asyncio.run(run())
    by_src = {s["src"] for s in found if s["kind"] == "exchange"}
    assert {"bybit", "okx"} <= by_src
    bybit = [s for s in found if s["src"] == "bybit"]
    assert len(bybit) == 4 and all(s["source"] == "Bybit" for s in bybit)  # three lists, one signal per notice
    assert sum(1 for u in transport.urls if "api.bybit.com/v5/announcements/index" in u) == 3
    assert sum(1 for u in transport.urls if "okx.com/api/v5/support/announcements" in u) == 3
    h = state["health"]
    assert h["bybit"]["error"] is None and h["bybit"]["items"] == 4 and h["okx"]["error"] is None
    assert sg.SOURCE_NAMES["okx"] == "OKX (announcements API)" and not hasattr(sg, "TG_CHANNELS") and not hasattr(sg, "channel_signals")


def test_a_refused_list_shows_in_health() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "api.bybit.com":
            return httpx.Response(403, text="forbidden")
        return httpx.Response(404)

    async def run() -> dict:
        state: dict = {"health": {k: {"at": datetime.now(UTC).isoformat()} for k in sg.INTERVAL if k != "bybit"}}
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            await sg.read_sources(None, c, datetime.now(UTC), state)  # type: ignore[arg-type]
        return state

    h = asyncio.run(run())["health"]["bybit"]
    assert "3 of 3 lists failed: HTTP 403 (blocked here)" == h["error"] and h["fails"] == 1
