"""Telegram 245 (owner, 2026-11-30): "Russian tourist killed in South Africa hippo attack" took the 20:00 Dubai slot on the markets channel.
The market-first news rules and format go live on Telegram on their own (TERMINAL_TG_NEWS_RULES=live) while the market lane stays in preview:
news needs a market link or a verified major event, no link previews or source lists, desk market posts still go out (the lane isn't
posting), X untouched."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.models.newsdesk import NdEvent
from app.newsdesk import tgformat
from app.newsdesk import telegram as lane
from tests.test_market_first_20261129 import TUE, _news
from tests.test_newsdesk_breaking_e2e import BETWEEN, _both_report, _desk_tick, live  # noqa: F401 - the fixture
from tests.test_newsdesk_wire_e2e import TextTg

HIPPO = "Russian tourist killed in South Africa hippo attack"


@pytest.mark.parametrize("cat", ["world", "politics", "news", ""])
def test_the_hippo_story_has_no_place_on_a_markets_channel(cat: str) -> None:
    ev = _news(cat, HIPPO, summary="A Russian tourist died after a hippo attacked her near a lodge in South Africa, police said.")
    assert tgformat.news_problem(None, ev, TUE).startswith("no market link")


def test_switch_on_its_own_or_with_the_whole_market_first(monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "terminal_market_first", "preview")
    monkeypatch.setattr(s, "terminal_tg_news_rules", "off")
    assert tgformat.news_rules_live(s) is False
    monkeypatch.setattr(s, "terminal_tg_news_rules", "live")
    assert tgformat.news_rules_live(s) is True
    monkeypatch.setattr(s, "terminal_tg_news_rules", "off")
    monkeypatch.setattr(s, "terminal_market_first", "live")
    assert tgformat.news_rules_live(s) is True


@pytest.fixture
def rules_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "terminal_market_first", "preview")  # the lane keeps previewing
    monkeypatch.setattr(get_settings(), "terminal_tg_news_rules", "live")


async def test_an_irrelevant_released_story_is_skipped_on_telegram_only(client: Any, db: Session, live: dict[str, Any], rules_only: None) -> None:  # noqa: F811
    now = BETWEEN
    ev = NdEvent(key="story:hippo", kind="news", title=HIPPO, headline=HIPPO, summary="A tourist died after a hippo attack, police said.", topic="x",
                 category="world", status="released", released_at=now, first_seen=now - timedelta(hours=1), evidence="two outlets", facts={},
                 sources=[{"name": "BBC", "url": "https://www.bbc.com/news/x"}], x_status="pending", tg_status="pending")
    db.add(ev)
    db.commit()
    tg = TextTg()
    await lane.tick(db, get_settings(), tg, now + timedelta(seconds=30))
    db.expire_all()
    ev = db.get(NdEvent, ev.id)
    assert tg.sent == [] and ev.tg_status == "skipped" and "no market link" in (ev.tg_note or "")
    assert ev.x_status == "pending"  # X isn't touched by the Telegram rules


async def test_a_financial_story_goes_out_in_the_branded_format(client: Any, db: Session, live: dict[str, Any], rules_only: None) -> None:  # noqa: F811
    _both_report(live)
    await _desk_tick(db)
    ev = db.scalars(select(NdEvent).where(NdEvent.status == "released")).one()
    tg = TextTg()
    out = await lane.tick(db, get_settings(), tg, BETWEEN + timedelta(seconds=30))
    assert out.get("sent"), out
    cap = tg.sent[0]["caption"]
    assert not tg.sent[0].get("preview_url")  # no other site's link preview
    assert tg.sent[0]["image"] is not None
    assert cap.rstrip().endswith("@thepricechat") and "<a href" not in cap and "Source" not in cap and "🔗" not in cap
    assert len(tg.sent) == 1  # no owner preview copy: the rules are live, not previewed


async def test_desk_market_posts_still_go_out_while_the_lane_only_previews(client: Any, db: Session, live: dict[str, Any], rules_only: None) -> None:  # noqa: F811
    now = BETWEEN
    ev = NdEvent(key="move:SI=F:24h:down:x", kind="market", title="SILVER FALLS 5.3% IN 24 HOURS", headline="SILVER FALLS 5.3% IN 24 HOURS", summary="",
                 topic="move", category="commodities", status="released", released_at=now, first_seen=now, facts={"symbol": "SI=F"}, sources=[],
                 x_status="pending", tg_status="pending")
    db.add(ev)
    db.commit()
    tg = TextTg()
    await lane.tick(db, get_settings(), tg, now + timedelta(seconds=30))
    db.expire_all()
    ev = db.get(NdEvent, ev.id)
    assert "market lane covers" not in (ev.tg_note or "")  # not handed to a lane that isn't posting
