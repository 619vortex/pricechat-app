"""Intelligence Radar R6, the Viral Radar (owner, 2026-12-01): viral and accelerating price-related X posts, ranked by engagement velocity,
relative account performance, financial relevance, originality and discussion; small accounts included; the PC reads the story and claims;
verified news, opinions, predictions and rumours kept apart; virality never establishes accuracy; drafts with attribution; costs and
coverage estimated before any read is expanded; shadow only."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.intel import IntelJob
from app.models.radar import RdItem, RdNarrative, RdViral
from app.models.trending import TtSignal
from app.radar import viral
from tests.test_radar_memory_20261201 import NOW, on, pc_up, s  # noqa: F401  (on, s: fixtures)

n_ = [0]


def m(likes: int, reposts: int = 0, replies: int = 0, quotes: int = 0) -> dict[str, int]:
    return {"like_count": likes, "retweet_count": reposts, "reply_count": replies, "quote_count": quotes}


def post(db: Session, text: str, metrics: dict[str, int], hours_ago: float = 2, handle: str = "smalltrader", followers: int | None = 800,
         tier: str = "", source: str = "discovery", at: Any = None) -> RdViral:
    n_[0] += 1
    return viral.upsert(db, at or NOW, post_id=str(9000 + n_[0]), handle=handle, text=text, url=f"https://x.com/{handle}/status/{9000 + n_[0]}",
                        posted_at=NOW - timedelta(hours=hours_ago), metrics=metrics, source=source, followers=followers, tier=tier)


# ------------------------------------------------------------------ collecting and ranking

def test_watchlist_posts_already_read_are_collected_for_free_with_their_growth(db: Session) -> None:
    db.add(TtSignal(source="x_accounts", external_id="xpost:1", title="BTC breaks $100k, shorts liquidated", url="https://x.com/zachxbt/status/1",
                    outlet="@zachxbt", engagement=100, history=[], published_at=NOW - timedelta(hours=1), first_seen=NOW - timedelta(hours=1),
                    last_seen=NOW, extra={"post_id": "1", "handle": "zachxbt", "tier": "B", "metrics": m(80, 10)}))
    db.commit()
    assert viral.collect(db, NOW) == {"watchlist": 1}
    v = db.scalar(select(RdViral))
    assert v.source == "watchlist" and v.tier == "B" and v.entities[0] == "asset:BTC" and len(v.snapshots) == 1
    db.scalar(select(TtSignal)).extra = {**db.scalar(select(TtSignal)).extra, "metrics": m(400, 60)}
    db.commit()
    viral.collect(db, NOW + timedelta(minutes=30))
    db.refresh(v)
    assert len(v.snapshots) == 2 and v.snapshots[-1][1] == 400  # a new snapshot only when the numbers moved


def test_velocity_comes_from_snapshots_and_a_small_account_can_outrank_a_big_one(db: Session) -> None:
    small = post(db, "Gold just broke its record high, $GLD ripping", m(50, 5), handle="tinygold", followers=900)
    viral._snap(small, NOW + timedelta(hours=1), m(450, 80, 30, 10))
    big = post(db, "Gold at a record high again", m(50, 5), handle="bigmacro", followers=900_000)
    viral._snap(big, NOW + timedelta(hours=1), m(450, 80, 30, 10))
    viral.rank(db, NOW + timedelta(hours=1))
    assert small.scores["velocity_per_h"] == big.scores["velocity_per_h"] > 500
    assert small.scores["small_account"] and not big.scores["small_account"]
    assert small.scores["relative"] > 10 * big.scores["relative"] and small.score > big.score


def test_posts_not_about_prices_never_rank_high_however_viral(db: Session) -> None:
    pet = post(db, "my cat learned to open the fridge lol", m(90_000, 20_000), followers=2000)
    btc = post(db, "Bitcoin liquidations top $500M as price dumps 6%", m(900, 200, 80, 40), followers=2000)
    viral.rank(db, NOW)
    assert pet.scores["relevance"] < 0.3 and btc.scores["relevance"] >= 0.6 and btc.score > pet.score


def test_copies_lose_originality_and_replies_and_quotes_count_as_discussion(db: Session) -> None:
    first = post(db, "Fed's Powell signals a rate cut in December, yields drop", m(300, 40, 120, 60), hours_ago=3, handle="macro1")
    copy = post(db, "Fed's Powell signals a rate cut in December, yields drop", m(300, 40, 5, 0), hours_ago=1, handle="copycat")
    viral.rank(db, NOW)
    assert first.scores["originality"] == 1.0 and copy.scores["originality"] == 0.3 and copy.scores["copy_of"] == first.post_id
    assert first.scores["discussion"] > copy.scores["discussion"]


@pytest.mark.parametrize("text, kind", [("Hearing that Binance is about to delist $XRP, unconfirmed", "rumour"),
                                        ("BTC will hit $150k by end of next year", "prediction"),
                                        ("I think gold is massively undervalued here, bullish", "opinion"),
                                        ("Nvidia reports record quarterly revenue of $35B", "news")])
def test_news_opinion_prediction_and_rumour_are_kept_apart(text: str, kind: str) -> None:
    assert viral.classify(text) == kind


# ------------------------------------------------------------------ virality is never evidence

def test_a_viral_post_without_an_on_record_source_stays_unverified(db: Session) -> None:
    v = post(db, "Tether is insolvent, banks pulling out", m(250_000, 90_000, 40_000, 20_000))
    v.kind, v.score = "news", 99.0
    db.commit()
    got = viral.verify(db, v, NOW)
    assert got["status"] == "unverified" and "reach is not evidence" in got["why"]


def test_an_on_record_report_verifies_it_and_a_denial_disputes_it(db: Session) -> None:
    v = post(db, "Coinbase to list stock tokens next week, says exec", m(500, 50))
    v.kind = "news"
    db.add(RdItem(key="r1", kind="news", title="Coinbase to list tokenized stocks next week", source="Reuters", tier=1, at=NOW - timedelta(hours=1),
                  entities=["company:Coinbase"], facts={}))
    db.commit()
    got = viral.verify(db, v, NOW)
    assert got["status"] == "verified" and got["sources"][0]["name"] == "Reuters"
    db.add(RdItem(key="r2", kind="news", title="Coinbase denies plan to list stock tokens", source="Bloomberg", tier=1, at=NOW, entities=["company:Coinbase"], facts={}))
    db.commit()
    assert viral.verify(db, v, NOW)["status"] == "disputed"


def test_an_official_account_is_its_own_primary_source(db: Session) -> None:
    v = post(db, "The Federal Reserve announces a 25bp rate cut", m(5000, 900), handle="federalreserve", tier="A", followers=None)
    v.kind = "news"
    assert viral.verify(db, v, NOW)["status"] == "verified"


def test_drafts_carry_attribution_and_never_state_a_rumour_as_fact(db: Session) -> None:
    r = post(db, "Hearing BlackRock will file for an XRP ETF tomorrow", m(800, 100))
    r.kind, r.verification = "rumour", {"status": "unverified"}
    d = viral.draft(r)
    assert d["text"].startswith("Unverified: @smalltrader on X says") and "No major outlet or official source has confirmed it" in d["text"]
    assert d["attribution"]["url"] == r.url and d["label"] == "rumour" and d["status"] == "draft"
    n = post(db, "Coinbase to list stock tokens next week", m(800, 100))
    n.kind, n.story = "news", "Coinbase will list stock tokens next week"
    n.verification = {"status": "verified", "sources": [{"name": "Reuters"}]}
    assert viral.draft(n)["text"] == "Coinbase will list stock tokens next week. Reported by Reuters. First flagged on X by @smalltrader."
    p = post(db, "SOL to $500 by summer", m(800, 100))
    p.kind = "prediction"
    assert "A forecast, not a fact" in viral.draft(p)["text"]


def test_posts_are_connected_to_existing_narratives(db: Session, s: Any) -> None:
    db.add(RdNarrative(key="asset:BTC|theme:ETF", title="Bitcoin and ETF flows", entities=["asset:BTC", "theme:ETF"], first_at=NOW, discovered_at=NOW,
                       latest_at=NOW, latest={}, evidence=[], stats={}, competitor={}, thread_ids=[], state="active", confidence=0.6))
    db.commit()
    v = post(db, "Bitcoin ETF outflows accelerate, $BTC down 4%", m(2000, 400, 100, 50))
    viral.rank(db, NOW)
    viral.finish(db, NOW)
    db.refresh(v)
    assert v.narrative_id is not None and v.verification["status"] == "unverified" and v.draft["label"] in ("unverified", "rumour")


# ------------------------------------------------------------------ the PC reads the story

def test_the_pc_reads_leading_posts_after_the_editor_and_its_reading_is_checked(db: Session, on: Any) -> None:
    v = post(db, "Hearing Binance is about to delist $XRP in Europe", m(3000, 600, 200, 100))
    viral.rank(db, NOW)
    pc_up(db)
    viral.think(db, utcnow(), on)
    job = db.scalar(select(IntelJob).where(IntelJob.key == f"rd:x:{v.id}"))
    assert job.kind == "radar.think" and "@smalltrader" in job.payload["user"] and job.payload["schema"] == viral.VIRAL_SCHEMA
    job.status, job.result_by = "done", "pc"
    job.result = {"output": viral.validate({"story": "Binance may delist XRP in Europe, see https://spam.test", "kind": "news", "claims": ["Binance delists XRP"]})}
    db.commit()
    viral.think(db, utcnow(), on)
    db.refresh(v)
    assert v.read_by == "pc" and "spam.test" not in v.story and v.kind == "rumour"  # "hearing" is a rumour, whatever the reading said
    with pytest.raises(ValueError):
        viral.validate({"story": "x", "kind": "fact", "claims": []})


# ------------------------------------------------------------------ topics, costs, discovery

def test_emerging_topics_and_small_accounts(db: Session) -> None:
    for i in range(3):
        post(db, f"Silver squeeze: $SLV up {5 + i}% as shorts cover", m(400, 80, 30, 10), hours_ago=1 + i, handle=f"silver{i}", followers=500)
    post(db, "Silver steady", m(10), hours_ago=10, handle="old", followers=500)
    viral.rank(db, NOW)
    t = next(t for t in viral.topics(db, NOW) if t["subject"] == "Silver")
    assert t["posts"] == 4 and t["accounts"] == 4 and t["last_6h"] == 3 and t["growing"] and t["small_accounts"] == 4


def test_costs_and_coverage_are_estimated_before_any_read(db: Session, monkeypatch: pytest.MonkeyPatch, s: Any) -> None:
    monkeypatch.setattr(s, "x_daily_budget_usd", 5.0)
    monkeypatch.setattr(s, "x_monthly_budget_usd", 30.0)
    e = viral.estimate(db, s, NOW)
    plans = {p["name"]: p for p in e["plans"]}
    assert e["reads"] == "off" and plans["Shadow (now)"]["usd_day"] == 0.0
    assert plans["Light discovery"] == {**plans["Light discovery"], "posts_per_day": 120, "users_per_day": 96, "usd_day": 1.56, "usd_month": 46.8}
    assert plans["Hourly discovery"]["usd_day"] == round(264 * 0.005 + 192 * 0.010, 2)
    assert e["x_budget"]["posting_reserve_day"] == 1.5 and e["x_budget"]["headroom_today"] == 3.5 and not plans["Wide discovery"]["fits_today"]


class FakeX:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def search_recent(self, query: str, max_results: int = 10, authors: bool = True, **kw: Any) -> dict[str, Any]:
        self.calls.append("search")
        return {"data": [{"id": "77", "text": "Oil spikes 5% as OPEC cuts output, $USO", "author_id": "u1", "created_at": NOW.isoformat(),
                          "public_metrics": m(300, 50, 20, 5)}],
                "includes": {"users": [{"id": "u1", "username": "oilwatcher", "public_metrics": {"followers_count": 1200}}]}}

    async def users_by_ids(self, ids: list[str]) -> dict[str, Any]:
        self.calls.append("users")
        return {"data": [{"id": "u1", "username": "oilwatcher", "public_metrics": {"followers_count": 1200}}]}

    async def public_posts(self, ids: list[str]) -> dict[str, Any]:
        self.calls.append("lookup")
        return {"data": [{"id": ids[0], "public_metrics": m(900, 150, 60, 20)}]}


def test_discovery_never_reads_while_off(db: Session, s: Any) -> None:
    x = FakeX()
    out = asyncio.run(viral.discover(db, NOW, s, x))
    assert out == {"skipped": "Viral Radar reads are off (VIRAL_RADAR_READS)"} and x.calls == []


def test_discovery_reads_inside_its_cap_and_the_posting_reserve(db: Session, monkeypatch: pytest.MonkeyPatch, s: Any) -> None:
    monkeypatch.setattr(s, "viral_radar_reads", "on")
    monkeypatch.setattr(s, "viral_radar_mode", "sectors")
    monkeypatch.setattr(s, "viral_radar_daily_usd", 0.2)
    monkeypatch.setattr(s, "x_daily_budget_usd", 5.0)
    monkeypatch.setattr(s, "x_monthly_budget_usd", 30.0)
    x = FakeX()
    out = asyncio.run(viral.discover(db, NOW, s, x))
    assert out["posts"] == 1 and out["sector"] == "crypto" and x.calls == ["search", "lookup"]
    v = db.scalar(select(RdViral).where(RdViral.post_id == "77"))
    assert v.handle == "oilwatcher" and v.followers == 1200 and v.source == "discovery" and len(v.snapshots) == 2
    assert out["spent_today"] == pytest.approx(0.155)
    second = asyncio.run(viral.discover(db, NOW, s, x))
    assert "own cap of $0.20 a day" in second["skipped"] and x.calls == ["search", "lookup"]  # refused before any read
    monkeypatch.setattr(s, "viral_radar_daily_usd", 5.0)
    monkeypatch.setattr(s, "x_daily_budget_usd", 1.6)  # leaves under the $1.50 posting reserve
    assert "posting reserve" in asyncio.run(viral.discover(db, NOW, s, x))["skipped"]


def test_targeted_discovery_searches_only_valuable_subjects_inside_the_month(db: Session, monkeypatch: pytest.MonkeyPatch, s: Any) -> None:
    """Owner 2026-12-01: a Viral Radar strategy inside the existing $30/month X budget, high-value discovery over broad scanning."""
    from app.radar import memory as mem

    monkeypatch.setattr(s, "viral_radar_reads", "on")
    monkeypatch.setattr(s, "x_daily_budget_usd", 5.0)
    monkeypatch.setattr(s, "x_monthly_budget_usd", 30.0)
    x = FakeX()
    assert "nothing valuable" in asyncio.run(viral.discover(db, NOW, s, x))["skipped"] and x.calls == []  # nothing worth it: no read
    monkeypatch.setattr(viral, "targets", lambda db, now: [{"subject": "asset:OIL", "query": "(Oil) (OPEC) -is:retweet -is:reply lang:en", "value": 70,
                                                           "kind": "exclusive", "title": "Oil spikes as OPEC cuts output"}])
    out = asyncio.run(viral.discover(db, NOW, s, x))
    assert out["mode"] == "targeted" and out["target"]["subject"] == "asset:OIL" and x.calls[:2] == ["search", "users"]
    assert out["spent_today"] == pytest.approx(0.05 + 0.01 + 0.005)  # 10 posts read at most, 1 author returned, 1 re-read
    assert "nothing valuable" in asyncio.run(viral.discover(db, NOW, s, x))["skipped"]  # the same subject waits 12 h
    st, st_s = mem._state(db, NOW)
    st_s["viral_spend"] = {NOW.strftime("%Y-%m-%d"): 0.065, (NOW.replace(day=2 if NOW.day == 1 else 1)).strftime("%Y-%m-%d"): 7.99}  # another day of this month
    mem._save(st, st_s, NOW)
    db.commit()
    monkeypatch.setattr(viral, "targets", lambda db, now: [{"subject": "asset:GOLD", "query": "(Gold)", "value": 70, "kind": "early", "title": "Gold"}])
    assert "a month is reached" in asyncio.run(viral.discover(db, NOW, s, x))["skipped"]


def test_the_api_and_the_engine(client: TestClient, db: Session, s: Any) -> None:
    from app.radar import engine

    post(db, "Bitcoin liquidations top $500M as price dumps 6%", m(900, 200, 80, 40), followers=2000)
    out = engine.tick(db, NOW, s)
    assert {"viral_collect", "viral_rank", "viral_pc", "viral_finish"} <= set(out) and "failed" not in str(out)
    r = client.get("/api/terminal/radar/viral").json()
    assert r["posts"][0]["handle"] == "smalltrader" and r["costs"]["reads"] == "off" and "topics" in r and "drafts" in r
    assert r["posts"][0]["growth"] and r["small_accounts"][0]["scores"]["small_account"]


# ------------------------------------------------------------------ stage 1 (overnight): emerging discussions, research, ready drafts

def test_an_emerging_discussion_on_x_becomes_an_early_signal_before_the_major_outlets(db: Session) -> None:
    from app.models.radar import RdEarly
    from app.radar import early

    for i in range(4):
        post(db, f"Silver squeeze: $SLV up {5 + i}% as shorts cover, vaults draining", m(400, 80, 30, 10), hours_ago=1 + i, handle=f"silver{i}", followers=500)
    post(db, "Silver steady", m(10), hours_ago=10, handle="old", followers=500)
    viral.rank(db, NOW)
    assert early.detect(db, NOW)["viral"] == 1
    w = db.scalar(select(RdEarly).where(RdEarly.kind == "viral"))
    assert w.subject == ["asset:SILVER"] and w.coverage["majors_24h"] == 0 and "from 5 accounts" in w.why and w.evidence[0]["source"].startswith("@silver")
    assert early.detect(db, NOW + timedelta(minutes=5))["viral"] == 0  # once


def test_research_from_a_small_account_is_flagged(db: Session) -> None:
    r = post(db, "On-chain data: exchange BTC reserves fell 4.2% this week, the lowest since 2018; chart below. Bitcoin outflows keep rising.",
             m(600, 120, 60, 30), followers=1500, handle="chainsleuth")
    big = post(db, "On-chain data: exchange BTC reserves fell 4.2% this week, the lowest since 2018; chart below. Bitcoin outflows keep rising (2)",
               m(600, 120, 60, 30), followers=500_000, handle="megafund")
    hype = post(db, "BTC to the moon!!! Bitcoin going parabolic, buy now", m(600, 120, 60, 30), followers=1500, handle="moonboy")
    viral.rank(db, NOW)
    assert r.scores["research"] and not big.scores["research"] and not hype.scores["research"]
    assert [p["handle"] for p in viral.view(db, __import__("app.config.settings", fromlist=["get_settings"]).get_settings(), NOW)["research"]] == ["chainsleuth"]


def test_only_verified_discoveries_are_ready_as_news_drafts(db: Session, s: Any) -> None:
    v = post(db, "Coinbase to list stock tokens next week, says exec", m(5000, 900, 300, 200), followers=3000)
    db.add(RdItem(key="r1", kind="news", title="Coinbase to list tokenized stocks next week", source="Reuters", tier=1, at=NOW - timedelta(hours=1),
                  entities=["company:Coinbase"], facts={}))
    u = post(db, "Hearing Kraken will list stock tokens too", m(5000, 900, 300, 200), followers=3000)
    db.commit()
    viral.rank(db, NOW)
    viral.finish(db, NOW)
    got = viral.view(db, s, NOW)
    assert [p["post_id"] for p in got["ready"]] == [v.post_id] and u.draft.get("label") in (None, "rumour") and v.draft["label"] == "verified news"
