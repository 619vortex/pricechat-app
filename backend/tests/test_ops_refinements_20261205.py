"""Operational and editorial refinements (owner, 2026-12-05): why Telegram is quiet, the next eligible story and what blocks it, delivery
failures told at once, one price card per asset per 12 hours across both lanes, one event told twice with other words, whole headlines.
TEST FIXTURES: made-up stories and prices; the headline pairs are the channel's own repeats from the 12-05 review."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app import alerts
from app.config.settings import get_settings
from app.db.base import utcnow
from app.models.newsdesk import NdEvent
from app.newsdesk import marketlane, newsworthy, tgformat
from app.newsdesk import telegram as lane
from app.terminal import ops
from tests.test_newsdesk_telegram import Tg, run


# --- why Telegram is quiet ----------------------------------------------------------------------------------------------------------


async def test_a_quiet_lane_always_says_why(db: Session) -> None:
    out = await run(db, Tg(), utcnow())
    assert out["skipped"] == lane.NOTHING_DUE


def test_the_terminal_shows_the_next_story_its_score_and_what_blocks_it(db: Session) -> None:
    now = utcnow()
    db.add(NdEvent(key="c1", kind="news", title="Exchange halts withdrawals", headline="Exchange halts withdrawals", summary="", sources=[], facts={},
                   status="candidate", virality=71.4, first_seen=now - timedelta(minutes=20), why="waiting for a second reliable outlet"))
    db.add(NdEvent(key="m1", kind="news", title="Old big story", headline="Old big story", summary="", sources=[], facts={"lost_alerted": now.isoformat()},
                   status="missed", virality=80, first_seen=now - timedelta(hours=5), why="went stale before a slot"))
    db.commit()
    q = ops.quiet(db, now, get_settings())
    assert q["next"]["score"] == 71 and "second reliable outlet" in q["next"]["blocker"]
    assert [e["headline"] for e in q["lost"]] == ["Old big story"] and "stale" in q["lost"][0]["note"]


def test_a_released_story_waiting_shows_the_daily_limit_when_that_blocks_it(db: Session) -> None:
    now = utcnow()
    s = lane.settings_row(db)
    s.max_per_day = 1
    db.add(NdEvent(key="r1", kind="news", title="Fed cuts rates", headline="Fed cuts rates", summary="", sources=[], facts={}, status="released",
                   slot="slot", released_at=now - timedelta(minutes=3), tg_status="pending", virality=60))
    from app.models.newsdesk import NdTelegramPost

    db.add(NdTelegramPost(story_link="event:999", title="t", headline="t", text="t", source="R", sources=[], fingerprint="f", status="delivered",
                          chat="@c", message_id=1, created_at=now - timedelta(hours=2), updated_at=now))
    db.commit()
    q = ops.quiet(db, now, get_settings())
    assert "daily limit of 1" in q["next"]["blocker"]


# --- delivery failures told at once ------------------------------------------------------------------------------------------------


def test_delivery_failures_and_a_silent_channel_are_told_at_once_not_in_the_digest() -> None:
    assert not alerts.is_digest("newsdesk:delivery:880:Telegram")
    assert not alerts.is_digest("ops:silence:telegram")
    assert alerts.is_digest("newsdesk:lost:1,2")  # an important story the desk didn't release stays in the daily digest


# --- one price card per asset per 12 hours, across both lanes ----------------------------------------------------------------------


def test_the_same_price_six_hours_later_is_a_repeat_and_a_fresh_5pct_leg_is_not() -> None:
    now = utcnow()
    cards = [("BTC", 52301.0, now - timedelta(hours=6))]  # Telegram 275
    assert "repeat" in marketlane.card_repeat(cards, "BTCUSDT", 52248.0, up=False)  # Telegram 278: -0.1%
    assert "5% further" in marketlane.card_repeat(cards, "BTC", 50500.0, up=False)  # -3.4%: not enough
    assert marketlane.card_repeat(cards, "BTC", 48000.0, up=False) == ""  # -8.2%: a new leg
    assert marketlane.card_repeat(cards, "ETH", 3000.0, up=False) == ""


def test_both_lanes_cards_are_read(db: Session) -> None:
    now = utcnow()
    db.add(NdEvent(key="lane1", kind="market", title="t", headline="t", summary="", sources=[], status="lane", released_at=now - timedelta(hours=2),
                   tg_status="delivered", facts={"lane": True, "moves": [{"asset": "BTC", "coin": "BTC", "price": 52301.0}]}))
    db.add(NdEvent(key="desk1", kind="market", title="t", headline="t", summary="", sources=[], status="released", released_at=now - timedelta(hours=1),
                   tg_status="delivered", facts={"symbol": "ETHUSDT", "price": 1500.0}))
    db.commit()
    got = {(a, p) for a, p, _ in marketlane.channel_cards(db, now)}
    assert got == {("BTC", 52301.0), ("ETH", 1500.0)}


@pytest.mark.parametrize("name,key", [("BTCUSDT", "BTC"), ("$btc", "BTC"), ("BTC-PERP", "BTC"), ("xyz:NVDA", "NVDA"), ("ETH", "ETH")])
def test_asset_keys(name: str, key: str) -> None:
    assert marketlane.asset_of(name) == key


# --- one event told twice with other words -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("a,b,hours,same", [
    ("Emergency at Russian nuclear centre kills 5", "Five reported dead at Russian nuclear centre", 0.4, True),  # Telegram 280/281
    ("U.S. unexpectedly lost 6,000 jobs in November even as unemployment rate dropped to 4%", "Bitcoin rises after US payrolls fall by 6,000", 1.2, True),  # 282/284
    ("Emergency at Russian nuclear centre kills 5", "Five reported dead at Russian nuclear centre", 9, False),  # a day's later news is news
    ("5 killed in Kenya bus crash", "Emergency at Russian nuclear centre kills 5", 1, False),
    ("Samsung nears $15B acquisition", "Kazakh billionaire charged with $4B fraud by SEC", 1, False),
    ("UK unemployment rises to 5%", "US payrolls fall by 6,000", 1, False),
])
def test_the_same_figure_twice_is_one_event(a: str, b: str, hours: float, same: bool) -> None:
    assert newsworthy.same_event(newsworthy.event_of(a), newsworthy.event_of(b), hours) is same


# --- whole headlines ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("raw,want", [
    ('Ust-Luga pilot identified "(Russia has not Offi', "Ust-Luga pilot identified"),  # Telegram 259
    ('Strategy says "no plans to sell', 'Strategy says "no plans to sell"'),
    ("Fed holds rates (again)", "Fed holds rates (again)"),
    ("Bitcoin falls...", "Bitcoin falls"),
])
def test_headlines_are_whole(raw: str, want: str) -> None:
    assert tgformat.whole(raw) == want


def test_a_long_headline_is_cut_at_a_clause_never_mid_word() -> None:
    h = tgformat.whole("A fake transcript had Macron and Burnham plotting a coup, and now Russian state TV is threatening France and Britain with retaliation over it")
    assert len(h) <= tgformat.HEAD_MAX and not h.endswith(("Brit", "retal")) and h.split()[-1].isalpha()


def test_the_same_amount_at_two_named_companies_is_two_events() -> None:
    a, b = newsworthy.event_of("Bybaz exchange hacked for $300 million"), newsworthy.event_of("Qorvex exchange hacked for $300 million")
    assert not newsworthy.same_figure(a, b, 6)
