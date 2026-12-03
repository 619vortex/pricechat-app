"""Terminal Intelligence Radar R1-R3 (owner, 2026-12-01: all four approved; build R1, R2, R3; 180 days of compact metadata, no full articles;
the PC for AI, always after the AI editor; clickable contacts; narratives with confidence, first discovery, latest development and evidence;
confirmed contradictions apart from speculation; narratives Terminal identified before competitors)."""

from __future__ import annotations

import asyncio
import hashlib
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.db.base import utcnow
from app.intel import channel, router
from app.models.benchmark import EdDecision, EdSignal, TbPost
from app.models.findings import TmFinding
from app.models.intel import IntelJob
from app.models.newsdesk import NdEvent, NdStory
from app.models.radar import RdContradiction, RdEntity, RdItem, RdMention, RdNarrative, RdThread
from app.radar import contradictions, engine, entities, memory, narratives, pc, view

TOKEN = "pci_" + "d" * 43
NOW = utcnow().replace(microsecond=0)


@pytest.fixture
def s() -> Any:
    return get_settings()


@pytest.fixture
def on(monkeypatch: pytest.MonkeyPatch, s: Any) -> Any:
    monkeypatch.setattr(s, "intel_enabled", True)
    monkeypatch.setattr(s, "intel_worker_token_sha256", hashlib.sha256(TOKEN.encode()).hexdigest())
    monkeypatch.setattr(s, "radar_mode", "shadow")
    return s


def pc_up(db: Session) -> Any:
    w = channel.worker_for(db, TOKEN)
    assert w is not None
    w.last_seen_at = utcnow()
    w.info = {"models": ["qwen3.8:27b", "nomic-embed-text"], "busy": False}
    db.commit()
    return w


n_ = [0]


def story(db: Session, title: str, hours_ago: float, source: str = "Reuters", tier: int = 1, category: str = "crypto") -> NdStory:
    n_[0] += 1
    st = NdStory(link=f"https://news.test/{n_[0]}", title=title, summary="FULL ARTICLE TEXT that must never be stored", source=source, tier=tier,
                 category=category, published_at=NOW - timedelta(hours=hours_ago))
    db.add(st)
    db.commit()
    return st


def signal(db: Session, title: str, hours_ago: float, kind: str = "market", **facts: Any) -> EdSignal:
    n_[0] += 1
    sg = EdSignal(key=f"sig{n_[0]}", kind=kind, source="hyperliquid" if kind == "market" else "sec", title=title, at=NOW - timedelta(hours=hours_ago),
                  tier=0, facts=facts)
    db.add(sg)
    db.commit()
    return sg


def run(db: Session, s: Any, now: Any = None) -> dict[str, Any]:
    return engine.tick(db, now or NOW, s)


# ------------------------------------------------------------------ entities and the archive

def test_entities_are_normalised_strong_first() -> None:
    assert entities.entities_of("Bitcoin ETF outflows hit $1bn as Fed holds") == ["asset:BTC", "inst:Fed", "theme:ETF"]
    assert entities.entities_of("Gold record", {"asset": "xyz:GOLD"}) == ["asset:GOLD"]
    assert entities.entities_of("Brent jumps as Iran threatens Hormuz") == ["asset:OIL", "country:Iran", "theme:Hormuz"]
    assert entities.entities_of("$PEPE jumps") == ["asset:PEPE"]
    assert entities.entities_of("SEC sues exchange") == ["inst:SEC"]
    assert entities.entities_of("second-hand sector") == []  # "sec" never matches inside a word


def test_ingest_keeps_compact_market_metadata_only(db: Session, s: Any) -> None:
    story(db, "Bitcoin slides below $60,000", 2)
    story(db, "Celebrity wedding photos go viral", 1, source="Daily Gossip", tier=2, category="viral")
    signal(db, "BTC down 3.1% in 1h", 1, asset="BTC", cls="crypto", pct=-3.1, ratio=2.2)
    db.add(TmFinding(key="f1", kind="record", subject="GOLD", headline="Gold at a record", found_at=NOW - timedelta(hours=1), score=70, status="pending"))
    db.commit()
    got = memory.ingest(db, NOW)
    assert got == {"news": 1, "signal": 1, "finding": 1}
    items = {i.key.split(":")[0]: i for i in db.scalars(select(RdItem))}
    news = items["story"]
    assert news.title == "Bitcoin slides below $60,000" and news.url and news.source == "Reuters" and news.entities == ["asset:BTC"]
    assert "FULL ARTICLE" not in str(news.facts) and not hasattr(RdItem, "summary")  # never the article's text
    assert news.facts["dir"] == "down"
    sig = items["signal"]
    assert sig.facts["measured"] and sig.facts["pct"] == -3.1 and sig.tier == 1 and sig.sector == "crypto"
    assert db.scalar(select(RdEntity).where(RdEntity.key == "asset:BTC")).mentions == 2
    assert len(list(db.scalars(select(RdMention)))) == 3
    assert memory.ingest(db, NOW) == {}  # idempotent: watermarks and keys


def test_a_follow_up_event_marks_its_story(db: Session) -> None:
    st = story(db, "Exchange halts withdrawals after hack", 5)
    memory.ingest(db, NOW)
    db.add(NdEvent(key=f"update:{st.link}", kind="update", parent_id=7, title=st.title, headline=st.title, first_seen=NOW - timedelta(hours=1),
                   status="released"))
    db.commit()
    memory.ingest(db, NOW)
    it = db.scalar(select(RdItem))
    assert it.kind == "update" and it.facts["parent_event"] == 7 and it.facts["released"]


# ------------------------------------------------------------------ threads

def test_one_story_across_days_becomes_one_thread_and_two_nvidia_stories_stay_two(db: Session, s: Any) -> None:
    story(db, "Bitcoin ETF outflows hit $1bn as funds pull back", 50, source="Reuters")
    story(db, "Bitcoin ETF outflows extend to a fifth day", 26, source="Bloomberg")
    story(db, "Bitcoin ETF outflows deepen, BlackRock fund bleeds", 3, source="CoinDesk", tier=2)
    story(db, "Nvidia beats earnings estimates on data center demand", 10, source="CNBC", category="stocks")
    story(db, "Nvidia CEO faces lawsuit over remarks", 4, source="WSJ", category="stocks")
    run(db, s)
    threads = list(db.scalars(select(RdThread)))
    etf = next(t for t in threads if "ETF" in t.title)
    assert etf.items_n == 3 and etf.sources_n == 3 and etf.state == "developing" and "asset:BTC" in etf.entities
    assert etf.title.startswith("Bitcoin ETF outflows hit")  # the strongest source's headline
    nvda = [t for t in threads if "Nvidia" in t.title]
    assert len(nvda) == 2


def test_unrelated_headlines_about_one_asset_stay_separate_stories(db: Session, s: Any) -> None:
    """The 2026-12-01 load test: before names were taken out of the word match, a day of unrelated Bitcoin headlines became one thread."""
    story(db, "Bitcoin jumps on record ETF inflows", 9, source="Reuters")
    story(db, "Bitcoin falls after exchange hack drains wallets", 6, source="Bloomberg")
    story(db, "Bitcoin miners sell reserves as hashprice slumps", 3, source="CoinDesk", tier=2)
    story(db, "Bitcoin ETF inflows extend record run", 1, source="FT")
    run(db, s)
    sizes = sorted(t.items_n for t in db.scalars(select(RdThread)))
    assert sizes == [1, 1, 2]


def test_a_thread_logs_what_really_changed_and_which_lane_led(db: Session, s: Any) -> None:
    story(db, "Coinbase faces SEC probe over listings, sources say", 30, source="Reuters")
    story(db, "Coinbase SEC probe widens to staking", 20, source="Bloomberg")
    signal(db, "Coinbase files 8-K with the SEC: material event", 2, kind="filing", ticker="COIN")
    run(db, s)
    th = db.scalar(select(RdThread).where(RdThread.items_n == 3))
    assert th is not None
    assert list(th.lead) == ["news", "signal"]
    assert any("first primary signal" in c["what"] for c in th.changes)


def test_states_age_into_dormant(db: Session, s: Any) -> None:
    story(db, "Gold hits record as dollar slides", 5)
    run(db, s)
    run(db, s, NOW + timedelta(days=4))
    assert db.scalar(select(RdThread)).state == "dormant"


# ------------------------------------------------------------------ the PC, after the AI editor

def test_vectors_come_from_the_pc_only_when_no_editor_job_waits(db: Session, on: Any) -> None:
    w = pc_up(db)
    story(db, "Bitcoin slides below $60,000", 1)
    memory.ingest(db, NOW)
    editor = router.enqueue(db, "editor.decide", {"text": "x", "system": "s", "user": "u", "schema": {}}, "bulk", key="editor:1:ed2", now=utcnow(), settings=on)
    assert memory.embed(db, utcnow(), on) == {"embedded": 0, "asked": 0}  # the editor first
    editor.status = "done"
    db.commit()
    assert memory.embed(db, utcnow(), on)["asked"] == 1
    job = db.scalar(select(IntelJob).where(IntelJob.key.like("rd:v:%")))
    assert job.kind == "intel.embed" and job.priority == "bulk" and job.route == "pc"
    assert channel.aware(job.expires_at) - utcnow() > timedelta(hours=47)
    offered = channel.claim(db, w, 4, utcnow(), on)
    assert [o["id"] for o in offered] == [job.id]
    job.status, job.result_by, job.result = "done", "pc", {"output": [0.5] * 768}
    db.commit()
    assert memory.embed(db, utcnow(), on)["embedded"] == 1
    from app.terminal.edmemory import decode

    assert decode(db.scalar(select(RdItem)).vec).shape == (256,)


def test_the_channel_hands_out_no_radar_job_while_an_editor_decision_waits(db: Session, on: Any) -> None:
    w = pc_up(db)
    rd = pc.embed(db, 1, "Bitcoin", utcnow(), on)
    cm = router.enqueue(db, "intel.embed", {"text": "community", "purpose": "document"}, "bulk", key="cm:abc", now=utcnow(), settings=on)
    ed = router.enqueue(db, "editor.decide", {"text": "x", "system": "s", "user": "u", "schema": {}}, "bulk", key="editor:2:ed2", now=utcnow(), settings=on)
    assert [o["id"] for o in channel.claim(db, w, 4, utcnow(), on)] == [ed.id, cm.id]
    assert db.get(IntelJob, rd.id).status == "queued"
    assert [o["id"] for o in channel.claim(db, w, 4, utcnow(), on)] == [rd.id]  # once the editor's job is out, the radar's turn (last)


def test_radar_thinking_never_goes_to_the_cloud(db: Session, on: Any) -> None:
    pc_up(db)
    job = pc.think(db, "rd:n:1", "sys", "user words", pc.NAME_SCHEMA, "name", utcnow(), on)
    assert job.kind == "radar.think" and job.route == "pc"
    out = asyncio.run(router.fallback(db, job, utcnow(), settings=on))
    assert out.result_by == "rules" and "PC only" in (job.error or "")
    offered = channel.offer(job, "n" * 32, on)
    assert offered["schema"] == pc.NAME_SCHEMA and offered["user"] == "user words"


def test_radar_answers_are_validated() -> None:
    assert channel.validate_output("radar.think", {"verdict": "contradiction", "both_on_record": True, "why": "see https://x.test"})["why"] == "see "
    with pytest.raises(channel.ChannelError):
        channel.validate_output("radar.think", {"title": "Read more at https://spam.test", "thesis": ""})
    with pytest.raises(channel.ChannelError):
        channel.validate_output("radar.think", {"verdict": "maybe"})


def test_the_radar_never_writes_the_editors_tables(db: Session, s: Any) -> None:
    db.add(EdDecision(key="story:1", lane="news", title="Bitcoin slides", sources=[], first_seen=NOW - timedelta(hours=1), facts={}))
    db.commit()
    signal(db, "BTC down 3.1% in 1h", 1, asset="BTC", pct=-3.1)
    before = [(d.id, d.facts, d.vec) for d in db.scalars(select(EdDecision))], [(x.id, x.facts, x.decision_id) for x in db.scalars(select(EdSignal))]
    run(db, s)
    after = [(d.id, d.facts, d.vec) for d in db.scalars(select(EdDecision))], [(x.id, x.facts, x.decision_id) for x in db.scalars(select(EdSignal))]
    assert before == after


# ------------------------------------------------------------------ contradictions

def test_a_measured_move_contradicting_a_headline_is_confirmed(db: Session, s: Any) -> None:
    story(db, "Bitcoin surges past $70,000", 1.0, source="Reuters")
    signal(db, "BTC down 2.4% in 1h", 0.5, asset="BTC", cls="crypto", pct=-2.4, ratio=2.0)
    run(db, s)
    c = db.scalar(select(RdContradiction))
    assert c.kind == "price" and c.status == "confirmed" and c.decided_by == "rules"


def test_a_hedged_claim_is_speculation_not_a_confirmed_contradiction(db: Session, s: Any) -> None:
    story(db, "Bitcoin reportedly surges as ETF approval may come", 1.0, source="Reuters")
    signal(db, "BTC down 2.4% in 1h", 0.5, asset="BTC", cls="crypto", pct=-2.4)
    run(db, s)
    c = db.scalar(select(RdContradiction))
    assert c.status == "speculative" and "hedged" in c.detail["why"]


def test_a_denial_on_the_record_waits_for_the_pc_then_is_confirmed_or_dismissed(db: Session, on: Any) -> None:
    story(db, "Binance to delist Monero in Europe", 6, source="Bloomberg")
    story(db, "Binance denies report it will delist Monero", 2, source="Reuters")
    run(db, on, utcnow())  # the PC is off: threaded on words, the pair waits
    c = db.scalar(select(RdContradiction))
    assert c.kind == "denial" and c.status == "pending" and c.judge_job is None
    pc_up(db)
    contradictions.judge(db, utcnow(), on)
    db.refresh(c)
    assert c.judge_job
    job = db.get(IntelJob, c.judge_job)
    assert job.kind == "radar.think" and job.key == f"rd:c:{c.id}" and "Binance denies" in job.payload["user"]
    job.status, job.result_by, job.result = "done", "pc", {"output": {"verdict": "contradiction", "both_on_record": True, "why": "one denies the other"}}
    db.commit()
    contradictions.judge(db, utcnow(), on)
    db.refresh(c)
    assert c.status == "confirmed" and c.decided_by == "pc"
    contradictions.decide(db, c.id, "dismissed", "same plan, different region", utcnow())
    db.refresh(c)
    assert c.status == "dismissed" and c.decided_by == "owner" and c.detail["owner_note"].startswith("same plan")


# ------------------------------------------------------------------ narratives

def _etf_week(db: Session) -> None:
    story(db, "Bitcoin ETF outflows hit $1bn as funds pull back", 70, source="Reuters")
    story(db, "Bitcoin ETF outflows extend to a fifth day", 46, source="Bloomberg")
    story(db, "BlackRock Bitcoin ETF sees record outflow", 20, source="CoinDesk", tier=2)
    story(db, "Bitcoin ETF redemptions weigh on price as outflows mount", 4, source="FT")
    signal(db, "BTC down 3.1% in 1h", 3.5, asset="BTC", cls="crypto", pct=-3.1, ratio=2.2)


def test_a_narrative_has_confidence_first_discovery_latest_development_and_evidence(db: Session, s: Any) -> None:
    _etf_week(db)
    story(db, "Bitcoin miners sell reserves as hashprice slumps", 30, source="Reuters")
    story(db, "Bitcoin miners keep selling into weakness", 8, source="Bloomberg")
    run(db, s)
    ns = list(db.scalars(select(RdNarrative)))
    n = next(n for n in ns if "theme:ETF" in n.entities)
    assert n.entities[0] == "asset:BTC" and n.level in ("medium", "high") and 0 < n.confidence <= 1
    assert channel.aware(n.first_at) == NOW - timedelta(hours=70) and channel.aware(n.discovered_at) == NOW
    assert n.latest["title"] and n.latest["at"] >= (NOW - timedelta(hours=4)).isoformat()[:19]
    assert [e["tier"] for e in n.evidence] == sorted(e["tier"] for e in n.evidence) and len({e["source"] for e in n.evidence}) == len(n.evidence)
    assert n.stats["confidence_parts"]["sources"] > 0 and n.stats["days"] >= 3
    assert n.named_by == "rules" and n.title.startswith("Bitcoin and ETF flows")


def test_confirmed_contradictions_lower_a_narratives_confidence(db: Session, s: Any) -> None:
    _etf_week(db)
    run(db, s)
    n = db.scalar(select(RdNarrative))
    before = n.confidence
    th = db.scalar(select(RdThread).where(RdThread.narrative_id == n.id))
    a, b = list(db.scalars(select(RdItem).where(RdItem.thread_id == th.id)))[:2]
    db.add(RdContradiction(key="x", thread_id=th.id, a_item=a.id, b_item=b.id, kind="figure", status="confirmed", detail={}))
    db.commit()
    narratives.build(db, NOW, s)
    db.refresh(n)
    assert n.confidence < before and n.stats["contradictions"]["confirmed"] == 1


def test_the_pc_names_a_narrative_unless_it_adds_a_number(db: Session, on: Any) -> None:
    _etf_week(db)
    run(db, on, NOW)
    pc_up(db)
    narratives.name(db, utcnow(), on)
    n = db.scalar(select(RdNarrative))
    job = db.get(IntelJob, n.name_job)
    assert job.key == f"rd:n:{n.id}" and "Reuters" in job.payload["user"]
    job.status, job.result_by, job.result = "done", "pc", {"output": {"title": "Bitcoin ETF outflows deepen to $9bn", "thesis": "Funds keep selling."}}
    db.commit()
    narratives.name(db, utcnow(), on)
    db.refresh(n)
    assert n.named_by == "rules" and "9" in n.stats["name_refused"]
    n.name_job = pc.think(db, "rd:n:x", "s", "u", pc.NAME_SCHEMA, "name", utcnow(), on).id
    j = db.get(IntelJob, n.name_job)
    j.status, j.result_by, j.result = "done", "pc", {"output": {"title": "Bitcoin ETF exodus", "thesis": "Spot ETF holders keep redeeming for a fourth day."}}
    db.commit()
    narratives.name(db, utcnow(), on)
    db.refresh(n)
    assert n.named_by == "pc" and n.title == "Bitcoin ETF exodus"


def test_narratives_identified_before_the_benchmark_desks(db: Session, s: Any) -> None:
    _etf_week(db)
    run(db, s)
    n = db.scalar(select(RdNarrative))
    assert n.competitor["outcome"] == "pending"
    db.add(TbPost(source="WatcherGuru", message_id=1, text="JUST IN: Bitcoin ETFs see $3bn outflows", headline="Bitcoin ETFs see $3bn outflows",
                  posted_at=NOW + timedelta(hours=5)))
    db.commit()
    n.competitor = {}
    narratives.track_competitors(db, NOW + timedelta(hours=6))
    db.refresh(n)
    assert n.competitor["outcome"] == "ahead" and n.competitor["discovery_lead_min"] == 300 and n.competitor["source"] == "WatcherGuru"
    board = narratives.scoreboard(db, NOW + timedelta(hours=6))
    assert board["ahead"] == 1 and board["ahead_pct"] == 100.0 and board["median_lead_min"] == 300


def test_a_narrative_no_desk_covers_settles_as_not_covered(db: Session, s: Any) -> None:
    _etf_week(db)
    run(db, s)
    narratives.track_competitors(db, NOW + timedelta(hours=80))
    assert db.scalar(select(RdNarrative)).competitor["outcome"] == "not_covered"


# ------------------------------------------------------------------ the Terminal's views

def test_the_radar_switches_to_memory_and_every_contact_opens(db: Session, s: Any) -> None:
    from app.terminal import radar as v0

    _etf_week(db)
    run(db, s)
    v = v0.view(db, NOW)
    assert v["mode"] == "memory" and v["total"] == 5 and v["threads"] and v["narratives"]
    blip = next(b for b in v["blips"] if b["title"].startswith("Bitcoin ETF redemptions"))
    d = view.contact(db, blip["id"], NOW)
    assert d["item"]["title"].startswith("Bitcoin ETF redemptions") and d["item"]["url"].startswith("https://news.test/")
    assert d["sources"][0]["original"] and {x["name"] for x in d["sources"]} >= {"FT", "Reuters"}
    assert [t["at"] for t in d["timeline"]] == sorted(t["at"] for t in d["timeline"]) and any(t["this"] for t in d["timeline"])
    assert d["thread"]["state"] in ("developing", "established") and d["narrative"]["level"] in ("low", "medium", "high")


def test_a_preview_contact_opens_from_its_source_row(db: Session) -> None:
    ev = NdEvent(key="move:BTC:1h:down:10", kind="market", title="Bitcoin -3%", headline="Bitcoin falls 3% in an hour", first_seen=NOW - timedelta(hours=1),
                 status="released", category="crypto", facts={"tickers": ["BTC"]}, sources=[{"name": "Hyperliquid", "url": "https://hl.test", "at": "x"}])
    db.add(ev)
    db.commit()
    d = view.contact(db, f"event:{ev.id}", NOW)
    assert d["mode"] == "preview" and d["item"]["title"] == "Bitcoin falls 3% in an hour" and d["sources"][0]["name"] == "Hyperliquid"
    with pytest.raises(LookupError):
        view.contact(db, "event:999999", NOW)


def test_retention_180_days_of_metadata_30_of_vectors(db: Session, s: Any) -> None:
    from app.terminal.edmemory import encode

    for days, title in ((200, "Old Bitcoin story"), (40, "Bitcoin story last month"), (1, "Bitcoin today")):
        db.add(RdItem(key=f"k{days}", kind="news", title=title, at=NOW - timedelta(days=days), entities=["asset:BTC"], facts={}, vec=encode([0.1] * 256)))
    db.commit()
    assert memory.prune(db, NOW)["items"] == 1
    left = {i.title: i.vec for i in db.scalars(select(RdItem))}
    assert set(left) == {"Bitcoin story last month", "Bitcoin today"} and left["Bitcoin story last month"] is None and left["Bitcoin today"]


def test_the_api(client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch, s: Any) -> None:
    assert client.post("/api/terminal/radar/run").status_code == 409  # off by default
    monkeypatch.setattr(s, "radar_mode", "shadow")
    _etf_week(db)
    out = client.post("/api/terminal/radar/run").json()
    assert out["ingest"]["news"] == 4 and "failed" not in str(out)
    r = client.get("/api/terminal/radar").json()
    key = r["blips"][0]["id"]
    assert client.get("/api/terminal/radar/contact", params={"key": key}).json()["item"]["key"] == key
    assert client.get("/api/terminal/radar/contact", params={"key": "bad key"}).status_code == 422
    nv = client.get("/api/terminal/radar/narratives").json()
    assert nv["narratives"] and "scoreboard" in nv
    cv = client.get("/api/terminal/radar/contradictions").json()
    assert set(cv) >= {"confirmed", "speculative", "pending", "dismissed"}
    assert client.post("/api/terminal/radar/contradictions/12345", json={"status": "confirmed"}).status_code == 404


def test_the_real_pc_worker_answers_a_radar_job_end_to_end(client: TestClient, db: Session, on: Any) -> None:
    """worker/pricechat_worker/intel.py against the real /api/intel-worker routes: a narrative's name, signed, validated and applied."""
    from tests.test_intel_channel_api import TOKEN as WORKER_TOKEN
    from tests.test_intel_worker_roundtrip import FakeOllama, make_worker

    on.intel_worker_token_sha256 = hashlib.sha256(WORKER_TOKEN.encode()).hexdigest()
    _etf_week(db)
    run(db, on, NOW)
    n = db.scalar(select(RdNarrative))
    fake = FakeOllama(analysis={"title": "Bitcoin ETF exodus", "thesis": "Spot ETF holders keep redeeming."})
    w = make_worker(client, fake)
    w.beat()
    narratives.name(db, utcnow(), on)
    db.refresh(n)
    assert n.name_job and w.step() == 1
    path, body = fake.seen[0]
    assert path == "/api/chat" and body["format"] == pc.NAME_SCHEMA and "Reuters" in body["messages"][1]["content"]
    narratives.name(db, utcnow(), on)
    db.refresh(n)
    assert n.named_by == "pc" and n.title == "Bitcoin ETF exodus"


import pytest as _pytest_reads


@_pytest_reads.fixture(autouse=True)
def _preview_reads_on(monkeypatch):
    """These tests measure against the Telegram benchmark desks (stored tb_posts). Production keeps the reads paused
    (TELEGRAM_PREVIEW_READS=off, owner 2026-12-03); the paused behaviour is tested in test_coverage_restore_20261203.py."""
    from app.terminal import benchmark as _bench

    monkeypatch.setattr(_bench, "reads_on", lambda settings=None: True)
