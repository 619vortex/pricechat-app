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
    assert "a human-interest incident" in tgformat.news_problem(None, ev, TUE)  # 2026-12-03: blocked by the news scope, not a market-link rule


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


@pytest.mark.usefixtures("newsworthy_shadow")  # the fixture headline states no consequence; this test is not about the audience gate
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
    assert tg.sent == [] and ev.tg_status == "skipped" and "outside the channel's news scope" in (ev.tg_note or "")
    assert ev.x_status == "pending"  # X isn't touched by the Telegram rules


@pytest.mark.usefixtures("stand_in_photo")  # a stand-in licensed photo: this test is about the branded words
async def test_a_financial_story_goes_out_in_the_branded_format_under_its_uploaded_picture(client: Any, db: Session, live: dict[str, Any], rules_only: None) -> None:  # noqa: F811
    _both_report(live)
    await _desk_tick(db)
    ev = db.scalars(select(NdEvent).where(NdEvent.status == "released")).one()
    tg = TextTg()
    out = await lane.tick(db, get_settings(), tg, BETWEEN + timedelta(seconds=30))
    assert out.get("sent"), out
    cap = tg.sent[0]["caption"]
    # owner, 2026-12-04 (URGENT): the branded words go as the uploaded picture's caption; never the article's link preview, never words alone
    assert tg.sent[0]["image"] is not None and not tg.sent[0].get("preview_url")
    assert cap.rstrip().endswith("@thepricechat") and "🔗" not in cap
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


# --- X gets the same financial-relevance filter (TERMINAL_X_NEWS_RULES=live); Trending / the X pilot aren't this path -----------------------

from app.newsdesk import engine as desk  # noqa: E402


def _x_ready(db: Session, head: str, cat: str) -> NdEvent:
    ev = NdEvent(key=f"story:{head[:30]}", kind="news", title=head, headline=head, summary="", topic="x", category=cat, status="released",
                 released_at=BETWEEN, first_seen=BETWEEN - timedelta(hours=1), evidence="two outlets", facts={},
                 sources=[{"name": "BBC", "url": "https://www.bbc.com/news/x"}], x_status="pending", tg_status="skipped")
    db.add(ev)
    db.commit()
    return ev


@pytest.mark.usefixtures("newsworthy_shadow")  # the fixture headline states no consequence; this test is not about the audience gate
async def test_x_skips_a_story_with_no_market_link(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "terminal_x_news_rules", "live")
    ev = _x_ready(db, HIPPO, "world")
    await desk.deliver_x(db, desk.settings_row(db), get_settings(), None, 0, BETWEEN + timedelta(seconds=30))
    db.expire_all()
    ev = db.get(NdEvent, ev.id)
    assert ev.x_status == "skipped" and "outside the channel's news scope" in (ev.x_note or "")


async def test_x_rule_off_leaves_x_as_it_was(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "terminal_x_news_rules", "off")
    ev = _x_ready(db, HIPPO, "world")
    await desk.deliver_x(db, desk.settings_row(db), get_settings(), None, 0, BETWEEN + timedelta(seconds=30))
    db.expire_all()
    assert "financial relevance" not in (db.get(NdEvent, ev.id).x_note or "")


# --- owner-approved retractions through Corrections (ND_APPROVED_RETRACTIONS) ----------------------------------------------------------

from app.models.newsdesk import NdPost  # noqa: E402
from app.newsdesk import corrections  # noqa: E402
from tests.test_newsdesk_corrections_20261121 import Tg as CorrTg, X as CorrX, go_live, tg_event  # noqa: E402


async def test_approved_retraction_deletes_both_posts_once_and_audits(db: Session) -> None:
    ev = tg_event(db, message_id=245, text="Russian tourist killed in South Africa hippo attack.")
    post = NdPost(kind="news", category="world", status="published", text="Russian tourist killed in South Africa hippo attack", key="k-hippo",
                  x_id="2127434375599939631")
    db.add(post)
    db.flush()
    ev.x_post_id, ev.x_status = post.id, "published"
    db.commit()
    go_live(db)
    tg, x = CorrTg(), CorrX()
    out = await corrections.run_approved(db, f"{ev.id}:tg_delete+x_delete", settings=get_settings(), tg=tg, x_runtime=x.runtime)
    assert out == {f"{ev.id}:tg_delete": "done", f"{ev.id}:x_delete": "done"}, out
    assert tg.methods == ["delete_message"] and [c[0] for c in x.calls] == ["DELETE"]
    again = await corrections.run_approved(db, f"{ev.id}:tg_delete+x_delete", settings=get_settings(), tg=tg, x_runtime=x.runtime)
    assert set(again.values()) == {"already deleted"} and tg.methods == ["delete_message"]  # never twice
    rows = [r for r in corrections.audit_list(db) if r["outcome"] == "done"]
    assert {r["action"] for r in rows} == {"tg_delete", "x_delete"}


async def test_only_deletions_and_real_events(db: Session) -> None:
    ev = tg_event(db, message_id=246)
    out = await corrections.run_approved(db, f"{ev.id}:tg_edit;999999:tg_delete", settings=get_settings(), tg=CorrTg())
    assert out[f"{ev.id}:tg_edit"].startswith("only deletions") and out["999999:tg_delete"] == "no such event"
