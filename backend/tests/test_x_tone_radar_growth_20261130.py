"""2026-11-30: no insulting replies from the brand account (action guard), Community Radar's embeddings on the PC worker after every other job,
and the daily X follower-acquisition numbers."""

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.social import tone


@pytest.mark.parametrize("text,bad", [
    ("@x Kyle is amazing guy, stay away from grifters such as @y", True),
    ("@x A grifter talking to a clown", True),
    ("@x Unfollow this loser for ur own sakes", True),
    ("@x CZ scammed you like the rest", True),
    ("@x Bitcoin's 30-day realised volatility is at its lowest since March, per Hyperliquid data", False),
    ("@x Funding on ETH perps flipped negative 4 days in a row", False),
])
def test_tone(text: str, bad: bool) -> None:
    assert bool(tone.problem(text)) is bad


def test_the_guard_refuses_an_insulting_reply_but_not_a_news_post(db: Session) -> None:
    from app.models.enums import Platform, SocialAction
    from app.services.agent_service import get_agent_config
    from app.social.guard import ActionRequest, SocialActionGuard

    from tests.test_newsdesk_corrections_20261121 import go_live

    go_live(db)  # X connected, writes allowed: the guard gets as far as the wording
    g = SocialActionGuard(db, get_agent_config(db).id)
    reply = g.evaluate(ActionRequest(Platform.X, SocialAction.REPLY, target_external_id="1", text="@x you grifter"), audit=False)
    assert not reply.allowed and "confrontational" in (reply.reason or "")
    tone_checks = [c for c in reply.checks if c.get("check") == "tone"]
    assert tone_checks and tone_checks[0]["passed"] is False
    post = g.evaluate(ActionRequest(Platform.X, SocialAction.POST, text="SEC charges three in $40M crypto scam"), audit=False)
    assert "confrontational" not in (post.reason or "")


def test_community_embeddings_wait_for_the_pc_and_come_last(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy import select

    from app.community import pc_embedder
    from app.config.settings import get_settings
    from app.intel import channel
    from app.models.intel import IntelJob

    s = get_settings()
    monkeypatch.setattr(s, "intel_enabled", True)
    monkeypatch.setattr(channel, "pc_online", lambda db, now, settings=None: True)
    emb = pc_embedder.PcQueueEmbedder(db, s)
    with pytest.raises(pc_embedder.PcEmbeddingsPending):
        asyncio.run(emb.embed(["when airdrop?", "is hyperliquid down?"]))
    jobs = list(db.scalars(select(IntelJob).where(IntelJob.kind == "intel.embed")))
    assert len(jobs) == 2 and all((j.key or "").startswith("cm:") and j.priority == "bulk" for j in jobs)
    with pytest.raises(pc_embedder.PcEmbeddingsPending):  # still waiting: nothing queued twice
        asyncio.run(emb.embed(["when airdrop?", "is hyperliquid down?"]))
    assert len(list(db.scalars(select(IntelJob).where(IntelJob.kind == "intel.embed")))) == 2
    dim = int(s.intel_embed_dim)
    for j in jobs:
        j.status, j.result_by, j.result = "done", "pc", {"output": [0.1] * dim}
    db.commit()
    vecs = asyncio.run(emb.embed(["when airdrop?", "is hyperliquid down?"]))
    assert len(vecs) == 2 and len(vecs[0]) == dim


def test_the_claim_order_puts_community_after_the_editor(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config.settings import get_settings
    from app.intel import channel
    from app.models.intel import IntelJob, IntelWorker

    s = get_settings()
    monkeypatch.setattr(s, "intel_enabled", True)
    now = datetime.now(timezone.utc)
    cm = IntelJob(kind="intel.embed", priority="bulk", route="pc", key="cm:abc", status="queued", payload={"text": "a"}, attempts=0, max_attempts=2,
                  expires_at=now + timedelta(hours=6))
    ed = IntelJob(kind="intel.embed", priority="bulk", route="pc", key="edvec:1", status="queued", payload={"text": "b"}, attempts=0, max_attempts=2,
                  expires_at=now + timedelta(hours=6))
    db.add_all([cm, ed])  # the community job is older, but still goes last
    w = IntelWorker(name="pc", token_hash="x", enabled=True, last_seen_at=now)
    db.add(w)
    db.commit()
    monkeypatch.setattr(channel, "fresh", lambda w, now: True)
    got = channel.claim(db, w, 2, now, s)
    assert [g["id"] for g in got] == [ed.id, cm.id]


def test_daily_x_growth_message(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.growth import performance
    from app.social import x_conversion

    now = datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)
    p = lambda h, g, imp, pv, rp: {"x_id": str(h), "group": g, "format": "f", "published_at": (now - timedelta(hours=h)).isoformat(), "text": "t",
                                    "at_24h": {"impressions": imp, "profile_visits": pv, "reposts": rp, "likes": 2}, "followers_est": None}
    posts = [p(30, "news", 100, 1, 0), p(40, "original", 900, 9, 3), p(24 * 5, "news", 50, 0, 0)]
    monkeypatch.setattr(performance, "report", lambda db, days=8, now=None, include_posts=False: {"posts": posts})
    monkeypatch.setattr(performance, "_followers", lambda db, since: [(now - timedelta(days=7, hours=1), 60), (now - timedelta(days=1, hours=1), 63),
                                                                      (now - timedelta(hours=1), 66)])
    d = x_conversion.daily_summary(None, now)  # type: ignore[arg-type]
    assert (d["followers"], d["change_1d"], d["change_7d"]) == (66, 3, 6)
    w = d["last_7d"]
    assert (w["impressions"], w["profile_visits"], w["reposts"], w["profile_visits_per_1k"], w["follows_per_100_visits"]) == (1050, 10, 3, 9.52, 60.0)
    msg = x_conversion.daily_message(d)
    assert "66 followers (+3 today, +6 this week)" in msg and "10 profile visits, 3 reposts" in msg and "follows per 100 visits" in msg
