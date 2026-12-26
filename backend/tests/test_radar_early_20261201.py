"""Intelligence Radar R5, Early Signals (owner, 2026-12-01): emerging themes, unusual clusters of announcements, accelerating community
discussions and changes in narrative momentum, found before widespread media coverage, and each one tracked against what happened next
(useful or noise, with the lead time)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.benchmark import TbPost
from app.models.community import CommunityTopic
from app.models.radar import RdEarly, RdItem, RdNarrative
from app.radar import early
from tests.test_radar_claims_20261201 import closes, days
from tests.test_radar_memory_20261201 import NOW, s  # noqa: F401  (s: fixture)

n_ = [0]


def item(db: Session, title: str, hours_ago: float, source: str = "The Block", tier: int = 2, kind: str = "news", entities: list[str] | None = None,
         lane: str = "", **facts: Any) -> RdItem:
    n_[0] += 1
    it = RdItem(key=f"t:{n_[0]}", kind=kind, lane=lane, source=source, tier=tier, title=title, at=NOW - timedelta(hours=hours_ago),
                entities=entities if entities is not None else ["asset:SOL", "theme:ETF"], facts=facts, sector="crypto")
    db.add(it)
    db.commit()
    return it


def sig(db: Session) -> RdEarly:
    return db.scalar(select(RdEarly))


def _sol_etf_theme(db: Session) -> None:
    item(db, "Solana ETF filing spotted by analysts", 20, source="The Block")
    item(db, "Issuers race for a Solana ETF", 12, source="CoinDesk")
    item(db, "Solana ETF chatter grows among desks", 3, source="Decrypt")
    item(db, "Solana staking ETF talk resurfaces", 1, source="The Block")


# ------------------------------------------------------------------ detectors

def test_an_emerging_theme_is_flagged_before_the_major_outlets(db: Session) -> None:
    item(db, "Solana ETF mentioned once", 24 * 9, source="Reuters", tier=1)  # a quiet baseline
    _sol_etf_theme(db)
    out = early.detect(db, NOW)
    assert out["theme"] == 1
    w = sig(db)
    assert w.kind == "theme" and w.subject == ["asset:SOL", "theme:ETF"] and w.title == "Solana + ETF flows" and w.status == "watching"
    assert w.metrics["count_24h"] == 4 and w.metrics["ratio"] >= 3 and w.coverage["majors_24h"] == 0 and len(w.evidence) == 4
    assert "4 items in 24 hours from 3 sources" in w.why
    assert early.detect(db, NOW + timedelta(minutes=5))["theme"] == 0  # once, not every pass


def test_a_theme_the_major_outlets_already_carry_is_not_early(db: Session) -> None:
    _sol_etf_theme(db)
    item(db, "Solana ETF approved, Reuters reports", 2, source="Reuters", tier=1)
    item(db, "Solana ETF approval explained", 1, source="Bloomberg", tier=1)
    assert early.detect(db, NOW)["theme"] == 0


def test_an_unusual_cluster_of_announcements(db: Session) -> None:
    for h, venue in ((30, "upbit"), (20, "binance"), (5, "bybit")):
        item(db, f"{venue} lists INIT", h, source=venue, tier=0, kind="signal", lane="exchange", entities=["asset:INIT", "theme:Listings"])
    assert early.detect(db, NOW)["cluster"] >= 1
    w = db.scalar(select(RdEarly).where(RdEarly.kind == "cluster", RdEarly.subject_key == "asset:INIT"))
    assert w.metrics["venues"] == ["binance", "bybit", "upbit"] and "3 primary announcements about INIT in 48 hours across 3 venues" in w.why


def test_an_accelerating_community_discussion(db: Session) -> None:
    db.add(CommunityTopic(name="Hyperliquid unlock worries", description="", keywords=["hype", "unlock"], first_seen_at=NOW - timedelta(days=3),
                          last_seen_at=NOW - timedelta(hours=1), message_count=40, participant_count=9, count_24h=14, count_prev_24h=4))
    db.commit()
    assert early.detect(db, NOW)["community"] == 1
    w = sig(db)
    assert w.kind == "community" and w.subject == ["asset:HYPE"] and "14 messages in 24 hours, up from 4" in w.why


def test_a_change_in_narrative_momentum(db: Session) -> None:
    n = RdNarrative(key="asset:BTC|theme:ETF", title="Bitcoin and ETF flows", entities=["asset:BTC", "theme:ETF"], first_at=NOW - timedelta(days=5),
                    discovered_at=NOW - timedelta(days=4), latest_at=NOW, latest={}, evidence=[], stats={"momentum": "steady"}, competitor={}, thread_ids=[],
                    state="active")
    db.add(n)
    db.commit()
    early.detect(db, NOW - timedelta(hours=30))  # first seen steady
    n.stats = {"momentum": "rising"}
    db.commit()
    assert early.detect(db, NOW)["momentum"] == 1
    w = sig(db)
    assert w.kind == "momentum" and w.narrative_id == n.id and "turned rising after 30 hours steady" in w.why


def test_a_quick_flip_is_not_a_momentum_change(db: Session) -> None:
    n = RdNarrative(key="k", title="T", entities=["asset:BTC"], first_at=NOW, discovered_at=NOW, latest_at=NOW, latest={}, evidence=[],
                    stats={"momentum": "steady"}, competitor={}, thread_ids=[], state="active")
    db.add(n)
    db.commit()
    early.detect(db, NOW - timedelta(hours=3))
    n.stats = {"momentum": "rising"}
    db.commit()
    assert early.detect(db, NOW)["momentum"] == 0


# ------------------------------------------------------------------ tracking: useful or noise

def test_a_signal_the_major_outlets_follow_was_useful_with_its_lead(db: Session) -> None:
    _sol_etf_theme(db)
    early.detect(db, NOW)
    item(db, "Solana ETF: SEC weighs filings", -5, source="Reuters", tier=1)
    item(db, "Solana ETF race heats up", -6, source="Bloomberg", tier=1)
    item(db, "Solana ETF filings explained", -8, source="FT", tier=1)
    early.track(db, NOW + timedelta(hours=10))
    w = sig(db)
    assert w.status == "useful" and w.outcome["lead_min"] == 300 and w.outcome["outlets_after"] == ["Bloomberg", "FT", "Reuters"]
    assert "3 major outlets followed" in w.outcome["reasons"][0] and len(w.outcome["developments"]) == 3


def test_a_benchmark_desk_covering_it_counts(db: Session) -> None:
    _sol_etf_theme(db)
    early.detect(db, NOW)
    db.add(TbPost(source="WatcherGuru", message_id=5, text="JUST IN: Solana ETF filed", headline="Solana ETF filed", posted_at=NOW + timedelta(hours=2)))
    db.commit()
    early.track(db, NOW + timedelta(hours=3))
    w = sig(db)
    assert w.status == "useful" and w.outcome["competitor"]["source"] == "WatcherGuru" and w.outcome["lead_min"] == 120


def test_an_unusual_move_counts(db: Session) -> None:
    flat = [100 + (i % 2) * 0.5 for i in range(30)]
    closes(db, "SOL", days(NOW - timedelta(days=29), flat) + [((NOW + timedelta(days=1)).date().isoformat(), 112.0)])
    _sol_etf_theme(db)
    early.detect(db, NOW)
    early.track(db, NOW + timedelta(days=2))
    w = sig(db)
    assert w.status == "useful" and w.outcome["move"]["unusual"] and w.outcome["move"]["instrument"] == "SOL"


def test_nothing_following_within_seven_days_is_noise(db: Session) -> None:
    _sol_etf_theme(db)
    early.detect(db, NOW)
    early.track(db, NOW + timedelta(days=3))
    assert sig(db).status == "watching"
    early.track(db, NOW + timedelta(days=8))
    w = sig(db)
    assert w.status == "noise" and w.outcome["reasons"] == ["nothing followed within 7 days"]


def test_the_scoreboard_and_the_owners_call(db: Session) -> None:
    for i, (kind, status, lead) in enumerate([("theme", "useful", 120), ("theme", "useful", 600), ("theme", "noise", None), ("cluster", "noise", None),
                                              ("community", "watching", None)]):
        db.add(RdEarly(key=f"e{i}", kind=kind, subject=["asset:X"], subject_key=f"asset:X{i}", title="X", detected_at=NOW - timedelta(days=1), status=status,
                       metrics={}, coverage={}, evidence=[], outcome={"lead_min": lead} if lead else {}))
    db.commit()
    b = early.scoreboard(db, NOW)["kinds"]
    assert b["theme"]["precision_pct"] == 66.7 and b["theme"]["median_lead_min"] == 600 and b["cluster"]["precision_pct"] == 0.0
    assert b["community"]["precision_pct"] is None and b["all"]["signals"] == 5
    w = db.scalar(select(RdEarly).where(RdEarly.key == "e2"))
    early.decide(db, w.id, "useful", "the move came on day 9", NOW)
    assert db.get(RdEarly, w.id).status == "useful" and early.scoreboard(db, NOW)["kinds"]["theme"]["precision_pct"] == 100.0


def test_the_api(client: TestClient, db: Session) -> None:
    _sol_etf_theme(db)
    early.detect(db, NOW)
    v = client.get("/api/terminal/radar/early").json()
    assert v["watching"][0]["kind"] == "theme" and v["watching"][0]["label"] == "Emerging theme" and "theme" in v["scoreboard"]["kinds"]
    r = client.post(f"/api/terminal/radar/early/{v['watching'][0]['id']}", json={"status": "noise"})
    assert r.status_code == 200 and r.json()["status"] == "noise"
    assert client.post("/api/terminal/radar/early/99999", json={"status": "noise"}).status_code == 404


@pytest.mark.parametrize("hours", [0.5, 25])
def test_the_engine_runs_early_signals_every_pass(db: Session, s: Any, hours: float) -> None:
    from app.radar import engine

    out = engine.tick(db, NOW + timedelta(hours=hours), s)
    assert "early" in out and "early_track" in out and "failed" not in str(out)


import pytest as _pytest_reads


@_pytest_reads.fixture(autouse=True)
def _preview_reads_on(monkeypatch):
    """These tests measure against the Telegram benchmark desks (stored tb_posts). Production keeps the reads paused
    (TELEGRAM_PREVIEW_READS=off, owner 2026-12-03); the paused behaviour is tested in test_coverage_restore_20261203.py."""
    from app.terminal import benchmark as _bench

    monkeypatch.setattr(_bench, "reads_on", lambda settings=None: True)
