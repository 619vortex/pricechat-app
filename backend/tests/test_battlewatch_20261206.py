"""Market Battles monitoring (app/terminal/battlewatch, owner 2026-12-06): the server-side watchdog (posted, pinned, held, late, results,
old calls, independent re-read) and the daily report's seven-day measures. Mocked Telegram and Hyperliquid, in-memory database,
MADE-UP prices and people."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.predictions import PredQuestion, PredVote
from app.predictions import battles, engine, service
from app.terminal import battlewatch as bw
from tests.test_predictions import _reader
from tests.test_predictions_battles import DAY, Bot, Market, _reset, _settle, _vote, _window_prices, prev  # noqa: F401

UTC = timezone.utc
T0 = datetime(2026, 12, 15, 13, 30, tzinfo=UTC)


@pytest.fixture
def live(prev: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(prev, "predictions_battles", "live")
    return prev


def _old_vote(db: Session, key: str, day: date) -> None:
    q = PredQuestion(slot=f"daily:BTC:{day}", kind="daily", qtype="updown", asset="BTC", title="BTC", options=[{"key": "up"}, {"key": "down"}],
                     ref_day=day - timedelta(days=1), settle_day=day, opens_at=datetime.combine(day, datetime.min.time(), tzinfo=UTC),
                     locks_at=datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=20),
                     settles_at=datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(days=1), status="settled", evidence={}, audit=[])
    if db.scalar(select(PredQuestion).where(PredQuestion.slot == q.slot)) is None:
        db.add(q)
        db.commit()
    q = db.scalar(select(PredQuestion).where(PredQuestion.slot == f"daily:BTC:{day}"))
    db.add(PredVote(question_id=q.id, voter_key=key, member_id=None, tg_user_id=None, option="up", via="web",
                    voted_at=datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=14), status="counted"))
    db.commit()


def test_a_healthy_live_battle_has_no_problems_and_its_settlement_rechecks(db: Session, live: Any) -> None:
    bot = Bot()
    reader = _reader({DAY - timedelta(days=1): 60000.0, DAY: 61000.0, DAY + timedelta(days=1): 61000.0})
    mk = Market(_window_prices(DAY, {"xyz:GOLD": 104.0, "xyz:SILVER": 104.0}))
    asyncio.run(engine.tick(db, live, bot, T0, reader, minutes=mk.minutes, battle_oracle=mk.oracle))
    q = db.scalar(select(PredQuestion).where(PredQuestion.qtype == "battle"))
    assert q.tg_message_id and (q.evidence or {}).get("pin", {}).get("pinned_at")
    assert bw.problems(db, T0 + timedelta(minutes=15), live) == []
    _vote(db, q, "tg:1", "metals")
    w = battles.window(DAY)
    for at in (w["locks_at"], *[t + timedelta(minutes=dt) for t in (w["start"], w["end"]) for dt in (1, 2, 12)]):
        mk.now = at
        asyncio.run(engine.tick(db, live, bot, at, reader, minutes=mk.minutes, battle_oracle=mk.oracle))
    db.refresh(q)
    assert q.status == "settled" and q.outcome == "metals"
    rc = bw.recheck(q, mk.now, minutes=mk.minutes)
    assert rc["ok"] and rc["prices"] == 26 and rc["diff"] == []
    assert bw.problems(db, mk.now + timedelta(minutes=5), live) == []


def test_a_re_read_that_disagrees_is_reported_never_changed(db: Session, live: Any) -> None:
    q = battles.make_battle(DAY)
    db.add(q)
    db.commit()
    mk = Market(_window_prices(DAY, {"BTC": 103.0}))
    q.status = "locked"
    db.commit()
    assert _settle(db, q, mk) == "settled"
    other = Market(_window_prices(DAY, {"BTC": 103.5}))  # Hyperliquid now says something else for the end snapshot
    rc = bw.recheck(q, mk.now, minutes=other.minutes)
    assert not rc["ok"] and any("end BTC" in d for d in rc["diff"])
    q.evidence = {**q.evidence, "recheck": rc}
    db.commit()
    keys = [k for k, _ in bw.problems(db, mk.now, live)]
    assert f"battles:recheck:{q.id}" in keys and q.outcome == "crypto"  # reported, the result untouched


def test_missing_unposted_held_late_and_old_calls_are_flagged(db: Session, live: Any) -> None:
    at = T0 + timedelta(minutes=20)
    assert [k for k, _ in bw.problems(db, at, live)] == [f"battles:missing:{DAY}"]
    q = battles.make_battle(DAY)
    db.add(q)
    db.commit()
    assert [k for k, _ in bw.problems(db, at, live)] == [f"battles:unposted:{q.id}"]
    q.tg_chat, q.tg_message_id = "@testgroup", 7
    db.commit()
    assert [k for k, _ in bw.problems(db, at, live)] == [f"battles:unpinned:{q.id}"]
    q.status = "locked"
    db.commit()
    late = service._aware(q.settles_at) + timedelta(hours=1)
    assert f"battles:late:{q.id}" in [k for k, _ in bw.problems(db, late, live)]
    service._audit(q, "system", "held", late, reason="oracle gap xyz:JPY")
    q.status = "held"
    db.commit()
    held = dict(bw.problems(db, late, live))
    assert "oracle gap xyz:JPY" in held[f"battles:held:{q.id}"]
    old = PredQuestion(slot="daily:BTC:2026-12-15", kind="daily", qtype="updown", asset="BTC", title="BTC", options=[], ref_day=DAY,
                       settle_day=DAY + timedelta(days=1), opens_at=T0, locks_at=T0 + timedelta(hours=6), settles_at=T0 + timedelta(days=1),
                       status="open", evidence={}, audit=[], tg_chat="@testgroup", tg_message_id=9)
    db.add(old)
    db.commit()
    assert f"battles:oldpost:{old.id}" in [k for k, _ in bw.problems(db, late, live)]


def test_preview_or_off_never_alerts(db: Session, prev: Any) -> None:
    assert bw.problems(db, T0 + timedelta(minutes=20), prev) == []


def test_watch_sends_each_alert_once(db: Session, live: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app import alerts

    sent: list[str] = []
    seen: set[str] = set()

    async def notify(db: Session, key: str, text: str, **kw: Any) -> bool:
        if key in seen:
            return False
        seen.add(key)
        sent.append(text)
        return True

    monkeypatch.setattr(alerts, "notify_owner", notify)
    at = T0 + timedelta(minutes=20)
    assert asyncio.run(bw.watch(db, at, live))["alerts"] == 1
    assert asyncio.run(bw.watch(db, at + timedelta(minutes=10), live))["alerts"] == 0
    assert "wasn't opened" in sent[0] or "was not opened" in sent[0]


def test_daily_report_measures_players_new_returning_old_game_sectors_and_settlement(db: Session, live: Any) -> None:
    for i, key in enumerate(("tg:1", "tg:2", "tg:3")):
        _old_vote(db, key, bw.SWITCH - timedelta(days=1 + i))  # three old-game players in the week before the switch
    d1 = date(2026, 12, 7)
    q1 = battles.make_battle(d1)
    db.add(q1)
    db.commit()
    for key, opt in (("tg:1", "crypto"), ("tg:9", "usd")):
        db.add(PredVote(question_id=q1.id, voter_key=key, member_id=None, tg_user_id=None, option=opt, via="telegram",
                        voted_at=datetime(2026, 12, 7, 14, tzinfo=UTC), status="counted"))
    d2 = date(2026, 12, 8)
    q2 = battles.make_battle(d2)
    db.add(q2)
    db.commit()
    for key, opt in (("tg:1", "crypto"), ("tg:9", "crypto"), ("tg:5", "metals")):
        db.add(PredVote(question_id=q2.id, voter_key=key, member_id=None, tg_user_id=None, option=opt, via="telegram",
                        voted_at=datetime(2026, 12, 8, 14, tzinfo=UTC), status="counted"))
    db.commit()
    now = datetime(2026, 12, 9, 8, 0, tzinfo=UTC)
    m = bw.measures(db, now)
    y = m["daily"][-1]
    assert y == {"day": "2026-12-08", "players": 3, "new": 1, "returning": 2, "from_old_game": 1, "first_game_ever": 1}
    assert m["battle_avg"] == 2.5 and m["old_avg"] == 1.0 and m["battle_unique"] == 3 and m["old_unique"] == 3
    assert m["sectors"][0][0] == "Crypto" and round(m["sectors"][0][2], 2) == 0.6
    text = "\n".join(bw.report_lines(db, now, live))
    assert "yesterday 3 players" in text and "Crypto 60%" in text and "old game 1.0" in text
    assert "12-07" in text and "missing posted/pinned" in text
