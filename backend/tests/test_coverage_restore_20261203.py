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


# ------------------------------------------------------------------ the benchmark against independent outlets

from app.models.benchmark import EdDecision, TbPost  # noqa: E402
from app.models.newsdesk import NdStory, NdTelegramPost  # noqa: E402
from app.terminal import benchmark as bench  # noqa: E402
from app.terminal import reference  # noqa: E402

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
T0 = NOW - timedelta(hours=8)
A = "SEC sues Coinbase over staking program, shares plunge"
B = "Michael Saylor's Strategy buys another 457 BTC"
C = "Nvidia shares jump 6% after record quarterly revenue"
E = "Japan hosts state banquet for visiting Thai king"


def _story(db: Session, title: str, source: str, at: datetime, tier: int = 1) -> None:
    n = len(db.new) + (db.query(NdStory).count())
    db.add(NdStory(link=f"https://example.com/{n}-{source.replace(' ', '')}", title=title, source=source, tier=tier,
                   created_at=at + timedelta(minutes=2), published_at=at))


def _ours(db: Session, title: str, at: datetime, mid: int) -> None:
    db.add(NdTelegramPost(story_link=f"https://example.com/ours/{mid}", title=title, headline=title, text=title, source="Reuters", status="delivered",
                          chat="@Pricechatupdates", message_id=mid, delivered_at=at))


def seed_reference(db: Session) -> None:
    _story(db, A, "Reuters", T0)  # two owners; we posted 30 min after the first outlet: we_later
    _story(db, "Coinbase shares plunge as SEC sues exchange over staking", "Bloomberg", T0 + timedelta(minutes=12))
    _ours(db, "SEC sues Coinbase over staking program", T0 + timedelta(minutes=30), 501)
    _story(db, B, "The Block", T0 + timedelta(hours=1), tier=2)  # we posted 10 min before any outlet: we_first
    _story(db, "Strategy buys 457 Bitcoin worth $28 million", "CoinDesk", T0 + timedelta(hours=1, minutes=5), tier=2)
    _ours(db, "Strategy buys 457 Bitcoin", T0 + timedelta(minutes=50), 502)
    _story(db, C, "CNBC", T0 + timedelta(hours=2))  # two owners, our subject, nothing of ours: missed
    _story(db, "Nvidia stock rises 6% on record revenue", "Financial Times", T0 + timedelta(hours=2, minutes=8))
    _story(db, "Bitcoin falls under $57,000 for the first time in over 2 years", "MarketWatch", T0 + timedelta(hours=3))  # one owner (Dow Jones)
    _story(db, "Bitcoin Falls Below $57,000 to Two-Year Low", "Wall Street Journal", T0 + timedelta(hours=3, minutes=4))
    _story(db, E, "The Guardian", T0 + timedelta(hours=4))  # two owners, not our subject: out of scope
    _story(db, "Japan state banquet welcomes Thai king on visit", "BBC", T0 + timedelta(hours=4, minutes=3))
    db.commit()


def test_reference_needs_two_independent_owners() -> None:
    def it(i: int, title: str, outlet: str, minutes: int, tier: int = 1) -> dict:
        return {"id": i, "at": T0 + timedelta(minutes=minutes), "outlet": outlet, "owner": reference.owner_of(outlet), "tier": tier, "title": title,
                "link": f"https://example.com/{i}"}

    stories = reference.build([
        it(1, A, "Reuters", 0), it(2, "Coinbase shares plunge as SEC sues exchange over staking", "Bloomberg", 12),
        it(3, "Bitcoin falls under $57,000 for the first time in over 2 years", "MarketWatch", 60),
        it(4, "Bitcoin Falls Below $57,000 to Two-Year Low", "Wall Street Journal", 64),  # same owner as MarketWatch
        it(5, C, "CNBC", 120), it(6, "Nvidia stock rises 6% on record revenue", "NBC News", 125),  # both Comcast
        it(7, "Fed cuts interest rates by 25 basis points", "Federal Reserve", 200, tier=0),  # an official is noted, never counted
        it(8, "Fed cuts interest rates by 25 basis points as expected", "Reuters", 203)])
    got = {s["headline"]: s for s in stories}
    assert [s["headline"] for s in reference.covered(stories)] == [A]
    a = got[A]
    assert a["owners"] == ["reuters", "bloomberg"] and a["at"] == T0.isoformat() and a["key"] == "ref:1"  # the first outlet's own time
    assert got["Bitcoin falls under $57,000 for the first time in over 2 years"]["owners"] == ["News Corp"]
    assert got[C]["n_owners"] == 1
    fed = next(s for s in stories if s["headline"].startswith("Fed cuts"))
    assert fed["official"] and fed["n_owners"] == 1 and fed["at"] == (T0 + timedelta(minutes=203)).isoformat()


def test_missed_we_first_and_we_later_against_outlets(db: Session) -> None:
    seed_reference(db)
    out = reference.tick(db, NOW, force=True)
    db.commit()
    assert out["rows"] == 4 and reference.tick(db, NOW + timedelta(minutes=1))["skipped"]  # at most every 10 minutes
    rows = {r.headline: r for r in reference.rows(db, NOW - timedelta(days=1))}
    assert set(rows) == {A, B, C, E}  # the MarketWatch / WSJ pair is one owner: not a reference story
    assert rows[A].outcome == "we_later" and rows[A].match["delay_min"] == 30.0
    assert rows[B].outcome == "we_first" and rows[B].match["lead_min"] == 10.0
    assert rows[C].outcome == "seen_not_posted" and rows[E].outcome == "out_of_scope"


def test_benchmark_dashboard_shows_independent_outlets_while_paused(db: Session) -> None:
    seed_reference(db)
    reference.tick(db, NOW, force=True)
    db.commit()
    v = bench.dashboard(db, NOW, 7)
    assert v["primary"] == "outlets" and v["paused"] == bench.PAUSED and [d["name"] for d in v["desks"]] == ["Independent outlets"]
    assert "Watcher.Guru" in v["paused_desks"] and "2 different owners" in v["reference"]["rule"]
    s = v["desks"][0]["score"]
    assert s["in_scope"] == 3 and s["missed"] == 1 and s["first_pct"] == 50.0 and s["delay_median_min"] == 30.0 and s["out_of_scope"] == 1
    assert [m["headline"] for m in v["missed"]] == [C] and v["missed"][0]["url"].startswith("https://example.com/")
    assert v["later"][0]["outlets"] == ["Reuters", "Bloomberg"]
    dump = json.dumps(v, default=str).replace("https://t.me/Pricechatupdates/", "")  # links to our own channel posts are ours
    assert "t.me" not in dump  # nothing links to or comes from another desk's Telegram
    assert v["accuracy"]["outlet_corrections"] == 0 and v["accuracy"]["ours_total"] == 0


def test_benchmark_job_while_paused_reads_no_telegram_and_builds_the_reference(db: Session) -> None:
    seed_reference(db)
    transport = NoTelegram()

    async def run() -> dict:
        async with httpx.AsyncClient(transport=transport) as c:
            return await bench.tick(db, NOW, c)

    out = asyncio.run(run())
    assert set(out["read"]) == set(bench.COMPETITORS) and all(v == bench.PAUSED for v in out["read"].values())
    assert transport.urls == [] and out["reference"]["rows"] == 4


def test_editor_hits_prompt_and_labels_use_outlets_never_telegram(db: Session) -> None:
    from app.terminal import editor as ed

    seed_reference(db)
    db.add(TbPost(source="WatcherGuru", message_id=9, text="JUST IN: SEC sues Coinbase over staking program", headline="SEC sues Coinbase over staking program",
                  posted_at=T0 + timedelta(minutes=5), features={}, outcome="pending", match={}))  # stored before the pause: never used
    db.commit()
    reference.tick(db, NOW, force=True)
    db.commit()
    hits = ed.benchmark_hits(db, A, T0 + timedelta(minutes=12))
    assert [h["source"] for h in hits] == ["outlets"] and hits[0]["outlets"] == 2 and hits[0]["min"] == -12
    assert hits[0]["names"] == ["Reuters", "Bloomberg"]
    p = {"story": {"title": A, "summary": "", "lane": "news", "age_min": 3}, "sources": [], "confirmed": False, "confirmed_by": "",
         "benchmark": hits, "benchmark_on": False, "primary": "", "market": None, "related": [], "board": [], "today": {"would_publish": 0},
         "our_recent": [], "lessons_v2": [], "lessons": [], "examples": []}
    text = ed.prompt(p)
    assert "Independent outlets: carried by 2 independent outlets (Reuters, Bloomberg), first at 04:00 UTC, 12 min before we first saw it" in text
    assert "Benchmark desks" not in text and "Watcher" not in text
    assert "Independent outlets" not in ed.prompt({**p, "benchmark": []})  # nothing claimed when no outlet pair carried it
    d = EdDecision(key="story:1", lane="news", title=A, summary="", first_seen=T0, sources=[], status="decided", version=1, facts={}, outcome={},
                   decision="skip")
    db.add(d)
    db.commit()
    ed.label(db, NOW)
    db.refresh(d)
    assert d.label is True and d.correct is False and d.outcome["reference"] == "outlets" and d.outcome["outlets"] == 2
    assert "carried by 2 independent outlets" in d.outcome["summary"] and "Watcher" not in d.outcome["summary"]


def test_editor_coverage_and_daily_report_name_the_reference(db: Session) -> None:
    from app.terminal import edreport
    from app.terminal import editor as ed

    seed_reference(db)
    reference.tick(db, NOW, force=True)
    db.commit()
    cov = ed.coverage(db, NOW - timedelta(days=1), NOW)
    assert cov["reference"] == "Independent outlets" and cov["wg_in_scope"] == 3 and cov["rules"] == 2
    r = edreport.day_report(db, NOW.date(), NOW + timedelta(days=1))
    msg = edreport.message(r, edreport.trend([r]))
    assert "Coverage 0/3 Independent outlets stories" in msg and "Found before independent outlets" in msg and "Watcher.Guru" not in msg


def test_competitor_measures_say_paused_instead_of_nobody_posted_it(db: Session) -> None:
    from app.radar import briefing, compete

    db.add(TbPost(source="WatcherGuru", message_id=1, text="x", headline="Bitcoin falls under $57,000", posted_at=NOW - timedelta(days=3),
                  features={}, outcome="pending", match={}))
    db.commit()
    assert bench.desks_until(db) == NOW - timedelta(days=3)
    assert bench.desks_unknown(db, NOW) and not bench.desks_unknown(db, NOW - timedelta(days=4))
    assert briefing.desks_paused(db, NOW) and briefing.competitors_missing(db, NOW) == []
    assert "Competitor gaps: paused" in briefing.summary({"changed": [], "accelerating": [], "missing": [], "viral": [], "watch": [], "ready": [],
                                                         "desks_paused": briefing.desks_paused(db, NOW)})[0]
    h = compete.head_to_head(db, NOW, 7)
    assert h["desks"] == [] and h["paused"] == bench.PAUSED and "paused" in h["notes"][0]



import pytest as _pt


@_pt.fixture(autouse=True)
def _exchange_apis_on(request, monkeypatch):
    """These tests exercise the API readers; production keeps them off until the owner clears the licences (EXCHANGE_NOTICE_APIS)."""
    if "stays_off" not in request.node.name:
        from app.config.settings import get_settings

        monkeypatch.setattr(get_settings(), "exchange_notice_apis", "on")


def test_exchange_apis_stays_off_by_default_and_make_no_request() -> None:
    import asyncio

    import httpx

    from app.config.settings import get_settings
    from app.terminal import signals

    assert get_settings().exchange_notice_apis == "off"

    class Refuse(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            raise AssertionError(f"no request while off: {request.url}")

    state: dict = {"health": {}}

    async def go() -> None:
        async with httpx.AsyncClient(transport=Refuse()) as client:
            from datetime import datetime, timezone
            await signals.read_sources(None, client, datetime.now(timezone.utc), state)  # type: ignore[arg-type]

    try:
        asyncio.run(go())
    except AssertionError as e:
        assert "okx" not in str(e) and "bybit" not in str(e), e
    for src in ("okx", "bybit"):
        if src in state["health"]:
            assert "licence" in state["health"][src]["error"]
