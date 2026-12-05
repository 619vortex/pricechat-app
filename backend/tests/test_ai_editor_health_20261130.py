"""The AI editor's operating health (owner, 2026-11-30): local/cloud switching within the $1/day budget without losing stories, the
reliability clock that starts the 7-day evaluation, the owner alert when no model is available, learning that keeps running, and the
live numbers for the Terminal."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import alerts
from app.config.settings import get_settings
from app.intel import channel
from app.models.benchmark import EdDecision
from app.models.intel import IntelJob
from app.models.newsdesk import NdStory
from app.terminal import edhealth
from app.terminal import editor as ed

UTC = timezone.utc
NOW = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)


def settings(**kw):
    return get_settings().model_copy(update={"intel_enabled": True, "terminal_editor": "shadow", **kw})


def test_clock_starts_after_an_hour_of_reliable_operation_and_restarts_after_a_long_outage() -> None:
    st: dict = {}
    edhealth.track(st, NOW, True, "")
    assert edhealth.eval_days(st, NOW) == 0.0 and st["reliability"]["eval_started_at"] is None if "eval_started_at" in st["reliability"] else True
    edhealth.track(st, NOW + timedelta(minutes=61), True, "")
    assert st["reliability"]["eval_started_at"] == NOW.isoformat()
    edhealth.track(st, NOW + timedelta(hours=3), False, "no model available")
    edhealth.track(st, NOW + timedelta(hours=3, minutes=30), True, "")  # 30 min outage: recorded, clock kept
    assert st["reliability"]["eval_started_at"] == NOW.isoformat() and st["reliability"]["outages"][-1]["min"] == 30
    edhealth.track(st, NOW + timedelta(hours=5), False, "no model available")
    edhealth.track(st, NOW + timedelta(hours=6, minutes=1), False, "no model available")
    assert st["reliability"]["eval_started_at"] is None and "for over 60 min" in st["reliability"]["resets"][-1]["why"]
    edhealth.track(st, NOW + timedelta(hours=7), True, "")
    edhealth.track(st, NOW + timedelta(hours=8, minutes=1), True, "")
    assert st["reliability"]["eval_started_at"] == (NOW + timedelta(hours=7)).isoformat()


def test_jobs_waiting_for_a_sleeping_pc_move_to_the_cloud_within_the_budget(db: Session) -> None:
    s = settings(anthropic_api_key=SecretStr(""))
    for i, t in enumerate(["Fed holds rates at 4.25%", "Tesla recalls 2 million cars", "Gold tops $4,000 an ounce"]):
        db.add(NdStory(link=f"https://e/{i}", title=t, source="Reuters", tier=1, created_at=NOW - timedelta(minutes=5)))
    db.commit()
    asyncio.run(ed.tick(db, NOW - timedelta(minutes=4), s))  # no model at all: they wait for the PC
    jobs = list(db.scalars(select(IntelJob).where(IntelJob.kind == ed.KIND)))
    assert {j.route for j in jobs} == {"pc"} and {j.priority for j in jobs} == {"bulk"}
    s2 = settings(anthropic_api_key=SecretStr(""), terminal_editor_api_key=SecretStr("k"))  # the owner adds the key
    out = asyncio.run(ed.tick(db, NOW, s2))
    assert out["to_cloud"] == 3
    for j in db.scalars(select(IntelJob).where(IntelJob.kind == ed.KIND)):
        db.refresh(j)
        assert j.route == "cloud" and j.priority == "slot"
    # budget used up: nothing more moves
    db.add(IntelJob(kind=ed.KIND, priority="slot", route="cloud", status="done", result_by="cloud", result={"cost_usd": 1.0}, payload={},
                    attempts=1, max_attempts=2, finished_at=NOW, shadow=False))
    db.commit()
    av = ed.availability(db, NOW, s2)
    assert av["cloud"] is False and av["cloud_key"] is True
    assert edhealth.reroute(db, NOW, s2, {"pc": False, "cloud": True}) == 0


def test_no_model_alert_once_then_recovery(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[str] = []

    async def fake(db_, key, text, **kw):
        sent.append(key)
        if kw.get("open_") is not None:
            row = db_.get(alerts.OwnerAlert, key) or alerts.OwnerAlert(key=key)
            row.open = kw["open_"]
            db_.add(row)
            db_.commit()
        return True
    monkeypatch.setattr(alerts, "notify_owner", fake)
    s = settings(anthropic_api_key=SecretStr(""))
    asyncio.run(ed.tick(db, NOW, s))
    asyncio.run(ed.tick(db, NOW + timedelta(minutes=11), s))
    asyncio.run(ed.tick(db, NOW + timedelta(minutes=12), s))
    assert sent == [edhealth.ALERT_KEY]  # once
    monkeypatch.setattr(channel, "pc_online", lambda *a, **k: True)
    asyncio.run(ed.tick(db, NOW + timedelta(minutes=13), s))
    assert sent == [edhealth.ALERT_KEY, f"{edhealth.ALERT_KEY}:recovered"]


def test_learning_keeps_running_when_a_stage_fails(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    s = settings()
    calls = []
    monkeypatch.setattr(ed, "cluster", lambda *a: (_ for _ in ()).throw(RuntimeError("feed table locked")))
    monkeypatch.setattr(ed, "label", lambda *a: calls.append("label") or 0)
    out = asyncio.run(ed.tick(db, NOW, s))
    assert calls == ["label"] and out["stories"] == {}
    _, state = ed._state(db, NOW)
    assert "feed table locked" in state["errors"]["stories"]["error"]


def test_live_view_shows_availability_usage_costs_and_the_evaluation(db: Session) -> None:
    s = settings(anthropic_api_key=SecretStr(""))
    d = EdDecision(key="story:1", lane="news", title="x", first_seen=NOW - timedelta(minutes=30), sources=[], status="no_ai", version=1, facts={}, outcome={})
    db.add(d)
    db.add(IntelJob(kind=ed.KIND, priority="slot", route="pc", status="done", result_by="pc", result={}, payload={}, attempts=1, max_attempts=2,
                    finished_at=NOW - timedelta(minutes=10), latency_ms=4200, shadow=False))
    db.commit()
    v = ed.live(db, NOW, s)
    assert v["availability"] == {"pc": False, "cloud": False, "cloud_key": False, "alert_open": False}
    assert v["usage"]["today"]["pc"] == 1 and v["usage"]["last_hour"]["seconds_pc"] == 4.2
    assert v["usage"]["pending"]["to_retry"] == 1 and v["usage"]["pending"]["oldest_min"] == 30
    assert v["usage"]["cost"]["cap_usd"] == 1.0 and v["usage"]["cost"]["spent_usd"] == 0
    assert v["evaluation"]["reliable_for_min"] == 60 and v["shadow_days"] == 0.0


def test_a_busy_pc_counts_as_available(db: Session) -> None:
    import hashlib

    from app.models.intel import IntelWorker

    token = hashlib.sha256(b"pci_test").hexdigest()
    s = settings(intel_worker_token_sha256=token, anthropic_api_key=SecretStr(""))
    db.add(IntelWorker(name="pc", token_hash=token, enabled=True, last_seen_at=NOW - timedelta(seconds=20), info={"models": ["qwen3.8:27b"], "busy": True}))
    db.commit()
    assert channel.pc_online(db, NOW, s) is False  # the router doesn't offer a busy PC a new job
    assert ed.availability(db, NOW, s)["pc"] is True  # but it is there: no outage, no alert
    db.scalar(select(IntelWorker)).last_seen_at = NOW - timedelta(minutes=5)
    db.commit()
    assert ed.availability(db, NOW, s)["pc"] is False


def test_the_pc_takes_editor_decisions_before_older_background_work(db: Session) -> None:
    import hashlib

    from app.models.intel import IntelWorker

    token = hashlib.sha256(b"pci_t2").hexdigest()
    s = settings(intel_worker_token_sha256=token)
    w = IntelWorker(name="pc", token_hash=token, enabled=True, last_seen_at=NOW, info={"models": ["qwen3.8:27b"]})
    db.add(w)
    old = IntelJob(kind="intel.analyze", priority="bulk", route="pc", status="queued", payload={"title": "x"}, attempts=0, max_attempts=2,
                   expires_at=NOW + timedelta(hours=6), shadow=False)
    db.add(old)
    db.flush()
    mine = IntelJob(kind=ed.KIND, priority="bulk", route="pc", status="queued", payload={"system": "s", "user": "u", "schema": {}, "text": "t"},
                    attempts=0, max_attempts=2, expires_at=NOW + timedelta(hours=6), shadow=False)
    db.add(mine)
    db.commit()
    assert channel.claim(db, w, 1, NOW, s)[0]["id"] == mine.id
