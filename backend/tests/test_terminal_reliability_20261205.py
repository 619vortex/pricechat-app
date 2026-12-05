"""Terminal reliability batch (owner, 2026-12-05, Step 1): one global pause, failure alerts under flexible pacing, X's real write prices and
the owner's caps, the accuracy and rumour checks on every route, the owner's daily limit, a refused picture never blocking the queue,
dry-run dedupe and the daily reports in their own job. TEST FIXTURES: made-up stories, a fake Telegram and fake X."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import Settings, get_settings
from app.connectors.x.client import has_url
from app.db.base import utcnow
from app.models.newsdesk import NdEvent, NdSettings
from app.models.trending import TtSettings
from app.newsdesk import engine, events
from app.newsdesk import telegram as lane
from app.terminal import feed
from app.trending import engine as tengine
from app.telegram.errors import TelegramRequestError
from tests.test_newsdesk_telegram import Tg, rows, run, verified


def pause(db: Session) -> None:
    feed.set_automation(db, False)


# --- one global pause ----------------------------------------------------------------------------------------------------------------


async def test_the_terminal_pause_holds_the_telegram_lane_and_resume_lets_it_post(db: Session) -> None:
    verified(db)
    tengine.settings_row(db)
    db.commit()
    pause(db)
    tg = Tg()
    out = await run(db, tg)
    assert out["skipped"] == engine.PAUSED and tg.sent == [] and rows(db) == []
    feed.set_automation(db, True)
    assert engine.automation_paused(db) == ""


async def test_the_pause_holds_the_market_lane(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.newsdesk import marketlane

    monkeypatch.setattr(marketlane, "mode", lambda settings: "live")
    tengine.settings_row(db)
    db.commit()
    pause(db)
    out = await marketlane.tick(db, get_settings(), Tg(), utcnow(), reader=object())
    assert out["skipped"] == engine.PAUSED and out["sent"] == []


def test_trendings_own_stop_is_not_shown_as_a_full_stop(db: Session) -> None:
    s = tengine.settings_row(db)
    s.kill_switch = True
    db.commit()
    a = feed.automation_state(db, s, utcnow())
    assert not a["stopped"] and any("Trending's own stop" in x for x in a["attention"])


# --- the owner's daily limit, a refused picture ------------------------------------------------------------------------------------


async def test_a_picture_telegram_refuses_holds_that_story_with_the_reason(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(events, "FLOW", True)  # production's flexible pacing: the story goes when eligible, whatever the time of day
    verified(db)
    tg = Tg(photo_fail=TelegramRequestError("Telegram rejected sendPhoto: bad image"))
    await run(db, tg)  # the shared fixtures' own clock (an open slot), not the time of day the suite runs
    held = [e for e in db.scalars(select(NdEvent)) if e.tg_status == "held"]
    assert tg.sent == [] and rows(db) == [] and held and "picture" in (held[0].tg_note or "")  # not left pending to block the queue for two hours


# --- failure alerts under flexible pacing -------------------------------------------------------------------------------------------


async def test_a_failed_post_is_reported_under_flexible_pacing(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    told: list[str] = []

    async def notify(db: Session, key: str, text: str, **kw: Any) -> bool:
        told.append(text)
        return True

    monkeypatch.setattr("app.alerts.notify_owner", notify)
    monkeypatch.setattr(events, "FLOW", True)  # production's flexible pacing (the test suite runs the slot plan by default)
    now = utcnow()
    ev = NdEvent(kind="news", status=events.RELEASED, slot="slot", key="k", title="Exchange halts withdrawals", headline="Exchange halts withdrawals",
                 summary="", sources=[], facts={}, tg_status="failed", tg_note="Telegram error", x_status="skipped", created_at=now, released_at=now - timedelta(minutes=5))
    db.add(ev)
    db.commit()
    p = events.policy(engine.settings_row(db).state or {})
    assert events.sched(p) != "slots"
    await events.alert_slots(db, now, p)
    assert any("was not delivered to Telegram" in t for t in told)


# --- X prices and caps --------------------------------------------------------------------------------------------------------------


def test_a_post_with_a_link_is_charged_xs_link_price() -> None:
    assert has_url("Fed holds rates https://reuters.com/x") and has_url("see www.example.com/a")
    assert not has_url("Fed holds rates. $BTC flat")
    assert Settings().x_write_url_cost_usd == pytest.approx(0.200) and Settings().x_write_cost_estimate_usd == pytest.approx(0.015)


async def test_the_x_client_records_the_link_price_for_a_link_post() -> None:
    import httpx

    from app.connectors.x.client import XClient
    from app.security.credentials import XCredentials

    seen: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(201, json={"data": {"id": "1", "text": "t"}})

    creds = XCredentials(api_key="k", api_secret="s", access_token="t", access_token_secret="u", bearer_token=None)
    c = XClient(creds, "https://api.x.test", transport=httpx.MockTransport(handler), on_usage=lambda e, p, u, cost: seen.append(cost),
                budget_check=lambda cost: None, write_cost_estimate=0.015, write_url_cost=0.2)
    await c._post("/2/tweets", {"text": "News https://example.com/a"}, endpoint="posts")
    await c._post("/2/tweets", {"text": "News, no link"}, endpoint="posts")
    assert seen == [0.2, 0.015]


@pytest.mark.parametrize("field,value", [("x_daily_budget_usd", 5.01), ("x_monthly_budget_usd", 30.5)])
def test_the_owners_x_caps_cannot_be_raised_by_an_environment_edit(field: str, value: float) -> None:
    with pytest.raises(ValidationError):
        Settings(**{field: value})
    Settings(**{field: 1.0})  # lower is fine


# --- accuracy and rumour on every route -------------------------------------------------------------------------------------------


async def test_the_terminals_publish_to_x_refuses_a_rumour_on_the_server(db: Session) -> None:
    from app.models.trending import TtTopic

    t = TtTopic(key="rumour-test", title="Unconfirmed: exchange X hacked", category="crypto", parts={"terminal": {"rumor": True}}, sources=[],
                status="active", first_seen=utcnow(), last_seen=utcnow())
    db.add(t)
    db.commit()
    with pytest.raises(ValueError, match="unverified"):
        await feed.publish_now(db, get_settings(), None, 1, t, None)


# --- the daily reports have their own job -----------------------------------------------------------------------------------------


def test_the_daily_reports_have_their_own_job(client: Any) -> None:
    from app.jobs import build_jobs

    assert "newsdesk.daily_report" in {j.name for j in build_jobs(client.app.state.runtime)}


# --- the Terminal's status board and hidden experiments ---------------------------------------------------------------------------


def test_the_status_board_says_what_each_lane_is_doing(db: Session) -> None:
    from app.terminal import ops

    tengine.settings_row(db)
    db.commit()
    now = utcnow()
    board = {l["name"]: l for l in ops.lanes(db, now, get_settings())}
    assert set(board) == {"Telegram news", "X", "Market alerts", "Daily report"}
    assert board["Telegram news"]["limit"] >= 1 and board["X"]["cap_usd"] <= 5.0
    pause(db)
    board = {l["name"]: l for l in ops.lanes(db, now, get_settings())}
    assert board["Telegram news"]["state"] == "paused" and board["Telegram news"]["why"] == engine.PAUSED


def test_flexible_pacing_is_not_shown_as_stopped(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.terminal import ops

    monkeypatch.setattr(events, "FLOW", True)
    s = engine.settings_row(db)
    s.automation, s.kill_switch = True, False
    db.commit()
    nxt = ops.next_slot(db, utcnow())
    assert nxt["stopped"] is None and nxt["flow"] is True


def test_experiments_with_their_jobs_off_are_reported_as_not_running(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCHEDULER_DISABLED_JOBS", "newsdesk.editor,newsdesk.findings,newsdesk.radar,intel.tick,intel.shadow")
    get_settings.cache_clear()
    try:
        assert feed.experiments_running() == {"editor": False, "findings": False, "benchmark": True, "radar": False}
    finally:
        monkeypatch.delenv("SCHEDULER_DISABLED_JOBS")
        get_settings.cache_clear()
