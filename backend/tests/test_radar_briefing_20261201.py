"""Intelligence Radar R9, the Daily Intelligence Briefing (owner, 2026-12-01 overnight): what changed, what is accelerating, what competitors
are missing, what is going viral, what to watch tomorrow, what findings are ready; every line traceable; a daily copy kept for R10."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.benchmark import TbPost
from app.models.findings import TmFinding
from app.models.radar import RdCatalyst, RdNarrative
from app.radar import briefing, memory, viral
from tests.test_radar_memory_20261201 import NOW, run, s, story  # noqa: F401  (s: fixture)
from tests.test_radar_viral_20261201 import m, post


def _day(db: Session, s: Any) -> None:
    story(db, "Coinbase faces SEC probe over listings", 20, source="Reuters")
    story(db, "Coinbase SEC probe widens to staking products", 10, source="Bloomberg")
    story(db, "Nvidia supplier warns on chip demand", 6, source="Reuters", category="stocks")
    story(db, "Nvidia supplier chip demand warning hits shares", 3, source="FT", category="stocks")
    run(db, s)


def test_competitors_missing_on_record_stories_no_desk_carried(db: Session, s: Any) -> None:
    _day(db, s)
    db.add(TbPost(source="WatcherGuru", message_id=1, text="JUST IN: Coinbase SEC probe widens", headline="Coinbase SEC probe widens to staking",
                  posted_at=NOW - timedelta(hours=9)))
    db.commit()
    miss = briefing.competitors_missing(db, NOW)
    titles = [x["title"] for x in miss]
    assert any("Nvidia" in t for t in titles) and not any("Coinbase" in t for t in titles)  # the desk carried Coinbase, not Nvidia
    n = next(x for x in miss if "Nvidia" in x["title"])
    assert n["sources"] == ["FT", "Reuters"] and n["key"].startswith("story:")


def test_the_briefing_answers_all_six_questions_with_evidence(db: Session, s: Any) -> None:
    _day(db, s)
    db.add(RdNarrative(key="k", title="Crypto regulation tightening", entities=["inst:SEC", "company:Coinbase"], first_at=NOW - timedelta(days=2),
                       discovered_at=NOW - timedelta(hours=3), latest_at=NOW, latest={"title": "Coinbase SEC probe widens", "key": "story:x"}, evidence=[],
                       stats={"momentum": "rising"}, competitor={}, thread_ids=[], state="emerging", level="medium", confidence=0.55))
    db.add(RdCatalyst(key="fomc:x", kind="central_bank", title="FOMC decision (December 8-9, 2026) with projections", at=NOW + timedelta(hours=20), source="Federal Reserve",
                      official=True, entities=["inst:Fed"], narrative_ids=[], expectation={}, outcome={}, status="upcoming"))
    db.add(TmFinding(key="f1", kind="record", subject="GOLD", headline="Gold at a record", found_at=NOW, score=70, status="pending", cleared=True, sources=["SEC EDGAR"]))
    post(db, "Bitcoin liquidations top $500M as price dumps 6%", m(900, 200, 80, 40), followers=2000)
    viral.rank(db, NOW)
    db.commit()
    b = briefing.build(db, NOW, s)
    assert set(b) >= {"changed", "accelerating", "missing", "viral", "watch", "ready", "summary"}
    assert b["accelerating"][0]["title"] == "Crypto regulation tightening" and b["accelerating"][0]["latest_key"] == "story:x"
    assert any(c["kind"] == "narrative" for c in b["changed"])
    assert b["watch"][0]["kind"] == "catalyst" and b["watch"][0]["official"] and b["watch"][0]["source"] == "Federal Reserve"
    assert b["viral"][0]["verification"] in ("unverified", "pending") and b["viral"][0]["handle"] == "smalltrader"
    assert b["ready"][0]["text"] == "Gold at a record" and b["ready"][0]["publishable"]
    assert any(line.startswith("Accelerating: Crypto regulation tightening") for line in b["summary"])
    assert b["summary"][-1].startswith("1 finding ready to publish on your approval")


def test_a_daily_copy_is_kept_once_after_six_utc(db: Session, s: Any) -> None:
    _day(db, s)
    # the next day: setting up the day may already have kept today's copy when the suite runs after 06:00 UTC
    nxt = NOW + timedelta(days=1)
    early = nxt.replace(hour=5, minute=0)
    late = nxt.replace(hour=7, minute=0)
    assert briefing.snapshot(db, early, s) is False
    assert briefing.snapshot(db, late, s) is True and briefing.snapshot(db, late + timedelta(hours=2), s) is False
    _, st = memory._state(db, late)
    assert late.strftime("%Y-%m-%d") in st["briefings"] and "summary" in st["briefings"][late.strftime("%Y-%m-%d")]


def test_the_api(client: TestClient, db: Session, s: Any) -> None:
    _day(db, s)
    r = client.get("/api/terminal/radar/briefing").json()
    assert set(r) >= {"changed", "accelerating", "missing", "viral", "watch", "ready", "summary"} and isinstance(r["summary"], list)


import pytest as _pytest_reads


@_pytest_reads.fixture(autouse=True)
def _preview_reads_on(monkeypatch):
    """These tests measure against the Telegram benchmark desks (stored tb_posts). Production keeps the reads paused
    (TELEGRAM_PREVIEW_READS=off, owner 2026-12-03); the paused behaviour is tested in test_coverage_restore_20261203.py."""
    from app.terminal import benchmark as _bench

    monkeypatch.setattr(_bench, "reads_on", lambda settings=None: True)
