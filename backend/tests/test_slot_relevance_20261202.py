"""2026-12-02: the 00:00, 04:00 and 08:00 Dubai slots went to a ground stop (#1565), a Kyiv strike (#1539) and a migrant boat (#1582) that the
relevance rules then refused ("no market link"): the channel was silent for 16 hours. A story neither platform may carry never takes a slot."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.newsdesk import events, tgformat
from tests.test_newsdesk_editorial import SLOT
from tests.test_newsdesk_hardblock import _desk, _news  # noqa: F401 - the fixture

KYIV = "Russian day-time missile strikes on Kyiv kill at least five"
CEASEFIRE = "Russia and Ukraine sign ceasefire agreement in Abu Dhabi"
OIL = "Russia and Ukraine sign ceasefire agreement as oil prices fall"
GOSSIP = "Gunman kills five at Texas shopping mall"  # 2026-12-03: news the channel's scope leaves out (crime with no wider consequence)
NOW = SLOT + timedelta(minutes=1)
OUT = ["CNBC", "Bloomberg", "New York Times"]


@pytest.fixture
def rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "terminal_tg_news_rules", "live")
    monkeypatch.setattr(get_settings(), "terminal_x_news_rules", "live")


@pytest.mark.usefixtures("newsworthy_shadow")  # the fixture headline states no consequence; this test is not about the audience gate
def test_the_slot_goes_to_the_story_both_platforms_can_carry(db: Session, rules: None) -> None:
    bad = _news(db, "bad", GOSSIP, 80, OUT)
    good = _news(db, "good", "Saudi Aramco cuts oil exports after pipeline attack", 45, OUT)
    got = events.release(db, NOW, events.policy({}))
    assert got is not None and got.id == good.id
    assert bad.status == "candidate" and "outside the channel's news scope" in bad.why


def test_a_refused_story_alone_leaves_the_slot_open(db: Session, rules: None) -> None:
    bad = _news(db, "bad", GOSSIP, 43, OUT, age_min=5 * 60, peak=67)
    assert events.release(db, NOW, events.policy({})) is None
    assert bad.status == "candidate"
    late = _news(db, "late", OIL, 60, OUT, now=NOW)
    assert events.release(db, NOW + timedelta(minutes=5), events.policy({})) is late  # the same slot, once a real story arrives


@pytest.mark.parametrize("off", ["terminal_tg_news_rules", "terminal_x_news_rules"])
def test_a_platform_without_the_rules_still_gets_the_story(db: Session, rules: None, monkeypatch: pytest.MonkeyPatch, off: str) -> None:
    monkeypatch.setattr(get_settings(), off, "off")
    monkeypatch.setattr(tgformat, "news_problem", lambda db, ev, now, major="": "outside the channel's news scope (test)")  # one platform refuses
    ev = _news(db, "z", CEASEFIRE, 43, OUT, age_min=30, peak=67)  # fresh: flexible pacing refuses a five-hour-old story
    assert events.release(db, NOW, events.policy({})) is ev


def test_war_news_needs_no_market_link(db: Session, rules: None) -> None:
    ev = _news(db, "k", KYIV, 80, OUT)  # owner 2026-12-03: "restore broad, interesting news coverage" (the 12-02 16-hour silence)
    assert tgformat.refused_everywhere(get_settings(), ev, NOW) == ""
    assert tgformat.refused_everywhere(get_settings(), _news(db, "c", CEASEFIRE, 80, OUT), NOW) == ""
