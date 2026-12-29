"""The AI editor, second stage (owner, 2026-11-30): primary signals (SEC 8-Ks, exchange announcements and listings, market moves,
anomalies, records, cross-asset), availability while the PC sleeps (2026-11-29 19:06 -> 11-30 04:22 UTC every story went "no_ai"),
semantic memory and lessons with confidence and measured effect, original intelligence, factual accuracy, the publishing pipeline behind
its switch (7-day lock, never X), and the Terminal's live view. Feed formats are the real ones read on 2026-11-30; values are made up."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.intel import channel
from app.models.benchmark import EdDecision, EdLesson, EdSignal, TbPost
from app.models.intel import IntelJob
from app.models.newsdesk import NdStory
from app.newsdesk import marketlane as ml
from app.terminal import edmemory, edpublish
from app.terminal import editor as ed
from app.terminal import signals as sg

UTC = timezone.utc
NOW = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)  # a Monday, US stocks open

SEC_ATOM = """<?xml version="1.0" encoding="ISO-8859-1" ?><feed xmlns="http://www.w3.org/2005/Atom"><title>Latest Filings</title>
<entry>
<title>8-K - Coinbase Global, Inc. (0001679788) (Filer)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/1679788/000167978826000099/0001679788-26-000099-index.htm"/>
<summary type="html">
 &lt;b&gt;Filed:&lt;/b&gt; 2026-11-30 &lt;b&gt;AccNo:&lt;/b&gt; 0001679788-26-000099 &lt;b&gt;Size:&lt;/b&gt; 243 KB
&lt;br&gt;Item 1.01: Entry into a Material Definitive Agreement
&lt;br&gt;Item 9.01: Financial Statements and Exhibits
</summary>
<updated>2026-11-30T09:40:09-05:00</updated>
<category scheme="https://www.sec.gov/" label="form type" term="8-K"/>
<id>urn:tag:sec.gov,2008:accession-number=0001679788-26-000099</id>
</entry>
<entry>
<title>8-K - HeartSciences Inc. (0001468492) (Filer)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/1468492/x-index.htm"/>
<summary type="html">&lt;br&gt;Item 1.01: Entry into a Material Definitive Agreement</summary>
<updated>2026-11-30T09:41:09-05:00</updated>
<id>urn:tag:sec.gov,2008:accession-number=0001213900-26-124612</id>
</entry>
<entry>
<title>8-K - NVIDIA CORP (0001045810) (Filer)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/1045810/y-index.htm"/>
<summary type="html">&lt;br&gt;Item 9.01: Financial Statements and Exhibits</summary>
<updated>2026-11-30T09:42:09-05:00</updated>
<id>urn:tag:sec.gov,2008:accession-number=0001045810-26-000001</id>
</entry>
</feed>"""
UPBIT = {"success": True, "data": {"notices": [
    {"listed_at": "2026-11-30T23:30:00+09:00", "id": 6901, "title": "이니시아(INIT) 신규 거래지원 안내 (KRW, BTC, USDT 마켓)"},
    {"listed_at": "2026-11-30T23:10:00+09:00", "id": 6900, "title": "이니시아(INIT) 거래 유의 종목 지정 기간 연장 안내"},
    {"listed_at": "2026-11-30T22:10:00+09:00", "id": 6899, "title": "웨이브(WAVES) 거래지원 종료 안내"}]}}
def _ms(t: datetime) -> int:
    return int(t.timestamp() * 1000)


# the exchanges' own announcement APIs (2026-12-03: replace their Telegram channels), in the shapes read on 2026-12-03
BYBIT_API = {"retCode": 0, "retMsg": "OK", "result": {"total": 2, "list": [
    {"title": "Ready to climb the leaderboard and earn up to 350 USDT every week?", "description": "", "tags": ["Campaign"],
     "type": {"key": "latest_activities", "title": "Latest Campaigns"}, "url": "https://announcements.bybit.com/en-US/article/leaderboard--art10200/",
     "dateTimestamp": _ms(NOW - timedelta(hours=2)), "publishTime": _ms(NOW - timedelta(hours=2))},
    {"title": "New listing: Listing of NVDUSDT on Bybit TradFi Perpetual on Nov 30, 2026, 3:30PM UTC", "description": "", "tags": ["Derivatives"],
     "type": {"key": "new_crypto", "title": "New Listings"}, "url": "https://announcements.bybit.com/en-US/article/new-listing-nvdusdt--art10201/",
     "dateTimestamp": _ms(NOW - timedelta(minutes=10)), "publishTime": _ms(NOW - timedelta(minutes=10))}]}}
OKX_API = {"code": "0", "msg": "", "data": [{"totalPage": "1", "details": [
    {"annType": "announcements-others", "title": "Get a share of 50K USDG in rewards when you trade ANTx on our DEX.",
     "url": "https://www.okx.com/help/antx-rewards", "pTime": str(_ms(NOW - timedelta(hours=3)))},
    {"annType": "announcements-new-listings", "title": "OKX to list xANT/USDC for spot trading", "url": "https://www.okx.com/help/okx-to-list-xant",
     "pTime": str(_ms(NOW - timedelta(minutes=20)))}]}]}


def settings(**kw):
    return get_settings().model_copy(update={"intel_enabled": True, "terminal_editor": "shadow", **kw})


# ------------------------------------------------------------------ SEC and exchanges

def test_sec_8k_only_watched_companies_and_material_items() -> None:
    filings = sg.parse_sec(SEC_ATOM)
    assert [f["company"] for f in filings] == ["Coinbase Global, Inc.", "HeartSciences Inc.", "NVIDIA CORP"]
    got = [s for s in (sg.sec_signal(f) for f in filings) if s]
    assert len(got) == 1  # HeartSciences isn't followed; Nvidia's filing is only exhibits (9.01)
    s = got[0]
    assert s["title"] == "Coinbase files 8-K with the SEC: material agreement" and s["key"] == "sec:0001679788-26-000099"
    assert s["at"] == datetime(2026, 11, 30, 14, 40, 9, tzinfo=UTC) and s["url"].endswith("-index.htm")


def test_exchange_announcements_listings_only_no_campaigns_and_upbit_in_plain_english() -> None:
    by = sg.bybit_signals(BYBIT_API)
    assert [s["title"] for s in by] == ["Bybit: New listing: Listing of NVDUSDT on Bybit TradFi Perpetual on Nov 30, 2026, 3:30PM UTC"]  # the promo is noise
    assert by[0]["url"].startswith("https://announcements.bybit.com/") and by[0]["facts"]["type"] == "listing" and by[0]["facts"]["ticker"] == "NVD"
    okx = sg.okx_signals(OKX_API)
    assert [s["title"] for s in okx] == ["OKX: OKX to list xANT/USDC for spot trading"] and okx[0]["url"] == "https://www.okx.com/help/okx-to-list-xant"
    up = sg.upbit_signals(UPBIT)
    assert [s["title"] for s in up] == ["Upbit adds INIT trading (KRW,BTC,USDT markets)", "Upbit to end WAVES trading"]
    assert up[0]["at"] == datetime(2026, 11, 30, 14, 30, tzinfo=UTC)


def test_listing_detection_has_a_baseline() -> None:
    assert sg.new_listings(None, ["BTC", "ETH"]) == []  # first read: nothing is "new"
    assert sg.new_listings(["BTC", "ETH"], ["BTC", "ETH", "MEGA"]) == ["MEGA"]
    assert sg.coinbase_bases([{"base_currency": "mega", "status": "online"}, {"base_currency": "OLD", "status": "delisted"}]) == ["MEGA"]


# ------------------------------------------------------------------ market intelligence

def lane_state(moves: dict[str, float], now: datetime = NOW, hours: int = 25) -> dict:
    """Readings every 5 minutes, flat, then the given % move over the last hour (two readings past the line)."""
    hist = {}
    for key in ml.INSTRUMENTS:
        base = 100.0
        series = []
        t = now - timedelta(hours=hours)
        while t <= now:
            px = base
            if key in moves and t > now - timedelta(minutes=55):
                px = base * (1 + moves[key] / 100)
            series.append([int(t.timestamp()), px])
            t += timedelta(minutes=5)
        hist[key] = series
    return {"hist": hist, "cal": {}}


def test_board_moves_anomalies_and_cross_asset() -> None:
    st = lane_state({"BTC": -4.0, "ETH": -4.5, "SOL": -5.0, "SPX": -1.2, "GOLD": 1.0, "SILVER": 1.0,
                     **{k: -1.8 for k, i in ml.INSTRUMENTS.items() if i.cls == "stocks" and k != "SPX"}})
    rows = sg.board(st, NOW)
    btc = next(r for r in rows if r["asset"] == "BTC")
    assert btc["1h"]["pct"] == -4.0 and btc["1h"]["held"] and btc["1h"]["ratio"] == 1.6
    mstate: dict = {}
    out = sg.market_signals(rows, NOW, mstate)
    kinds = {(s["kind"], s["facts"].get("asset") or s["facts"].get("pattern")) for s in out}
    assert ("market", "BTC") in kinds and ("market", "SPX") in kinds
    cross = [s for s in out if s["kind"] == "cross"]
    assert cross and cross[0]["title"].startswith("Risk-off across markets in an hour") and "Gold +1.00%" in cross[0]["title"]
    assert sg.market_signals(rows, NOW + timedelta(minutes=5), mstate) == []  # cooldowns: nothing twice


def test_an_isolated_move_is_an_anomaly() -> None:
    rows = sg.board(lane_state({"NVDA": -3.0}), NOW)
    out = sg.market_signals(rows, NOW, {})
    nv = next(s for s in out if s["facts"]["asset"] == "NVDA")
    assert nv["kind"] == "anomaly" and nv["facts"]["isolated"] and "its class is flat" in nv["title"]


def test_record_names_its_window_exactly() -> None:
    closes = [[(NOW.date() - timedelta(days=200 - i)).isoformat(), 100.0 + (50 if i == 20 else 0) + i * 0.1] for i in range(200)]
    s = sg.record_signal("GOLD", "Gold", 125.0, closes, NOW)
    assert s and s["title"] == "Gold at its highest since " + f"{datetime.fromisoformat(closes[20][0]):%d %B %Y}".lstrip("0")
    assert s["facts"]["days_back"] == 180 and "above every daily close" in s["facts"]["statement"]
    assert sg.record_signal("GOLD", "Gold", 125.0, closes[-20:], NOW) is None  # under 30 days of data: no record claimed
    assert sg.record_signal("GOLD", "Gold", 119.9, closes, NOW) is None  # a recent close was higher


# ------------------------------------------------------------------ signals -> stories

def mock_transport() -> httpx.MockTransport:
    def handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if "sec.gov" in u:
            return httpx.Response(200, text=SEC_ATOM)
        if "t.me" in u:
            raise AssertionError(f"no Telegram read: {u}")
        if "api.bybit.com/v5/announcements" in u:
            return httpx.Response(200, json=BYBIT_API)
        if "okx.com/api/v5/support/announcements" in u:
            return httpx.Response(200, json=OKX_API)
        if "upbit" in u:
            return httpx.Response(200, json=UPBIT)
        if "binance" in u:
            return httpx.Response(451, text="unavailable")  # Railway's region
        if "coinbase" in u:
            return httpx.Response(200, json=[{"base_currency": "BTC", "status": "online"}])
        if "hyperliquid" in u:
            return httpx.Response(200, json={"universe": [{"name": "BTC"}]})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


class NoReader:
    def candles(self, *a, **k):
        return []


def test_signals_job_stores_once_and_the_editor_turns_them_into_confirmed_stories(db: Session) -> None:
    s = settings()
    row = ml.state_row(db)
    row.state = lane_state({"BTC": -4.0, "ETH": -4.5, "SOL": -5.0})
    db.add(NdStory(link="https://e/cb", title="Coinbase signs deal to buy derivatives exchange Deribit", source="The Block", tier=2,
                   created_at=NOW - timedelta(minutes=30)))
    db.commit()
    asyncio.run(ed.tick(db, NOW - timedelta(minutes=29), s))  # the news story exists first

    async def run() -> dict:
        async with httpx.AsyncClient(transport=mock_transport()) as c:
            return await sg.tick(db, NOW, c, NoReader())
    out = asyncio.run(run())
    assert out["new"].get("filing") == 1 and out["new"].get("exchange") == 4 and out["new"].get("market") == 3
    v = sg.view(db, NOW)
    health = {h["source"]: h for h in v["health"]}
    assert health["Binance"]["ok"] is False and "451" in health["Binance"]["error"] and health["SEC EDGAR"]["ok"]
    again = asyncio.run(run())
    assert again["new"] == {}  # stored once
    asyncio.run(ed.tick(db, NOW + timedelta(minutes=1), s))
    lanes = {d.lane for d in db.scalars(select(EdDecision))}
    assert {"exchange", "market"} <= lanes
    btc = db.scalar(select(EdDecision).where(EdDecision.lane == "market", EdDecision.title.like("Bitcoin%")))
    assert btc.confirmed_at is not None and "market data" in btc.facts["confirmed_by"]
    job = db.get(IntelJob, btc.job_id)
    assert "Primary source: Bitcoin -4.00% over 1h" in job.payload["user"] and "Market board now" in job.payload["user"]


def test_a_filing_that_matches_an_open_story_confirms_it(db: Session) -> None:
    s = settings()
    db.add(NdStory(link="https://e/1", title="Coinbase enters material definitive agreement", source="The Block", tier=2, created_at=NOW - timedelta(minutes=20)))
    db.commit()
    asyncio.run(ed.tick(db, NOW - timedelta(minutes=19), s))
    d = db.scalar(select(EdDecision))
    assert d.confirmed_at is None
    sg.add(db, "sec:x", "filing", "SEC EDGAR", "Coinbase files 8-K with the SEC: material agreement", NOW - timedelta(minutes=2), url="https://sec/x",
           facts={"company": "Coinbase Global, Inc.", "items": {"1.01": "Entry into a Material Definitive Agreement"}})
    db.commit()
    asyncio.run(ed.tick(db, NOW, s))
    db.refresh(d)
    assert d.confirmed_at is not None and d.facts["confirmed_by"].startswith("official: SEC EDGAR")
    assert db.scalar(select(EdSignal)).decision_id == d.id


# ------------------------------------------------------------------ availability

def test_with_no_model_stories_wait_for_the_pc_and_are_asked_again(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    s = settings(anthropic_api_key="")
    db.add(NdStory(link="https://e/2", title="SEC approves spot Solana ETFs", source="Reuters", tier=1, created_at=NOW - timedelta(minutes=5)))
    db.commit()
    asyncio.run(ed.tick(db, NOW - timedelta(minutes=4), s))
    d = db.scalar(select(EdDecision))
    job = db.get(IntelJob, d.job_id)
    assert job.priority == "bulk" and job.route == "pc"  # not sent to a cloud with no key: it waits for the PC
    assert d.facts["asked_with"] == "waiting for the PC"
    job.status, job.result_by, job.result = "done", "rules", None  # expired after 6 h with nobody answering
    db.commit()
    asyncio.run(ed.tick(db, NOW - timedelta(minutes=3), s))
    db.refresh(d)
    assert d.status == "no_ai"
    asyncio.run(ed.tick(db, NOW + timedelta(minutes=10), s))
    db.refresh(d)
    assert d.status == "no_ai"  # still no model: not churned
    monkeypatch.setattr(channel, "pc_online", lambda *a, **k: True)
    asyncio.run(ed.tick(db, NOW + timedelta(minutes=11), s))
    db.refresh(d)
    assert d.status == "asked" and d.facts["retries"] == 1 and db.get(IntelJob, d.job_id).priority == "bulk"  # no cloud: no deadline, the PC takes it ahead of background work
    v = ed.record(db, NOW + timedelta(minutes=12), 7, s)
    assert v["availability"]["no_model_pct"] is not None and v["availability"]["cloud_key"] is False


def test_the_editor_key_is_used_for_its_cloud_fallback_only(db: Session) -> None:
    from app.intel import anthropic_client

    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["key"] = req.headers["x-api-key"]
        return httpx.Response(200, json={"stop_reason": "end_turn", "content": [{"type": "text", "text": json.dumps({"decision": "skip"})}],
                                         "usage": {"input_tokens": 10, "output_tokens": 5}})
    from pydantic import SecretStr

    s = settings(anthropic_api_key=SecretStr("shared-key"), terminal_editor_api_key=SecretStr("editor-key"))
    asyncio.run(anthropic_client.write_json(db, "sys", "user", {"type": "object"}, purpose="editor.decide", settings=s,
                                            transport=httpx.MockTransport(handler), key_name="terminal_editor_api_key"))
    assert seen["key"] == "editor-key"
    asyncio.run(anthropic_client.write_json(db, "sys", "user", {"type": "object"}, purpose="growth.write", settings=s, transport=httpx.MockTransport(handler)))
    assert seen["key"] == "shared-key"
    assert ed.cloud_ok(settings(anthropic_api_key=SecretStr(""), terminal_editor_api_key=SecretStr("editor-key")))
    assert not ed.cloud_ok(settings(anthropic_api_key=SecretStr(""), terminal_editor_api_key=None))


# ------------------------------------------------------------------ memory

def test_lexical_and_semantic_similarity() -> None:
    a, b = "Fed holds rates steady at 4.25%", "FOMC leaves interest rates unchanged"
    lex, how = edmemory.similarity(a, None, b, None)
    assert how == "lexical"
    va = edmemory.encode([1.0, 0.2, 0.0, 0.1])
    vb = edmemory.encode([0.98, 0.25, 0.02, 0.1])
    vc = edmemory.encode([0.0, 0.1, 1.0, -0.5])
    near, how2 = edmemory.similarity(a, va, b, vb)
    far, _ = edmemory.similarity(a, va, "Tesla recalls 2 million cars", vc)
    assert how2 == "semantic" and near > 0.7 > far and near > lex
    assert edmemory.lexical("BTC tops $100,000", "Bitcoin tops $100,000") > 0.9  # tickers as names


def test_embeddings_are_requested_from_the_pc_and_stored(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    s = settings()
    monkeypatch.setattr(channel, "pc_online", lambda *a, **k: True)
    d = EdDecision(key="story:1", lane="news", title="Fed holds rates", first_seen=NOW, sources=[], status="decided", version=1, facts={}, outcome={})
    db.add(d)
    db.commit()
    assert edmemory.embed_queue(db, NOW, s)["asked"] == 1
    j = db.get(IntelJob, d.facts["vec_job"])
    assert j.kind == "intel.embed" and j.priority == "bulk"
    j.status, j.result_by, j.result = "done", "pc", {"output": [0.1] * 768}
    db.commit()
    assert edmemory.embed_queue(db, NOW, s)["embedded"] == 1
    assert d.vec and edmemory.decode(d.vec).shape == (768,) and "vec_job" not in d.facts


def judged(db: Session, i: int, beat: str, decision: str, label: bool, at: datetime, lessons: list[int] | None = None, original: str | None = None) -> EdDecision:
    d = EdDecision(key=f"story:{1000 + i}", lane="news", title=f"Story {i} about {beat}", first_seen=at, sources=[], status="decided", version=1,
                   decision=decision, beat=beat, facts={"lessons": lessons or []}, outcome={"summary": "x", **({"original": original} if original else {})},
                   label=label, correct=(decision == "publish") == label, label_final=True)
    db.add(d)
    return d


def test_lessons_have_confidence_and_a_measured_effect_and_retire_when_they_dont_help(db: Session) -> None:
    for i in range(10):  # 8 of 10 regulation stories that mattered were held back
        judged(db, i, "regulation", "skip" if i < 8 else "publish", True, NOW - timedelta(days=3, minutes=i))
    db.commit()
    edmemory.refresh_lessons(db, NOW)
    lz = db.scalar(select(EdLesson).where(EdLesson.key == "missed:beat:regulation"))
    assert lz.status == "active" and lz.evidence_n == 10 and lz.errors_n == 8 and 0.5 < lz.confidence < 0.8
    assert lz.stats["before"] == {"n": 10, "k": 8, "rate": 0.8} and "8 of 10 regulation stories" in lz.text
    assert lz in edmemory.for_prompt(db, EdDecision(beat="regulation", lane="news"))
    for i in range(12):  # after: the lesson was in the prompt, and it still held back 10 of 12
        judged(db, 100 + i, "regulation", "skip" if i < 10 else "publish", True, NOW + timedelta(hours=1, minutes=i), lessons=[lz.id])
    db.commit()
    edmemory.refresh_lessons(db, NOW + timedelta(hours=3))
    db.refresh(lz)
    assert lz.stats["after"]["n"] == 12 and lz.status == "retired" and "no improvement after 12 decisions" in lz.retire_reason


def test_a_lesson_that_helps_stays_and_shows_its_effect(db: Session) -> None:
    for i in range(10):
        judged(db, i, "macro", "publish", i < 3, NOW - timedelta(days=2, minutes=i))  # 7 of 10 publish calls were noise
    db.commit()
    edmemory.refresh_lessons(db, NOW)
    lz = db.scalar(select(EdLesson).where(EdLesson.key == "noise:beat:macro"))
    assert lz.status == "active"
    for i in range(12):
        judged(db, 200 + i, "macro", "publish", i < 10, NOW + timedelta(hours=1, minutes=i), lessons=[lz.id])  # 2 of 12 after
    db.commit()
    edmemory.refresh_lessons(db, NOW + timedelta(hours=3))
    db.refresh(lz)
    assert lz.status == "active" and lz.stats["verdict"] == "helping" and lz.stats["effect"] == pytest.approx(0.7 - 0.167, abs=0.01)


# ------------------------------------------------------------------ labels: originals and accuracy

def test_original_first_exclusive_and_contradiction(db: Session) -> None:
    t = NOW - timedelta(hours=8)
    first = EdDecision(key="story:300", lane="news", title="Hyperliquid halts withdrawals after exploit", first_seen=t, status="decided", version=1,
                       decision="publish", beat="crypto", sources=[{"name": "The Block", "title": "Hyperliquid halts withdrawals after exploit", "tier": 2}],
                       facts={}, outcome={}, confirmed_at=t + timedelta(minutes=2), would_publish_at=t + timedelta(minutes=3))
    db.add(first)
    db.add(TbPost(source="WatcherGuru", message_id=900, text="JUST IN: Hyperliquid halts withdrawals after exploit",
                  headline="Hyperliquid halts withdrawals after exploit", posted_at=t + timedelta(minutes=25), features={}, outcome="we_first", match={}))
    excl = EdDecision(key="signal:1", lane="anomaly", title="Copper -6.00% in 24 hours (3.0x its usual 24h line)", first_seen=t, status="decided", version=1,
                      decision="publish", beat="commodities", sources=[], facts={"signal_facts": {"ratio": 3.0}}, outcome={}, confirmed_at=t,
                      would_publish_at=t + timedelta(minutes=1))
    wrong = EdDecision(key="story:301", lane="news", title="Binance to list Pi Network", first_seen=t, status="decided", version=1, decision="publish",
                       beat="crypto", sources=[{"name": "CoinDesk", "title": "Binance to list Pi Network", "tier": 1},
                                               {"name": "The Block", "title": "Binance denies plans to list Pi Network", "tier": 2}],
                       facts={}, outcome={}, confirmed_at=t, would_publish_at=t + timedelta(minutes=1))
    db.add_all([excl, wrong])
    db.commit()
    ed.label(db, NOW)
    assert first.outcome["original"] == "first" and first.outcome["lead_min"] == 22 and "22 min before any desk" in first.outcome["summary"]
    assert excl.label is True and excl.outcome["original"] == "exclusive"
    assert wrong.outcome["accuracy"].startswith("contradicted: later source: The Block")
    out = ed.owner_label(db, first.id, "inaccurate", "it was a rumour", NOW)
    assert out["correct"] is False and first.outcome["accuracy"] == "inaccurate (owner)"
    v = ed.record(db, NOW, 7, settings())
    assert v["originals"]["exclusive"] == 1 and v["factual"]["contradicted"] == 2 and v["factual"]["released"] == 3


# ------------------------------------------------------------------ the publishing pipeline

def test_pipeline_drafts_and_checks_in_shadow_and_never_sends_in_the_first_week(db: Session) -> None:
    s = settings(terminal_editor_publish="telegram")
    st, state = ed._state(db, NOW)
    state["started_at"] = (NOW - timedelta(days=9)).isoformat()  # deployed long ago: doesn't count
    state["reliability"] = {"eval_started_at": (NOW - timedelta(days=2)).isoformat()}
    d = EdDecision(key="story:400", lane="news", title="SEC approves spot Solana ETFs", first_seen=NOW, status="decided", version=1, decision="publish",
                   urgency="breaking", beat="regulation", sources=[{"name": "SEC", "tier": 0, "title": "SEC approves spot Solana ETFs", "link": "https://sec.gov/x"}],
                   facts={}, outcome={})
    p = edpublish.prepare(db, d, NOW, s, state)
    assert p["status"] == "dry_run" and p["text"] == "🚨 BREAKING: SEC approves spot Solana ETFs\n\nvia SEC" and p["link"] == "https://sec.gov/x"
    assert "shadow week not over (2.0 of 7 days of reliable operation)" in p["why_not_sent"]
    assert edpublish.armed(s, state, NOW)[0] is False
    state["reliability"] = {"eval_started_at": (NOW - timedelta(days=8)).isoformat()}
    assert edpublish.armed(s, state, NOW) == (True, "")
    assert edpublish.armed(settings(), state, NOW)[0] is False  # the switch defaults to off
    bad = EdDecision(key="story:401", lane="news", title="Fed cuts rates by 50 bps", first_seen=NOW, status="decided", version=1, decision="publish",
                     beat="macro", sources=[{"name": "Bloomberg", "tier": 1, "title": "Fed cuts rates by 75 bps", "link": "https://b/x"}], facts={}, outcome={})
    p2 = edpublish.prepare(db, bad, NOW, s, state)
    assert p2["status"] == "held" and any("licence" in h for h in p2["holds"])  # Bloomberg's terms: non-commercial
    import app.terminal.edpublish as mod
    assert "x_post" not in mod.__dict__ and "xintel" not in open(mod.__file__, encoding="utf-8").read()


def test_release_stores_the_draft(db: Session) -> None:
    s = settings()
    db.add(NdStory(link="https://e/9", title="Bitcoin falls under $57,000", source="SEC", tier=0, created_at=NOW - timedelta(minutes=3)))
    db.commit()
    asyncio.run(ed.tick(db, NOW - timedelta(minutes=2), s))
    d = db.scalar(select(EdDecision))
    j = db.get(IntelJob, d.job_id)
    j.status, j.result_by, j.result = "done", "pc", {"output": {"decision": "publish", "urgency": "breaking", "priority": 90, "beat": "crypto", "why": "big level",
                                                                "angle": "", "confidence": 0.9}, "model": "qwen"}
    db.commit()
    asyncio.run(ed.tick(db, NOW, s))
    db.refresh(d)
    assert d.would_publish_at is not None and d.facts["pipeline"]["status"] == "dry_run" and d.facts["pipeline"]["text"].startswith("🚨 BREAKING:")


# ------------------------------------------------------------------ routes and jobs

def test_routes_live_view_and_inaccurate_verdict(db: Session, client: TestClient) -> None:
    d = EdDecision(key="story:500", lane="news", title="Gold hits record", first_seen=NOW - timedelta(hours=1), status="decided", version=1, decision="publish",
                   beat="commodities", sources=[], facts={}, outcome={}, decided_at=NOW - timedelta(minutes=50))
    db.add(d)
    db.commit()
    r = client.get("/api/terminal/editor/live")
    assert r.status_code == 200
    v = r.json()
    assert v["shadow_needed"] == 7 and v["publish_switch"] == "off" and "progress" in v and v["progress"]["judged_target"] == 200
    full = client.get("/api/terminal/editor").json()
    for k in ("false_positives", "missed", "factual", "originals", "availability", "lessons_v2", "pipeline", "signals", "lanes"):
        assert k in full
    assert full["pipeline"]["x"].startswith("never")
    assert client.post(f"/api/terminal/editor/decisions/{d.id}/label", json={"verdict": "inaccurate"}).status_code == 200


def test_signals_job_registered_and_skipped_while_off(client: TestClient) -> None:
    from app.jobs import build_jobs

    assert "newsdesk.editor_signals" in {j.name for j in build_jobs(client.app.state.runtime)}
    assert client.post("/api/jobs/newsdesk.editor_signals/run").json()["status"] == "skipped"



# ------------------------------------------------------------------ stale stories (2026-11-30: never breaking after an outage)

def test_a_story_recovered_after_an_outage_is_never_breaking_and_a_stale_one_is_held(db: Session) -> None:
    s = settings()
    st, state = ed._state(db, NOW)
    old = EdDecision(key="story:600", lane="news", title="SEC approves spot Solana ETFs", first_seen=NOW - timedelta(hours=2), status="asked", version=1,
                     sources=[{"name": "SEC", "tier": 0, "at": (NOW - timedelta(hours=2)).isoformat(), "title": "SEC approves spot Solana ETFs"}],
                     facts={}, outcome={}, confirmed_at=NOW - timedelta(hours=2))
    db.add(old)
    db.flush()
    ed.apply(db, old, {"decision": "publish", "urgency": "breaking", "priority": 95, "beat": "regulation", "why": "x", "angle": "", "confidence": 0.9}, NOW, s, state)
    assert old.urgency == "normal" and old.facts["breaking_refused"] == "first seen 120 min before"
    assert old.would_publish_at == NOW, old.floor_reason
    assert not old.facts["pipeline"]["text"].startswith("🚨")  # released as normal news, never BREAKING
    stale = EdDecision(key="story:601", lane="news", title="Fed's Waller backs a December cut", first_seen=NOW - timedelta(hours=5), status="asked", version=1,
                       sources=[{"name": "Fed Speeches", "tier": 0, "at": (NOW - timedelta(hours=5)).isoformat(), "title": "Fed's Waller backs a December cut"}],
                       facts={}, outcome={}, confirmed_at=NOW - timedelta(hours=5))
    db.add(stale)
    db.flush()
    ed.apply(db, stale, {"decision": "publish", "urgency": "breaking", "priority": 90, "beat": "macro", "why": "x", "angle": "", "confidence": 0.9}, NOW, s, state)
    assert stale.would_publish_at is None and stale.floor == "block" and stale.floor_reason.startswith("stale: first seen 5 h ago")
    developing = EdDecision(key="story:602", lane="news", title="Bybit hack losses rise to $1.4 billion", first_seen=NOW - timedelta(hours=5), status="asked", version=1,
                            sources=[{"name": "CFTC", "tier": 0, "at": (NOW - timedelta(minutes=20)).isoformat(), "title": "Bybit hack losses rise to $1.4 billion"}],
                            facts={}, outcome={}, confirmed_at=NOW - timedelta(minutes=20))
    db.add(developing)
    db.flush()
    later = NOW + timedelta(minutes=4)  # past the 3-minute gap after the first release
    ed.apply(db, developing, {"decision": "publish", "urgency": "normal", "priority": 80, "beat": "crypto", "why": "x", "angle": "", "confidence": 0.8}, later, s, state)
    assert developing.would_publish_at == later, developing.floor_reason  # still developing (a new source 24 min ago): not stale


def test_the_prompt_tells_the_model_an_old_story_cannot_be_breaking(db: Session) -> None:
    _, state = ed._state(db, NOW)
    d = EdDecision(key="story:603", lane="news", title="Gold tops $4,000", first_seen=NOW - timedelta(minutes=95), sources=[], status="no_ai", version=1, facts={}, outcome={})
    db.add(d)
    db.flush()
    assert "This story is 95 min old: it can't be breaking now" in ed.prompt(ed.pack(db, d, NOW, state))


# ------------------------------------------------------------------ daily report and improvement

def test_daily_report_and_trend(db: Session) -> None:
    from app.terminal import edreport

    day = (NOW - timedelta(days=1)).date()
    t = datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=10)
    rows = [("publish", True, "first"), ("publish", False, None), ("skip", True, None), ("skip", False, None), ("publish", True, "exclusive")]
    for i, (dec, lab, orig) in enumerate(rows):
        db.add(EdDecision(key=f"story:{700 + i}", lane="news", title=f"Report story {i}", first_seen=t + timedelta(minutes=i), status="decided", version=1, decision=dec,
                          beat="crypto", sources=[], facts={}, label=lab, correct=(dec == "publish") == lab, label_final=True,
                          would_publish_at=t + timedelta(minutes=i + 2) if dec == "publish" else None,
                          outcome={"summary": "x", **({"original": orig, "lead_min": 12} if orig else {}),
                                   **({"desk_at": (t + timedelta(minutes=i + 14)).isoformat()} if orig == "first" else {})}))
    db.commit()
    r = edreport.day_report(db, day, NOW)
    assert r["judged"] == 5 and r["quality"]["agreement_pct"] == 60.0 and r["quality"]["precision_pct"] == 66.7 and r["quality"]["recall_pct"] == 66.7
    assert r["false_positives"]["n"] == 1 and r["missed"]["held_back"] == 1 and r["originals"] == {**r["originals"], "first": 1, "exclusive": 1}
    assert r["competitors"]["we_first"] == 1 and r["competitors"]["median_min"] == -12.0
    prev = {**r, "quality": {**r["quality"], "agreement_pct": 50.0}, "coverage": {**r["coverage"], "editor_pct": None}}
    msg = edreport.message(r, edreport.trend([r]), prev)
    print(msg)
    assert "Right calls 60.0% of 5 (▲10.0 pts better)" in msg and "Found before competitors (1 first, 1 no desk had)" in msg
    assert "• Report story 0 — 12 min ahead" in msg and "Trend: not enough data yet" in msg and "cost $0.00 (cap $1/day)" in msg
    assert "🔍 3 decisions to judge" in msg and msg.count("   Outcome:") == 3 and len(msg) < 4000
    assert [e["decision"] for e in r["examples"]][:2] == ["publish", "skip"] and r["examples"][2]["right"] is False

    def rep_(d: int, right: int, n: int = 40, f1: float = 50.0) -> dict:
        return {"day": f"2026-11-{d:02d}", "judged": n, "quality": {"f1": f1, "right": right, "agreement_pct": 100 * right / n}}
    up = edreport.trend([rep_(20, 20, f1=40), rep_(21, 22, f1=44), rep_(22, 25, f1=48), rep_(23, 34, f1=60)])
    assert up["verdict"] == "improving" and up["slope_per_day"] > 1
    flat = edreport.trend([rep_(20, 24), rep_(21, 25), rep_(22, 24), rep_(23, 25)])
    assert flat["verdict"] == "no clear change"
    few = edreport.trend([rep_(20, 24), rep_(21, 25, n=10)])
    assert few["verdict"] == "not enough data yet"


def test_the_report_goes_to_the_owner_once_a_day(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app import alerts
    from app.terminal import edreport

    sent = []

    async def fake(db_, key, text, **kw):
        sent.append((key, text))
        return True
    monkeypatch.setattr(alerts, "notify_owner", fake)
    db.add(EdDecision(key="story:800", lane="news", title="x", first_seen=NOW - timedelta(days=1), status="decided", version=1, decision="skip",
                      sources=[], facts={}, outcome={}, label=False, correct=True))
    db.commit()
    state: dict = {}
    at = NOW.replace(hour=8, minute=5)
    assert asyncio.run(edreport.tick(db, at, settings(), state)) == "sent"
    assert asyncio.run(edreport.tick(db, at + timedelta(hours=2), settings(), state)) == "refreshed"
    assert len(sent) == 1 and sent[0][0] == f"editor:report:{(NOW - timedelta(days=1)).date()}" and "shadow (nothing posted)" in sent[0][1] and "3 decisions to judge" in sent[0][1]


import pytest as _pytest_reads


@_pytest_reads.fixture(autouse=True)
def _preview_reads_on(monkeypatch):
    """These tests exercise t.me/s reading (faked transport); production keeps it paused (TELEGRAM_PREVIEW_READS=off, owner 2026-12-03)."""
    from app.terminal import benchmark as _bench

    monkeypatch.setattr(_bench, "reads_on", lambda settings=None: True)
    from app.config.settings import get_settings as _gs

    monkeypatch.setattr(_gs(), "exchange_notice_apis", "on")  # the API readers are tested; production keeps them off (licences)
