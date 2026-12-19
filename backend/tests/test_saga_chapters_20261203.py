"""Owner, 2026-12-03: "fix the terminal according to the previous trending posts". The channel's best stretch followed sagas chapter by
chapter (the Nvidia CEO scandal, the Binance hack); every Nvidia chapter after 11-24 was refused as "nothing happened that the headline
states". A concrete next step of a saga the channel has told at least twice in 30 days, confirmed by two outlets, now takes a slot."""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app.models.newsdesk import NdEvent
from app.newsdesk import events, importance
from tests.test_newsdesk_hardblock import SLOT, _desk, _news  # noqa: F401 - the fixture

CHAPTER = "Nvidia's Huang faces US Congress grilling over spy scandal"


def _told(db: Session, n: int, name: str = "Nvidia", days: float = 10) -> None:
    for i in range(n):
        db.add(NdEvent(key=f"told{i}", kind="news", title=f"{name} CEO scandal chapter {i}", headline="h", summary="", topic="corporate",
                       evidence="two outlets", status=events.RELEASED, virality=60, released_at=SLOT - timedelta(days=days, hours=i),
                       first_seen=SLOT - timedelta(days=days, hours=i), expires_at=SLOT, facts={}, sources=[]))
    db.commit()


def test_the_size_test_alone_refuses_the_chapter() -> None:
    assert importance.judge(CHAPTER, outlets=2).tier == importance.NOISE


def test_a_saga_we_told_twice_gets_its_next_chapter_into_a_slot(db: Session) -> None:
    _told(db, 2)
    ev = _news(db, "c1", CHAPTER, 43, ["Reuters", "Bloomberg"], topic="corporate")
    assert "Nvidia story we have told 2 times" in events.saga_chapter(db, ev, SLOT)
    ranked = events.review(db, [ev], SLOT, events.policy({}), [])
    assert ranked and ranked[0][1].tier == importance.NOTABLE and ranked[0][1].verified


@pytest.mark.parametrize("title,outlets,told,days", [
    (CHAPTER, ["Reuters"], 2, 10),  # one outlet
    (CHAPTER, ["Reuters", "Bloomberg"], 1, 10),  # told once only
    (CHAPTER, ["Reuters", "Bloomberg"], 2, 40),  # told too long ago
    ("Rubio Says Possible Nvidia Chip Diversion Merits Probe", ["Reuters", "Bloomberg"], 2, 10),  # an opinion, hedged
    ("Exclusive: Top Republican alleges larger Nvidia China scandal", ["Reuters", "Bloomberg"], 2, 10),  # an allegation
    ("Nvidia Drama Screams for Significant Investigations, Says Admiral", ["Reuters", "Bloomberg"], 2, 10),  # commentary, no step
    ("Lutnick to testify after refusal amid tariff probe", ["Reuters", "Bloomberg"], 0, 10),  # a name the channel never told
])
def test_not_a_chapter(db: Session, title: str, outlets: list[str], told: int, days: float) -> None:
    _told(db, told, days=days)
    ev = _news(db, "c2", title, 43, outlets, topic="corporate")
    assert events.saga_chapter(db, ev, SLOT) == ""


def test_the_ceo_and_the_company_are_one_saga(db: Session) -> None:
    _told(db, 2)
    ev = _news(db, "c3", "Jensen Huang to testify before Senate next week", 43, ["Reuters", "CNBC"], topic="corporate")
    assert "Nvidia" in events.saga_chapter(db, ev, SLOT)
