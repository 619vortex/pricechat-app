"""The owner's executive report and critical-only alerts (owner, 2026-12-27: "one concise daily executive report at 10 AM Dubai ... Send
immediate alerts only for genuinely critical incidents ... Never confuse missing data with zero"). TEST FIXTURES: made-up numbers."""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app import alerts
from app.config.settings import Settings, get_settings
from app.db.base import utcnow
from app.db.session import SessionLocal
from app.invite_manager.relay import Relay
from app.models.alerts import OwnerAlert
from app.models.findings import TmFinding
from app.models.social_intel import GrowthSnapshot
from app.models.telegram import TelegramMessage, TelegramSource
from app.terminal import dailyops
from tests.test_owner_alerts import Bot, _owner

EXEC = Settings(telegram_bot_token="123:abc", telegram_api_base="https://api.telegram.test", owner_report="executive")
LEGACY = Settings(telegram_bot_token="123:abc", telegram_api_base="https://api.telegram.test", owner_report="legacy")
NOW = utcnow().replace(hour=6, minute=5, second=0, microsecond=0)

FULL = {"failed": [],
        "tg": [{"label": "@thepricechat", "now": 5210, "d1": 32, "d7": 210}, {"label": "Price Chat group", "now": 858, "d1": -3, "d7": 46}],
        "x": {"followers": 1840, "d1": 5, "d7": 41, "impressions_7d": 12400, "impressions_prev_7d": 10500, "engagement_7d": 340},
        "news": {"telegram": {"d1": 18, "prev": 15, "avg7": 15.4}, "x": {"d1": 9, "prev": 10, "avg7": 11.0},
                 "tg_views": {"views": 82000, "reactions": 1200}, "original": {"published": 3, "exclusive": 2}, "delivery_failed": 2},
        "ads": {"spend": 250.0, "joined": 125, "per_join": 2.0},
        "community": {"messages": 2585, "messages_avg7": 1583.3, "active": 80, "returning_pct": 56},
        "awaiting": {"findings": 23, "pulse": 10, "total": 33, "headlines": [
            "The average interest rate the U.S. Treasury pays on its marketable debt is 3.625%, the highest since 2008",
            "Adjusted for inflation, a pound of bananas is cheaper than in 1980"]},
        "needs": [{"key": "trading:unprotected:7", "text": "Price Chat alert: LIVE position BTC has no stop-loss"},
                  {"key": "backup:stale", "text": "Price Chat alert: database backups are STALE"}]}


@pytest.fixture
def executive(monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setattr(get_settings(), "owner_report", "executive")
    return EXEC


# ------------------------------------------------------------------ the report


def test_a_full_report_is_short_and_shows_changes() -> None:
    text = dailyops.render(FULL, NOW)
    assert len(text) <= dailyops.EXEC_MAX and len(text.splitlines()) <= 20
    assert "@thepricechat 5,210 (1d ▲32 · 7d ▲210)" in text and "(1d ▼3 · 7d ▲46)" in text
    assert "X 1,840 (1d ▲5 · 7d ▲41)" in text and "12.4k views/7d ▲18%" in text
    assert "💰 Ads: $250 spent · 125 joined · $2.00/joiner" in text
    assert "vs 1,583/day" in text and "returning 56%" in text
    assert "🚨 Needs you: 2" in text and "LIVE position BTC has no stop-loss" in text
    assert "1) Fix: LIVE position BTC" in text  # the critical problem comes first among today's priorities
    for noise in ("job:", "Traceback", "F1", " GB", "newsdesk."):
        assert noise not in text


def test_missing_data_is_never_printed_as_zero_and_a_measured_zero_is() -> None:
    empty = {"failed": [], "tg": None, "x": None, "news": None, "ads": None, "community": None, "awaiting": None, "needs": []}
    text = dailyops.render(empty, NOW)
    assert "TG no data" in text and "X no data" in text and "📰 News: no data" in text and "👥 Community: no data" in text
    assert "✅ Awaiting you: no data" in text and "💰 Ads: not tracked yet" in text
    assert not any(ch.isdigit() for line in text.splitlines()[1:] for ch in line if "Today" not in line)  # no number invented
    zero = {**empty, "community": {"messages": 0, "messages_avg7": 12.0, "active": 0, "returning_pct": None},
            "news": {"telegram": {"d1": 0, "prev": 0, "avg7": 3.0}, "x": None, "tg_views": None, "original": None, "delivery_failed": 0}}
    text = dailyops.render(zero, NOW)
    assert "👥 0 msgs ▼100% vs 12/day · 0 active" in text and "returning" not in text
    assert "TG 0 ▼100% vs 3/day · X no data" in text
    assert "No Telegram news in 24 h" in text


def test_a_changes_with_no_reading_at_the_right_age_is_unknown_not_zero(db: Session) -> None:
    for hours, members in ((180, 800), (30, 850)):  # nothing near 24 h before the latest reading
        db.add(GrowthSnapshot(kind="telegram_chat", subject="-100", label="Group", taken_at=NOW - timedelta(hours=hours), members=members))
    db.add(GrowthSnapshot(kind="telegram_chat", subject="-100", label="Group", taken_at=NOW - timedelta(hours=2), members=858))
    db.add(GrowthSnapshot(kind="telegram_chat", subject="-200", label="Old chat", taken_at=NOW - timedelta(days=5), members=99))
    db.commit()
    tg = dailyops.tg_growth(db, NOW)
    assert tg == [{"label": "Group", "now": 858, "at": tg[0]["at"], "stale": False, "d1": 8, "d7": 58}]  # d1 from the 30 h one (within 12 h of 26 h)
    db.query(GrowthSnapshot).filter(GrowthSnapshot.members == 850).delete()
    db.commit()
    assert dailyops.tg_growth(db, NOW)[0]["d1"] is None  # no reading 1 day before: unknown, never 0
    assert dailyops.x_growth(db, NOW) is None  # no X reading at all


def test_ads_are_not_tracked_until_a_spend_is_entered(db: Session) -> None:
    from app.gummy_game import ads

    assert dailyops.ads_numbers(db, get_settings()) is None
    ads.save_campaign(db, "vs2", "both", "Test campaign", 40.0)
    db.commit()
    got = dailyops.ads_numbers(db, get_settings())
    assert got == {"spend": 40.0, "joined": 0, "per_join": None}


def test_one_failing_section_shows_no_data_and_the_rest_still_render(db: Session, executive: Settings,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    src = TelegramSource(chat_id=-1, display_name="Group")
    db.add(src)
    db.flush()
    for i in range(30):
        db.add(TelegramMessage(source_id=src.id, chat_id=-1, message_id=i, author_id=100 + i % 5, sent_at=NOW - timedelta(hours=i * 4), text="hi"))
    db.add(TmFinding(key="k1", kind="record", headline="Gold at a record against the yen", status="pending", found_at=NOW - timedelta(hours=1)))
    db.commit()
    monkeypatch.setattr(dailyops, "tg_growth", lambda *a: (_ for _ in ()).throw(RuntimeError("table missing")))
    d = dailyops.collect(db, NOW, executive)
    assert d["failed"] == ["tg: RuntimeError"]
    text = dailyops.render(d, NOW)
    assert "TG no data" in text and "RuntimeError" not in text
    assert "✅ Awaiting you: 1" in text and "Gold at a record" in text
    assert d["community"]["messages"] == 6 and d["community"]["active"] == 5
    assert len(dailyops.message(db, NOW, executive)) <= dailyops.EXEC_MAX


# ------------------------------------------------------------------ one message a day


def test_the_daily_job_sends_one_message_at_ten_dubai_and_the_old_senders_none(db: Session, executive: Settings,
                                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    from app.social import x_conversion
    from app.terminal import edreport, findings

    sent: list[str] = []

    async def fake(db: Any, key: str, text: str, **kw: Any) -> bool:
        sent.append(key)
        return True

    monkeypatch.setattr(alerts, "notify_owner", fake)
    monkeypatch.setattr(alerts, "send_text", lambda *a, **k: (_ for _ in ()).throw(AssertionError("sent")))
    assert asyncio.run(dailyops.tick(db, NOW.replace(hour=5, minute=55), executive)) == ""
    assert asyncio.run(dailyops.tick(db, NOW, executive)) == "sent"
    assert asyncio.run(dailyops.tick(db, NOW + timedelta(hours=2), executive)) == ""
    late = NOW.replace(hour=9)
    assert asyncio.run(findings.daily_digest(db, executive, late)) is False
    assert asyncio.run(x_conversion.send_daily(db, executive, late)) is False
    assert asyncio.run(alerts.send_digest(db, settings=executive, now=late, force=True)) == 0
    y = (late.date() - timedelta(days=1)).isoformat()
    state = {"reports": [{"day": y}]}
    monkeypatch.setattr(edreport, "refresh", lambda db, now, st: st["reports"])
    monkeypatch.setattr(edreport, "trend", lambda r: {"verdict": "steady"})
    assert asyncio.run(edreport.tick(db, late, executive, state)) == "kept"
    assert sent == [f"ops:report:{NOW.date().isoformat()}"]
    # legacy: the old senders are back (rollback is one variable)
    assert asyncio.run(findings.daily_digest(db, LEGACY, late)) is True
    assert sent[-1].startswith("findings:digest:")


# ------------------------------------------------------------------ alerts


async def test_critical_alerts_go_at_once_everything_else_waits_for_the_dashboard(executive: Settings) -> None:
    bot = Bot()
    _owner()
    now = utcnow()
    with SessionLocal() as db:
        assert await alerts.notify_owner(db, "trading:unprotected:7", "LIVE position BTC has no stop-loss", settings=executive,
                                         transport=bot.transport, now=now, open_=True)
        assert len(bot.sent) == 1
        for key in ("trending:source:reddit", "validation:report:30", "newsdesk:lost:1,2", "job:members.verify", "vpn.support"):
            assert await alerts.notify_owner(db, key, f"text {key}", settings=executive, transport=bot.transport, now=now)
        assert len(bot.sent) == 1  # nothing else reached Telegram
        feed = alerts.dashboard(db, now)
        assert feed["total"] == 5 and feed["open"]["critical"][0]["key"] == "trading:unprotected:7"
        assert {i["key"] for items in feed["items"].values() for i in items} >= {"trending:source:reddit", "vpn.support"}
    assert alerts.route("ops:report:2026-12-27", executive) == "now" and alerts.route("backup:stale", executive) == "now"
    assert alerts.route("editor:no_model", executive) == "dashboard" and alerts.route("job:x.own", executive) == "dashboard"
    assert alerts.route("trending:source:reddit", LEGACY) == "now"  # legacy, digest off in tests: as before


async def test_an_open_critical_problem_is_told_once_a_day_and_its_recovery_once(executive: Settings) -> None:
    bot = Bot()
    _owner()
    now = utcnow()
    with SessionLocal() as db:
        for h in (0, 7, 13, 23):  # failing all day: the 6-hourly repeats are gone
            await alerts.job_outcome(db, "tradingos.sync", "Trading", "failed", "boom", 3 + h, 4 + h, settings=executive,
                                     transport=bot.transport, now=now + timedelta(hours=h))
        assert len(bot.sent) == 1
        await alerts.job_outcome(db, "tradingos.sync", "Trading", "failed", "boom", 30, 31, settings=executive, transport=bot.transport,
                                 now=now + timedelta(hours=25))
        assert len(bot.sent) == 2  # one reminder after a day
        for _ in range(2):
            await alerts.job_outcome(db, "tradingos.sync", "Trading", "success", None, 31, 0, settings=executive, transport=bot.transport,
                                     now=now + timedelta(hours=26))
        assert len(bot.sent) == 3 and "recovered" in bot.sent[-1]["text"]
        # a recovery for a problem that is not open is never sent
        assert not await alerts.notify_owner(db, "backup:stale:recovered", "fine again", settings=executive, transport=bot.transport,
                                             now=now, cooldown=False)
        assert len(bot.sent) == 3


async def test_the_owners_pc_being_off_never_sends_anything(executive: Settings) -> None:
    from app.terminal import edhealth

    bot = Bot()
    _owner()
    now = utcnow()
    with SessionLocal() as db:
        state = {"reliability": {"outage_since": (now - timedelta(minutes=40)).isoformat()}}
        await edhealth.alert(db, now, executive, state, {"any": False}, 5)
        relay = Relay()
        relay.last_seen_wall, relay.last_seen = time.time() - 3600, time.monotonic() - 3600
        await alerts.check_invite_manager(db, settings=executive, transport=bot.transport, relay=relay, process_started=time.time() - 7200)
        for h in (13, 26):  # the 12 h reminder window passes: still nothing
            await alerts.check_invite_manager(db, settings=executive, transport=bot.transport, relay=relay, process_started=time.time() - 7200,
                                              now=now + timedelta(hours=h))
        assert bot.sent == []
        op = alerts.open_problems(db, now + timedelta(hours=2))
        assert {p["key"] for p in op["pc_down"]} == {"editor:no_model", "invite_manager:offline"} and op["needs_you"] == []
        op = alerts.open_problems(db, now + timedelta(hours=25))  # a day off: shown in "Needs you", still never sent on its own
        assert {p["key"] for p in op["needs_you"]} == {"editor:no_model", "invite_manager:offline"}
        relay.last_seen_wall, relay.last_seen = time.time(), time.monotonic()
        await alerts.check_invite_manager(db, settings=executive, transport=bot.transport, relay=relay)
        assert bot.sent == [] and not alerts._is_open(db, "invite_manager:offline")


async def test_per_item_alerts_are_folded_into_the_report_not_one_message_each(executive: Settings) -> None:
    bot = Bot()
    _owner()
    now = utcnow()
    with SessionLocal() as db:
        for i in range(1, 6):
            await alerts.notify_owner(db, f"pulse:queued:{i}", f"draft {i}", settings=executive, transport=bot.transport, now=now, cooldown=False)
        for i in (11, 12):
            await alerts.notify_owner(db, f"newsdesk:delivery:{i}:Telegram", f"not delivered {i}", settings=executive, transport=bot.transport, now=now)
        assert bot.sent == []
        assert dailyops.news(db, now + timedelta(minutes=1), executive)["delivery_failed"] == 2


# ------------------------------------------------------------------ the dashboard


def test_the_dashboard_serves_what_is_no_longer_sent(client, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(dailyops, "detail", lambda db, now, s: "DETAILED OPS REPORT")
    r = client.get("/api/terminal/ops/detail")
    assert r.status_code == 200 and r.json()["text"] == "DETAILED OPS REPORT"
    r = client.get("/api/terminal/reports")
    assert r.status_code == 200 and "📊 Price Chat" in r.json()["executive"] and "alerts" in r.json() and "x_growth" in r.json()
    with SessionLocal() as db:
        db.add(OwnerAlert(key="digest:trending:source:x", last_sent_at=utcnow(), sent_count=1, last_text="Reddit failing", open=True))
        db.commit()
    r = client.get("/api/system/alerts/feed")
    assert r.status_code == 200 and r.json()["items"]["Trending"][0]["text"] == "Reddit failing"
