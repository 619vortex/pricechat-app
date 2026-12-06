"""Owner, 2026-12-04 (recovery phase 2): "Stop making important news wait four hours. Publish significant verified stories when they happen.
Use flexible pacing for ordinary news rather than rigid slots." (app/newsdesk/events: FLOW, _release_flow)"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app.newsdesk import events
from tests.test_newsdesk_editorial import SLOT
from tests.test_newsdesk_hardblock import _desk, _news  # noqa: F401 - the fixture

OUTLETS = ["CNBC", "Bloomberg", "New York Times"]
BETWEEN = SLOT + timedelta(hours=2, minutes=10)  # 06:10 Dubai: no slot for almost two hours


def _two(db: Session, now) -> tuple:
    a = _news(db, "a", "Saudi Aramco cuts oil exports after pipeline attack", 70, OUTLETS, age_min=120, now=now)
    b = _news(db, "b", "Russia and Ukraine sign ceasefire agreement in Abu Dhabi", 75, OUTLETS, age_min=120, now=now)
    return a, b


@pytest.mark.flow
def test_production_paces_news_flexibly() -> None:
    assert events.FLOW is True and events.sched(events.policy({})) == "flow"


@pytest.mark.flow
def test_a_verified_story_goes_between_the_old_slots(db: Session) -> None:
    _two(db, BETWEEN)
    first = events.release(db, BETWEEN, events.policy({}))
    assert first is not None and first.status == events.RELEASED


@pytest.mark.flow
def test_the_next_story_waits_for_its_spacing_then_goes(db: Session) -> None:
    _two(db, BETWEEN)
    first = events.release(db, BETWEEN, events.policy({}))
    db.commit()
    assert first is not None
    assert events.release(db, BETWEEN + timedelta(minutes=10), events.policy({})) is None  # spacing after the last post
    second = events.release(db, BETWEEN + timedelta(minutes=110), events.policy({}))
    assert second is not None and second.id != first.id


def test_the_six_slot_plan_still_waits_for_its_slot(db: Session) -> None:
    _two(db, BETWEEN)
    assert events.release(db, BETWEEN, events.policy({})) is None  # FLOW off (conftest): the 08:00 Dubai slot
