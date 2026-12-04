"""Owner, 2026-12-04: "Routine market alerts are limited to three per day. All market publishing routes respect the same budget. Market
alerts never replace news." The News Desk's own market posts use the market lane's budget (marketlane.desk_budget / count_desk)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.newsdesk import NdEvent, NdSettings
from app.newsdesk import events, marketlane as ml, tgformat
from app.config.settings import get_settings

NOW = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)


def _move(db: Session, key: str) -> NdEvent:
    ev = NdEvent(key=key, kind="market", title="Bitcoin falls 4% in 4 hours", headline="BITCOIN FALLS 4% IN 4 HOURS", summary="", topic="crypto",
                 evidence="exchange data", category="crypto", virality=80, parts={}, status="candidate", first_seen=NOW - timedelta(minutes=5),
                 expires_at=NOW + timedelta(hours=2), facts={"symbol": "BTC", "assets": ["BTC"], "published_at": NOW.isoformat()})
    db.add(ev)
    db.commit()
    return ev


def _unpause(db: Session) -> None:
    s = db.get(NdSettings, 1) or NdSettings(id=1, state={})
    s.state = {**(s.state or {}), "market_pause": False}
    db.merge(s)
    db.commit()


def test_routine_alerts_are_three_a_day() -> None:
    assert ml.ROUTINE_PER_DAY == 3
    state = {"lane_posts": [[(NOW - timedelta(hours=h)).timestamp(), False] for h in (3, 6, 9)]}
    assert "3 routine market alerts" in ml._budget(state, NOW, major=False)


def test_a_desk_market_post_is_held_once_the_lane_spent_the_budget(db: Session) -> None:
    _unpause(db)
    row = ml.state_row(db)
    row.state = {"lane_posts": [[(NOW - timedelta(hours=h)).timestamp(), False] for h in (3, 6, 9)], "last_post_at": (NOW - timedelta(hours=3)).timestamp()}
    db.commit()
    ev = _move(db, "m1")
    assert "3 routine market alerts" in events._market_budget(db, ev, NOW)
    assert events.release(db, NOW, events.policy({})) is None


def test_a_released_desk_market_post_uses_the_lane_budget(db: Session) -> None:
    ml.state_row(db).state = {"lane_posts": []}
    db.commit()
    ml.count_desk(db, NOW, major=False)
    db.commit()
    assert len(ml.state_row(db).state["lane_posts"]) == 1


def test_market_first_stays_off_while_market_alerts_are_live() -> None:
    s = get_settings()
    assert tgformat.mode(s) == "off" or s.terminal_market_first == tgformat.mode(s)  # the news caption mode reads only TERMINAL_MARKET_FIRST
    assert ml.mode(type("S", (), {"terminal_market_alerts": "live", "terminal_market_first": "off"})()) == "live"
    assert tgformat.mode(type("S", (), {"terminal_market_alerts": "live", "terminal_market_first": "off"})()) == "off"
