"""X engagement (owner, 2026-11-30), prepared for the next experiment: genuine comments, discussion questions tied to a finding's facts (no
bait), the follow line on every fourth post only, commenters and returning commenters, the likes-without-replies audit, and drafted replies
that go to the approval queue (never posted by themselves)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.social import x_engagement as xe

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("text,ok", [
    ("@pricechat Upbit listing first usually means Korean volume leads, is that what you saw here?", True),
    ("@pricechat 🔥🔥🔥", False),
    ("@pricechat great post check my pinned for 100x calls", False),
    ("@pricechat you clown nobody cares", False),
    ("@pricechat gm", False),
])
def test_genuine_comments(text: str, ok: bool) -> None:
    assert xe.genuine(text) is ok


def finding(kind: str, key: str, **facts: Any) -> Any:
    return SimpleNamespace(kind=kind, key=key, subject=facts.pop("subject", "ZETA"), headline="ZETA listed by 2 exchanges within 15 hours: Binance, Upbit",
                           body="ZETA was announced by Binance and Upbit within 15 hours.", facts=facts, sources=["exchange announcements"])


def test_questions_are_tied_to_the_facts_and_never_bait() -> None:
    cases = [finding("narrative", "nar:list:ZETA:1", venues=["Binance", "Upbit"], hours=15),
             finding("narrative", "nar:8k:2.02:1", companies=["A", "B", "C"]),
             finding("divergence", "sig:x", assets=[{"asset": "BTC"}, {"asset": "SPX"}]),
             finding("weekly", "weekly:2026-W49", listings=12, delistings=3)]
    for f in cases:
        d = xe.discussion(f)
        assert d and d["angle"] in ("comparison", "contradiction", "unexpected") and d["question"].endswith("?")
        assert not xe.BAIT.search(d["question"])
    assert "Binance and Upbit" in xe.discussion(cases[0])["question"] and "BTC and SPX" in xe.discussion(cases[2])["question"]


def test_variants_only_during_the_test_and_the_follow_line_every_fourth_post() -> None:
    f = finding("narrative", "nar:list:ZETA:1", venues=["Binance", "Upbit"], hours=15)
    assert [v["variant"] for v in xe.variants(f, 1, test=False)] == ["A"]
    v1 = xe.variants(f, 1, test=True)
    assert [v["variant"] for v in v1] == ["A", "B"] and "Follow @pricechat" in v1[0]["text"]
    assert "Follow @pricechat" not in v1[1]["text"] and v1[1]["text"].endswith("?")  # the question replaces the follow request
    assert all("Follow @pricechat" not in v["text"] for n in (2, 3, 4) for v in xe.variants(f, n, test=True))
    assert "Follow @pricechat" in xe.variants(f, 5, test=True)[0]["text"]
    assert all(len(v["text"]) <= 280 for v in v1)


def test_likes_without_replies_audit() -> None:
    p = lambda i, g, likes, replies: {"x_id": str(i), "group": g, "format": "f", "text": f"post {i}",
                                      "at_24h": {"likes": likes, "replies": replies, "impressions": 100}}
    a = xe.likes_without_replies([p(1, "news", 3, 0), p(2, "news", 0, 0), p(3, "original", 2, 1), p(4, "other", 5, 0)])
    assert (a["measured"], a["likes_no_replies"], a["with_replies"]) == (4, 2, 1)
    assert [e["x_id"] for e in a["examples"]] == ["4", "1"]


# --- comments on our posts, commenters, drafts for approval ---------------------------------------------------------------------------


def _setup(db: Session) -> dict[str, Any]:
    from app.models.enums import Platform
    from app.models.social import SocialPost
    from app.models.social_intel import SocialProfile

    me = SocialProfile(platform=Platform.X, external_id="1", username="pricechat", is_self=True)
    ann = SocialProfile(platform=Platform.X, external_id="2", username="ann")
    bob = SocialProfile(platform=Platform.X, external_id="3", username="bob")
    db.add_all([me, ann, bob])
    db.flush()
    own = [SocialPost(platform=Platform.X, external_id=f"9{i}", text=f"ZETA listed by 2 exchanges #{i}", is_own=True, author_profile_id=me.id,
                      posted_at=NOW - timedelta(days=i, hours=2), source_kinds=["own"]) for i in (1, 2)]
    db.add_all(own)
    c = [SocialPost(platform=Platform.X, external_id="c1", text="@pricechat Upbit listing first usually means Korean volume leads, is that what you saw?",
                    author_handle="ann", author_profile_id=ann.id, in_reply_to_external_id="91", conversation_id="91",
                    posted_at=NOW - timedelta(days=1), source_kinds=["mention"]),
         SocialPost(platform=Platform.X, external_id="c2", text="@pricechat interesting, which exchange listed it first this time around?",
                    author_handle="ann", author_profile_id=ann.id, in_reply_to_external_id="92", conversation_id="92",
                    posted_at=NOW - timedelta(days=2), source_kinds=["mention"]),
         SocialPost(platform=Platform.X, external_id="c3", text="@pricechat 🔥", author_handle="bob", author_profile_id=bob.id,
                    in_reply_to_external_id="91", conversation_id="91", posted_at=NOW - timedelta(hours=20), source_kinds=["mention"])]
    db.add_all(c)
    db.commit()
    return {"ann": ann, "bob": bob}


def test_commenters_and_returning_commenters(db: Session) -> None:
    _setup(db)
    st = xe.commenter_stats(db, NOW, 7)
    assert (st["comments"], st["unique_commenters"], st["returning_commenters"], st["genuine_comments"]) == (3, 2, 1, 2)


def test_genuine_comments_get_a_drafted_reply_in_the_approval_queue(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config.settings import get_settings
    from app.intel import channel
    from app.models.intel import IntelJob
    from app.models.social_intel import ApprovalRequest

    _setup(db)
    s = get_settings()
    monkeypatch.setattr(s, "intel_enabled", True)
    monkeypatch.setattr(channel, "pc_online", lambda db, now, settings=None: True)
    first = xe.draft_replies(db, s, NOW)
    assert first["queued"] == 2  # ann's two comments; bob's emoji isn't answered
    jobs = list(db.scalars(select(IntelJob).where(IntelJob.kind == "growth.write")))
    assert all((j.key or "").startswith("xr:") for j in jobs) and "Their comment (@ann)" in jobs[0].payload["user"]
    jobs[0].status, jobs[0].result_by, jobs[0].result = "done", "pc", {"output": {"text": "Upbit announced it 15 hours after Binance this time, per both exchanges' notices."}}
    jobs[1].status, jobs[1].result_by, jobs[1].result = "done", "pc", {"output": {"text": "Follow us for more!"}}  # a follow request: refused
    db.commit()
    second = xe.draft_replies(db, s, NOW)
    assert (second["proposed"], second["refused"]) == (1, 1)
    a = db.scalars(select(ApprovalRequest).where(ApprovalRequest.source_kind == "x_comment")).one()
    assert a.payload["text"].startswith("@ann Upbit announced it") and str(a.status).lower().endswith("pending")
    assert xe.draft_replies(db, s, NOW) == {"queued": 0, "proposed": 0, "refused": 0}  # never twice
