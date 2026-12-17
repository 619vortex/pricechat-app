"""One event, one post; a new event or a new cause may go out (owner, 2026-12-08): "Do not restore the rigid six-hour asset restriction. A
significant price movement and a genuinely new explanation of its cause can both be published. Prevent repetitive coverage of the same event
instead." The check is the publish gate's one repeat guard (app/newsdesk/gate.repeat_problem); the market lane's alerts are Telegram only,
so on X the news story is the first post about the move. No test reaches a real service."""

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.models.newsdesk import NdEvent, NdPost, NdTelegramPost
from app.newsdesk import gate
from app.newsdesk import marketlane as ml

NOW = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
CHANNEL = "@Pricechatupdates"
BTC = ml.INSTRUMENTS["BTC"]


def _lane_alert(db: Session, title: str, at: datetime, pct: float = -5.1, price: float = 59400.0) -> NdEvent:
    """What the market lane leaves after a delivered alert: its event (status "lane") and its channel post."""
    ev = NdEvent(key=f"lane:BTC:1h:down:{at:%H%M}", kind="market", title=title, headline=title, summary=title, topic="lane", category="crypto",
                 evidence="two readings", sources=[{"name": "Hyperliquid", "url": "https://app.hyperliquid.xyz/"}],
                 facts={"lane": True, "major": True, "assets": ["BTC"], "moves": [{"asset": "BTC", "coin": "BTC", "window": "1h", "pct": pct, "price": price}]},
                 status="lane", first_seen=at, released_at=at, tg_status="delivered", x_status="tg_only")
    db.add(ev)
    db.flush()
    db.add(NdTelegramPost(story_link=f"lane:{ev.id}", title=title, headline=title, text=title, source="Hyperliquid", sources=[], fingerprint=f"lane:{ev.key}",
                          status="delivered", writer="market-lane", message_id=500 + ev.id, chat=CHANNEL, delivered_at=at, created_at=at, updated_at=at))
    db.commit()
    return ev


def _news(db: Session, key: str, title: str, at: datetime, **kw: Any) -> NdEvent:
    """A released News Desk story about the move, waiting for each platform."""
    ev = NdEvent(key=key, kind="news", title=title, headline=title, summary=kw.pop("summary", ""), topic=kw.pop("topic", "move"), category="crypto",
                 evidence="two outlets", sources=[{"name": "CoinDesk", "url": f"https://coindesk.test/{key}"}], facts={}, status="released",
                 released_at=at, first_seen=at, tg_status="pending", x_status="pending", **kw)
    db.add(ev)
    db.commit()
    return ev


def _delivered(db: Session, ev: NdEvent, at: datetime, platform: str) -> None:
    """The story went out on `platform` (Telegram's channel post or X's published post)."""
    if platform == "telegram":
        ev.tg_status = "delivered"
        db.add(NdTelegramPost(story_link=f"event:{ev.id}", title=ev.title, headline=ev.headline, text=ev.title, source="CoinDesk", sources=[],
                              fingerprint=f"event:{ev.id}", status="delivered", writer="model", message_id=700 + ev.id, chat=CHANNEL, delivered_at=at,
                              created_at=at, updated_at=at))
    else:
        ev.x_status = "published"
        db.add(NdPost(key=f"event:{ev.id}", kind="news", category="crypto", status="published", text=ev.title, facts={"title": ev.title, "event_id": ev.id},
                      published_at=at, created_at=at, updated_at=at))
    db.commit()


RESTATED = ["Bitcoin falls 5% in an hour", "Bitcoin drops below $60,000"]
CAUSES = ["Bitcoin falls as US spot ETFs record $1bn outflows", "Bitcoin slides after Mt. Gox wallet moves 10,000 BTC"]


# a. the lane told the move; a news story that only restates it is the same event


@pytest.mark.parametrize("title", RESTATED)
def test_a_news_story_restating_the_lanes_move_is_a_repeat_on_telegram(db: Session, title: str) -> None:
    _lane_alert(db, "Bitcoin falls 5% in an hour", NOW)
    ev = _news(db, "restate", title, NOW + timedelta(minutes=30))
    assert gate.repeat_problem(db, ev, NOW + timedelta(minutes=30), "telegram") != ""


# b + e. a genuinely new explanation of the move's cause may go out, ten minutes after the alert: no per-asset time cooldown on news


@pytest.mark.usefixtures("newsworthy_shadow")  # the fixture headline states no consequence; this test is not about the audience gate
@pytest.mark.parametrize("title", CAUSES)
@pytest.mark.parametrize("platform", ["telegram", "x"])
def test_the_cause_of_the_lanes_move_may_go_out_ten_minutes_later(db: Session, title: str, platform: str) -> None:
    _lane_alert(db, "Bitcoin falls 5% in an hour", NOW)
    ev = _news(db, "cause", title, NOW + timedelta(minutes=10))
    assert gate.repeat_problem(db, ev, NOW + timedelta(minutes=10), platform) == ""


@pytest.mark.parametrize("platform", ["telegram", "x"])
def test_the_cause_after_a_lane_headline_naming_the_selloff(db: Session, platform: str) -> None:
    # the lane's own headlines say "as crypto sells off" (app/newsdesk/headlines.group): that describes the move, it is no cause
    _lane_alert(db, "Bitcoin falls below $60,000 as crypto sells off", NOW)
    ev = _news(db, "cause", CAUSES[0], NOW + timedelta(minutes=10))
    assert gate.repeat_problem(db, ev, NOW + timedelta(minutes=10), platform) == ""


# c. the same cause reworded, with nothing new, is the same event


@pytest.mark.parametrize("platform", ["telegram", "x"])
def test_the_same_cause_reworded_is_a_repeat(db: Session, platform: str) -> None:
    _lane_alert(db, "Bitcoin falls 5% in an hour", NOW)
    first = _news(db, "cause-1", CAUSES[0], NOW + timedelta(minutes=10))
    assert gate.repeat_problem(db, first, NOW + timedelta(minutes=10), platform) == ""
    _delivered(db, first, NOW + timedelta(minutes=12), platform)
    again = _news(db, "cause-2", "Bitcoin slides after spot bitcoin ETFs see $1 billion in outflows", NOW + timedelta(minutes=50))
    assert gate.repeat_problem(db, again, NOW + timedelta(minutes=50), platform) != ""


# d. a second, separate move of the same asset hours later is a new event: the lane may alert again


def _mv(pct: float, price: float, window: str = "1h", line: float = 2.5) -> ml.Move:
    return ml.Move(BTC, window, pct, price, price / (1 + pct / 100), NOW, line, None, major=abs(pct) / line >= ml.MAJOR_MULTIPLE)


def _state_after_alert(at: datetime, pct: float, price: float) -> dict[str, Any]:
    t = at.timestamp()
    return {"live_since": 0, "last": {"BTC": {"at": t, "pct": pct, "window": "1h", "price": price}}, "posted": {"BTC": [t]},
            "class_last": {"crypto": {"at": t, "up": pct > 0, "major": True, "assets": ["BTC"]}}}


@pytest.mark.parametrize("pct,price", [(-8.0, 54600.0), (6.0, 63000.0)])  # a further leg down, a rebound
def test_a_new_move_hours_later_may_be_alerted_again(pct: float, price: float) -> None:
    state = _state_after_alert(NOW - timedelta(hours=3), -5.1, 59400.0)
    keep, drop = ml.screen(state, [_mv(pct, price)], NOW)
    assert [m.pct for m in keep] == [pct] and drop == []


def test_the_same_move_restated_hours_later_is_not_alerted_again() -> None:
    state = _state_after_alert(NOW - timedelta(hours=3), -5.1, 59400.0)
    keep, drop = ml.screen(state, [_mv(-5.3, 59200.0)], NOW)
    assert keep == [] and len(drop) == 1


@pytest.mark.usefixtures("newsworthy_shadow")  # the fixture headline states no consequence; this test is not about the audience gate
def test_a_news_story_about_a_new_leg_hours_later_is_not_held_by_the_first_alert(db: Session) -> None:
    _lane_alert(db, "Bitcoin falls 5% in an hour", NOW - timedelta(hours=3))
    ev = _news(db, "rebound", "Bitcoin rebounds 6% as short sellers are squeezed", NOW)
    assert gate.repeat_problem(db, ev, NOW, "telegram") == ""
