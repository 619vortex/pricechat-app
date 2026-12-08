"""Editorial intelligence (owner, 2026-11-19): one-click story feedback,
persistent story memory across lanes with X Intelligence leads, normalized post performance, photo gaps and the optional second look."""
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.newsdesk import NdEvent, NdPost, NdStoryline
from app.models.trending import TtTopic
from app.newsdesk import feedback, memory, newsworthy, performance, validation


def event(db: Session, title: str, **kw: Any) -> NdEvent:
    e = NdEvent(key=f"story:{title[:60]}:{kw.get('status', 'candidate')}", kind="news", title=title, headline=title, summary=kw.pop("summary", ""),
                evidence=kw.pop("evidence", "two outlets"), sources=kw.pop("sources", [{"name": "Reuters", "url": "https://r"}, {"name": "AP", "url": "https://a"}]),
                first_seen=utcnow(), **kw)
    db.add(e)
    db.commit()
    return e


def boom(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"no paid call may be made while the second look is off: {request.url}")


# ------------------------------------------------------------------------------------------------------------------ feedback
def test_one_click_feedback_is_stored_against_the_real_decision(db: Session) -> None:
    out = event(db, "Saudi-led coalition intercepts Houthi missiles targeting Riyadh", status="released", tg_status="delivered",
                facts={"visual": {"kind": "photo", "library": "riyadh", "credit_line": "Photo: X"}})
    skipped = event(db, "Archaeologists unearth 2,000-year-old Roman gold coin hoard")
    validation.record_candidate(db, skipped, newsworthy.shadow(skipped.title, "", outlets=2, evidence="two outlets"))
    db.commit()
    assert feedback.give(db, f"event:{out.id}", "boring")["verdicts"] == ["boring"]
    assert feedback.give(db, f"event:{out.id}", "great")["verdicts"] == ["great"]  # great and boring exclude each other
    assert feedback.give(db, f"event:{out.id}", "wrong_image")["verdicts"] == ["great", "wrong_image"]
    assert feedback.give(db, f"event:{out.id}", "wrong_image")["verdicts"] == ["great"]  # a second click removes it
    with pytest.raises(feedback.FeedbackError, match="published"):
        feedback.give(db, f"event:{out.id}", "missed")
    with pytest.raises(feedback.FeedbackError, match="picture"):
        feedback.give(db, f"event:{skipped.id}", "wrong_image")
    feedback.give(db, f"event:{skipped.id}", "missed")
    s = feedback.summary(db)
    assert s["counts"] == {"great": 1, "boring": 0, "wrong_image": 0, "missed": 1}
    missed = next(r for r in s["rows"] if r["verdict"] == "missed")
    assert missed["gate"] == "REJECT" and missed["published"] is False


# ------------------------------------------------------------------------------------------------------------------ story memory
def test_story_memory_spans_lanes_and_knows_what_is_new(db: Session) -> None:
    t0 = utcnow() - timedelta(days=9)  # older than the 7-day posting history the repeat gate reads
    memory.remember(db, "telegram", "501", "Hackers drain $400M from Bybit exchange", "", t0)
    memory.remember(db, "x-newsdesk", "190", "Hackers drain $400M from Bybit exchange", "", t0 + timedelta(minutes=20))
    db.commit()
    assert len(list(db.scalars(select(NdStoryline)))) == 1
    same = memory.followup(db, "Bybit confirms hackers drained $400M from its hot wallet")
    assert same["verdict"] == "follow-up with nothing substantially new" and same["told_on"] == ["telegram", "x-newsdesk"]
    more = memory.followup(db, "Bybit hack losses rise to $1.5B")
    assert more["verdict"] == "follow-up with new information" and "1,500M" in more["new"]
    assert memory.followup(db, "Nvidia beats earnings estimates")["verdict"] == "new story"
    assert memory.disagrees(same, "PUBLISH").startswith("story memory") and memory.ENFORCE is False


def test_x_leads_are_told_apart_from_verified_facts(db: Session) -> None:
    now = utcnow()
    t = TtTopic(key="k1", title="Explosion reported at Rotterdam port terminal", category="world", first_seen=now, last_seen=now,
                sources=[{"source": "x_accounts", "outlet": "osint_watch", "title": "Explosion at Rotterdam port", "at": (now - timedelta(minutes=50)).isoformat()},
                         {"source": "news", "outlet": "Reuters", "reliable": True, "title": "Explosion reported at Rotterdam port terminal", "at": (now - timedelta(minutes=12)).isoformat()}])
    lead_only = TtTopic(key="k2", title="Unconfirmed: power cut across Lisbon metro", category="world", first_seen=now, last_seen=now,
                        sources=[{"source": "x_accounts", "outlet": "pt_alerts", "title": "Power cut across Lisbon metro", "at": now.isoformat()}])
    db.add_all([t, lead_only])
    db.commit()
    assert memory.watch_leads(db, [t, lead_only], now) == 2
    s = memory.summary(db)
    assert s["leads"] == {**s["leads"], "seen": 2, "confirmed": 1, "unconfirmed": 1, "median_lead_minutes": 38}
    assert {"account": "@osint_watch", "leads": 1, "confirmed": 1} in s["leads"]["accounts"]


# ------------------------------------------------------------------------------------------------------------------ performance
def test_performance_is_normalized_and_bait_is_never_a_lesson(db: Session) -> None:
    now = utcnow()
    for i, (imp, likes, topic, text) in enumerate([(4000, 80, "macro", "Fed cuts rates by 50 bp"), (1000, 10, "macro", "UK inflation 3.1%"),
                                                   (1500, 12, "macro", "ECB holds rates"), (9000, 400, "hack", "YOU WON'T BELIEVE this hack!!")]):
        db.add(NdPost(kind="news", category=topic, text=text, key=f"p{i}", status="published", published_at=now - timedelta(hours=10), x_id=str(100 + i),
                      facts={"topic": topic}, metrics={"impression_count": imp, "like_count": likes, "read_at": now.isoformat()}))
    db.add(NdPost(kind="news", category="macro", text="no metrics yet", key="p9", status="published", published_at=now, metrics={}))
    db.commit()
    m = performance.measure(db, now)
    assert m["measured"] == 4 and m["excluded_bait_or_boring"] == 1 and "not measurable" in m["telegram"]
    best = m["best"][0]
    assert best["bait"] is True and best["lesson"] is False  # it did best, and it teaches nothing
    assert [(g["topic"], g["posts"]) for g in m["by_topic"]] == [("macro", 3)]  # the bait post's topic teaches nothing
    fed = next(r for r in m["best"] if r["text"].startswith("Fed"))
    assert fed["engagement"] > 1 and fed["reach"] > 1  # above the typical post on both counts


# ------------------------------------------------------------------------------------------------------------------ photography
def test_photo_gaps_name_the_subjects_the_library_lacks() -> None:
    assert validation.photo_subject("Trump tells Xi the US and China will sign a trade deal")["library"] in ("trump_xi", "trump", "xi")
    gap = validation.photo_subject("Equinor shuts Johan Sverdrup field after power failure")
    assert gap["library"] == "" and gap["gap"]


async def test_the_second_look_does_nothing_while_vision_is_off(db: Session) -> None:
    assert await validation.second_look(db, "telegram", "1", b"jpeg", "Gold falls 3%", {"kind": "photo", "library": "gold"},
                                        transport=httpx.MockTransport(boom)) is None


# ------------------------------------------------------------------------------------------------------------------ the Terminal
def test_terminal_feedback_insight_and_the_validation_page(client: Any, db: Session) -> None:
    e = event(db, "Archaeologists unearth 2,000-year-old Roman gold coin hoard")
    r = client.post("/api/terminal/feedback", json={"target": f"event:{e.id}", "verdict": "missed"})
    assert r.status_code == 200 and r.json()["verdicts"] == ["missed"]
    assert client.post("/api/terminal/feedback", json={"target": f"event:{e.id}", "verdict": "wrong_image"}).status_code == 409
    assert client.post("/api/terminal/feedback", json={"target": "nope", "verdict": "great"}).status_code == 422
    i = client.get(f"/api/terminal/insight?target=event:{e.id}").json()
    assert i["feedback"] == ["missed"] and i["published"] is False and "chief" not in i
    v = client.get("/api/terminal/validation").json()
    assert "chief" not in v and v["feedback"]["counts"]["missed"] == 1 and "leads" in v["memory"] and "telegram" in v["performance"]
    assert v["vision"] == "off" and "photo_gaps" in v
