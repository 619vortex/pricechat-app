"""The AI editor in shadow (owner, 2026-11-29): the model decides what is worth publishing, deterministic rules verify. Stories from feed
items, independent confirmation, the floor (verification and safety only), the job queue (editor.decide), release at confirmation,
labels from benchmark desks / market / the owner, lessons, the record and the routes. Headlines are real ones from Nov 2026; sources,
times and model answers are made up."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.intel import channel
from app.models.benchmark import EdDecision, TbPost
from app.models.intel import IntelJob
from app.models.newsdesk import NdStory
from app.terminal import benchmark as bench
from app.terminal import editor as ed

UTC = timezone.utc
# date-independent (2026-12-01): yesterday at 14:00 UTC. A fixed 30 Nov fell out of the editor record's 7-day window after a week.
NOW = (datetime.now(UTC) - timedelta(days=1)).replace(hour=14, minute=0, second=0, microsecond=0)


def settings(**kw):
    return get_settings().model_copy(update={"intel_enabled": True, "terminal_editor": "shadow", **kw})


def story(db: Session, n: int, title: str, source: str, tier: int, at: datetime) -> NdStory:
    s = NdStory(link=f"https://e/{n}", title=title, source=source, tier=tier, created_at=at)
    db.add(s)
    db.flush()
    return s


def answer(db: Session, d: EdDecision, out: dict, by: str = "pc") -> None:
    j = db.get(IntelJob, d.job_id)
    j.status, j.result_by, j.result, j.latency_ms = "done", by, {"output": out, "model": "qwen3.8:27b"}, 4200
    db.commit()


PUBLISH = {"decision": "publish", "urgency": "breaking", "priority": 88, "beat": "crypto", "why": "Strategy buying more bitcoin moves the market",
           "angle": "Strategy adds 457 BTC", "confidence": 0.8}


def test_confirmation_needs_an_official_source_or_two_organisations() -> None:
    a = {"name": "The Block", "tier": 2, "at": "2026-11-30T13:00:00+00:00"}
    b = {"name": "CoinDesk", "tier": 1, "at": "2026-11-30T13:04:00+00:00"}
    assert ed.confirmation([a]) == (False, None, "")
    ok, when, how = ed.confirmation([a, b])
    assert ok and when == b["at"] and how.startswith("two organisations")
    assert ed.confirmation([{"name": "SEC", "tier": 0, "at": a["at"]}])[0]
    lead = {"name": "Watcher.Guru", "kind": "benchmark", "tier": 3, "at": a["at"]}
    assert not ed.confirmation([a, lead])[0]  # a benchmark desk is never a source


def test_validate_cleans_the_answer() -> None:
    assert ed.validate({**PUBLISH, "priority": 140, "beat": "sports"})["priority"] == 100
    assert ed.validate({**PUBLISH, "beat": "sports"})["beat"] == "other"
    with pytest.raises(ValueError):
        ed.validate({**PUBLISH, "decision": "maybe"})
    assert channel.validate_output("editor.decide", PUBLISH)["decision"] == "publish"
    with pytest.raises(channel.ChannelError):
        channel.validate_output("editor.decide", {"decision": "x"})


def test_decides_before_confirmation_and_releases_the_moment_it_is_confirmed(db: Session) -> None:
    s = settings()
    story(db, 1, "Michael Saylor's Strategy buys another 457 BTC", "The Block", 2, NOW - timedelta(minutes=10))
    db.commit()
    asyncio.run(ed.tick(db, NOW - timedelta(minutes=9), s))
    d = db.scalar(select(EdDecision))
    assert d.status == "asked" and d.confirmed_at is None
    job = db.get(IntelJob, d.job_id)
    assert job.kind == "editor.decide" and "Independently confirmed: not yet" in job.payload["user"] and job.payload["schema"] == ed.SCHEMA
    answer(db, d, PUBLISH)
    asyncio.run(ed.tick(db, NOW - timedelta(minutes=8), s))
    db.refresh(d)
    assert d.decision == "publish" and d.floor == "wait" and d.would_publish_at is None and "independent confirmation" in d.floor_reason
    story(db, 2, "Strategy buys 457 more bitcoin, Saylor says", "CoinDesk", 1, NOW - timedelta(minutes=2))  # second organisation
    db.commit()
    asyncio.run(ed.tick(db, NOW - timedelta(minutes=1), s))
    db.refresh(d)
    assert d.confirmed_at is not None and d.would_publish_at is not None
    assert (d.would_publish_at - d.confirmed_at) <= timedelta(minutes=5)  # confirmation -> release within the target
    assert len(d.sources) == 2


def test_the_floor_blocks_rumours_sensitive_subjects_and_duplicates_never_judges_interest(db: Session) -> None:
    s = settings()
    st, state = ed._state(db, NOW)
    d = EdDecision(key="story:9", lane="news", title="Binance reportedly plans to delist privacy coins", first_seen=NOW, sources=[], status="new", version=0,
                   facts={}, outcome={}, confirmed_at=NOW)
    assert ed.floor(db, d, NOW, s, state)[0] == "block"
    d.title = "Bitcoin falls under $57,000 for the first time in over 2 years"
    assert ed.floor(db, d, NOW, s, state) == ("release", "confirmed and safe")
    d.confirmed_at = None
    assert ed.floor(db, d, NOW, s, state)[0] == "wait"


def test_a_watcher_guru_story_we_never_saw_becomes_a_lead_held_until_our_sources_confirm(db: Session) -> None:
    s = settings()
    db.add(TbPost(source="WatcherGuru", message_id=16400, text="JUST IN: Ukraine passes bill to legalize Bitcoin and crypto.",
                  headline="Ukraine passes bill to legalize Bitcoin and crypto.", posted_at=NOW - timedelta(minutes=20),
                  features={"subject": "crypto"}, outcome="pending", match={}))
    db.commit()
    asyncio.run(ed.tick(db, NOW, s))
    d = db.scalar(select(EdDecision).where(EdDecision.lane == "lead"))
    assert d is not None and d.confirmed_at is None
    answer(db, d, {**PUBLISH, "beat": "regulation"})
    asyncio.run(ed.tick(db, NOW + timedelta(minutes=1), s))
    db.refresh(d)
    assert d.decision == "publish" and d.floor == "wait" and d.would_publish_at is None


def test_no_model_means_no_decision_and_nothing_released(db: Session) -> None:
    s = settings()
    story(db, 3, "SEC approves spot Solana ETFs", "Reuters", 1, NOW - timedelta(minutes=5))
    db.commit()
    asyncio.run(ed.tick(db, NOW - timedelta(minutes=4), s))
    d = db.scalar(select(EdDecision))
    j = db.get(IntelJob, d.job_id)
    j.status, j.result_by, j.result = "done", "rules", None
    db.commit()
    asyncio.run(ed.tick(db, NOW, s))
    db.refresh(d)
    assert d.status == "no_ai" and d.decision is None and d.would_publish_at is None


def test_labels_from_watcher_guru_and_the_owner_then_lessons_and_the_record(db: Session, client: TestClient) -> None:
    t = NOW - timedelta(hours=8)
    for i in range(3):
        db.add(EdDecision(key=f"story:{100 + i}", lane="news", title=f"Bitcoin crashes under ${59 - i},000", first_seen=t + timedelta(minutes=i), status="decided",
                          version=1, decision="skip", beat="crypto", why="minor", sources=[], facts={}, outcome={}))
        db.add(TbPost(source="WatcherGuru", message_id=500 + i, text=f"JUST IN: Bitcoin crashes under ${59 - i},000", headline=f"Bitcoin crashes under ${59 - i},000",
                      posted_at=t + timedelta(minutes=i + 3), features={"subject": "crypto"}, outcome="seen_not_posted", match={}))
    db.add(EdDecision(key="story:200", lane="news", title="Jim Cramer says it's time to buy", first_seen=t, status="decided", version=1, decision="publish",
                      beat="markets", why="x", sources=[], facts={}, outcome={}, confirmed_at=t, would_publish_at=t + timedelta(minutes=2)))
    db.commit()
    assert ed.label(db, NOW) == 4
    rows = {d.key: d for d in db.scalars(select(EdDecision))}
    assert rows["story:100"].label is True and rows["story:100"].correct is False
    assert "Watcher.Guru posted it (+3 min)" in rows["story:100"].outcome["summary"]
    assert rows["story:200"].label is False and rows["story:200"].correct is False
    got = ed.lessons(db, NOW)
    assert got[0]["kind"] == "missed" and got[0]["beat"] == "crypto" and got[0]["n"] == 3
    out = ed.owner_label(db, rows["story:200"].id, "right", "Cramer moves retail", NOW)
    assert out["label"] is True and out["correct"] is True  # the owner's verdict wins
    r = client.get("/api/terminal/editor")
    assert r.status_code == 200
    v = r.json()
    assert v["counts"]["labelled"] == 4 and v["accuracy"]["owner_overrides"] == 1 and v["speed"]["ai_median_min"] == 2.0
    assert v["authority"]["ready"] is False and "70%" in v["authority"]["criteria"]
    assert client.post(f"/api/terminal/editor/decisions/{rows['story:101'].id}/label", json={"verdict": "wrong"}).status_code == 200
    assert client.post("/api/terminal/editor/decisions/999999/label", json={"verdict": "wrong"}).status_code == 404


def test_cloud_fallback_without_a_key_gives_no_decision(db: Session) -> None:
    from app.intel import router

    s = settings(anthropic_api_key="")
    job = router.enqueue(db, "editor.decide", {"system": ed.SYSTEM, "user": "x", "schema": ed.SCHEMA, "text": "x"}, "slot", key="editor:t:1", settings=s)
    assert job is not None and job.route == "cloud"  # the PC is offline in tests
    out = asyncio.run(router.fallback(db, job, settings=s))
    assert out.result_by == "rules" and out.output is None


def test_the_job_is_registered_and_skipped_while_off(client: TestClient) -> None:
    from app.jobs import build_jobs

    assert "newsdesk.editor" in {s.name for s in build_jobs(client.app.state.runtime)}
    assert client.post("/api/jobs/newsdesk.editor/run").json()["status"] == "skipped"


import pytest as _pytest_reads


@_pytest_reads.fixture(autouse=True)
def _preview_reads_on(monkeypatch):
    """These tests use benchmark-desk posts; production keeps t.me/s reads and their use paused (TELEGRAM_PREVIEW_READS=off, owner 2026-12-03)."""
    from app.terminal import benchmark as _bench

    monkeypatch.setattr(_bench, "reads_on", lambda settings=None: True)
