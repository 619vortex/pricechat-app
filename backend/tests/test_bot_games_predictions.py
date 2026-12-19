"""Market Battles in Telegram (QA 2026-12-08, owner approved): with battles live the retired higher / lower game is gone from /players,
/results, /streak; /remind and the Results toggle work for battles; /leaderboard honours /anonymous; /stats shows only achievements a battle
can earn; /predict offers special battles; My stats after a first pick; a void battle says "Battle void" once. Fakes only."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.models.predictions import PredQuestion, PredTgUser, PredVote
from app.predictions import battles, community, engine, rules, service
from app.predictions import telegram as tg
from tests.test_predictions import _member, _reader
from tests.test_predictions_battles import Bot, Market, _battle, _cqb, _lock, _settle, _vote, _window_prices

UTC = timezone.utc


@pytest.fixture(autouse=True)
def _reset() -> None:
    service._catalog_ok = False
    tg._taps.clear()
    tg._launched.add("@testgroup")


@pytest.fixture
def live(monkeypatch: pytest.MonkeyPatch) -> Any:
    s = get_settings()
    monkeypatch.setattr(s, "predictions_mode", "live")
    monkeypatch.setattr(s, "predictions_group", "@testgroup")
    monkeypatch.setattr(s, "predictions_preview_chat", "-1009")
    monkeypatch.setattr(s, "predictions_preview_members", "Owner")
    monkeypatch.setattr(s, "predictions_battles", "live")
    monkeypatch.setattr(s, "predictions_multi_mode", "off")
    return s


def _cmd(db: Session, bot: Any, s: Any, text: str, uid: int = 501, group: bool = False, now: datetime | None = None, author: str = "Ann") -> str:
    chat = -100777 if group else uid
    n = len(bot.sent)
    assert asyncio.run(tg.handle_command(db, bot, s, chat, uid, text, group, reply_to=9 if group else None, author=author, now=now))
    new = bot.sent[n:]
    assert len(new) == 1
    return str(new[0][1].get("text") or new[0][1].get("caption"))


def _void_battle(db: Session, d: date) -> PredQuestion:
    q = _battle(db, d)
    _vote(db, q, "tg:1", "crypto")
    _lock(db, q)
    missing = {(c, battles.window(d)["start"]) for c in ("xyz:GOLD", "xyz:CL", "xyz:SP500")}
    mk = Market(_window_prices(d, {}), missing=missing)
    for _name, at in sorted(battles.snapshot_times(q).items(), key=lambda kv: kv[1]):
        for dt in (1, 2, 12, 60 * 6 + 1):
            mk.now = at + timedelta(minutes=dt)
            if q.status == "locked":
                battles.try_settle(db, q, mk.now, mk.minutes, mk.oracle)
    assert q.status == "void"
    return q


def test_players_lists_the_battle_players_not_the_retired_call(db: Session, live: Any) -> None:
    bot = Bot()
    now = datetime(2026, 12, 8, 14, 0, tzinfo=UTC)
    assert "No Market Battle is open" in _cmd(db, bot, live, "/players", now=now)
    q = _battle(db, date(2026, 12, 8))
    for k in range(3):
        _vote(db, q, f"tg:{700 + k}", "crypto", now)
    db.add(service.make_daily("BTC", date(2026, 12, 8), 60000.0))  # an old daily call the engine still makes for the Passport
    db.commit()
    text = _cmd(db, bot, live, "/players", now=now)
    assert text.startswith("⚔️ <b>") and "players</b>" in text and "<b>3</b> players" in text
    assert "daily call" not in text and "Today's players" not in text


def test_results_shows_battle_results_only_and_void_once(db: Session, live: Any) -> None:
    bot = Bot()
    old = service.make_daily("BTC", date(2026, 12, 7), 60000.0)
    db.add(old)
    db.commit()
    old.status, old.outcome, old.settle_price, old.settled_at = "settled", "up", 61000.0, datetime(2026, 12, 8, 0, 5, tzinfo=UTC)
    db.commit()
    assert _cmd(db, bot, live, "/results", now=datetime(2026, 12, 8, 14, 0, tzinfo=UTC)) == "No Market Battle has a result yet."
    _void_battle(db, date(2026, 12, 15))
    text = _cmd(db, bot, live, "/results", now=datetime(2026, 12, 17, 14, 0, tzinfo=UTC))
    assert "Latest battle results" in text and "Bitcoin closed" not in text
    assert text.count("Battle void") == 1


def test_void_battle_says_battle_void_once(db: Session, live: Any) -> None:
    q = _void_battle(db, date(2026, 12, 15))
    line = tg.battle_result_line(db, q)
    assert line.startswith("Battle void: 3 markets") and line.count("Battle void") == 1 and ". No XP for it." in line
    text = community.battle_results_text(db, q)
    assert "Void: 3 markets" in text and "Battle void" not in text


def test_remind_sends_the_battle_reminder(db: Session, live: Any) -> None:
    bot = Bot()
    now = datetime(2026, 12, 8, 14, 0, tzinfo=UTC)
    text = _cmd(db, bot, live, "/remind on", uid=601, now=now)
    assert "Reminders on: 30 minutes before the Market Battle's voting closes" in text
    reader = _reader({date(2026, 12, 7): 60000.0, date(2026, 12, 8): 61000.0})
    none: dict[str, Any] = {"minutes": lambda c, a: [], "battle_oracle": lambda c: {}}
    asyncio.run(engine.tick(db, live, bot, datetime(2026, 12, 8, 13, 30, tzinfo=UTC), reader, **none))
    q = db.scalar(select(PredQuestion).where(PredQuestion.qtype == "battle"))
    bot.sent.clear()
    lock = service._aware(q.locks_at)
    for t in (lock - timedelta(minutes=31), lock - timedelta(minutes=30), lock - timedelta(minutes=29), lock - timedelta(minutes=5)):
        asyncio.run(engine.tick(db, live, bot, t, reader, **none))
    dms = [x for k, x in bot.sent if x["chat"] == 601]
    assert len(dms) == 1 and "haven't picked yet" in dms[0]["text"]  # exactly one, 30 minutes before the lock
    assert dms[0]["buttons"][0][0]["callback_data"] == f"pd:b:{q.id}:crypto" and "Stop reminders" in dms[0]["buttons"][-1][0]["text"]


def test_results_toggle_sends_the_private_battle_result(db: Session, live: Any) -> None:
    bot = Bot()
    _cmd(db, bot, live, "/stats", uid=602, now=datetime(2026, 12, 8, 14, 0, tzinfo=UTC))
    assert any("Results" in b["text"] for b in bot.sent[-1][1]["buttons"][1])
    d = date(2026, 12, 15)
    q = _battle(db, d)
    tu = db.scalar(select(PredTgUser).where(PredTgUser.tg_user_id == 602))
    tu.results_dm, tu.dm_ok = True, True
    db.add(PredVote(question_id=q.id, voter_key="tg:602", tg_user_id=602, option="metals", via="telegram",
                    voted_at=service._aware(q.opens_at), status="counted"))
    db.commit()
    _lock(db, q)
    mk = Market(_window_prices(d, {"xyz:GOLD": 104.0, "xyz:SILVER": 104.0}))
    bot.sent.clear()
    reader = _reader({})
    for _name, at in sorted(battles.snapshot_times(q).items(), key=lambda kv: kv[1]):
        for dt in (1, 2, 12):
            mk.now = at + timedelta(minutes=dt)
            asyncio.run(engine.tick(db, live, bot, mk.now, reader, minutes=mk.minutes, battle_oracle=mk.oracle))
    db.refresh(q)
    dms = [x for k, x in bot.sent if x["chat"] == 602]
    assert q.status == "settled" and len(dms) == 1
    assert dms[0]["text"].startswith("✅ Right: you picked") and "Precious Metals" in dms[0]["text"] and "🏁" in dms[0]["text"]


def test_streak_counts_battles_only(db: Session, live: Any) -> None:
    bot = Bot()
    m, _ = _member(db, "mixy")
    for i, d in enumerate((date(2026, 11, 30), date(2026, 12, 1), date(2026, 12, 2))):
        old = service.make_daily("BTC", d, 60000.0)
        db.add(old)
        db.commit()
        db.add(PredVote(question_id=old.id, voter_key=f"m:{m.id}", member_id=m.id, option="up", via="web",
                        voted_at=service._aware(old.opens_at), status="counted"))
        old.status, old.outcome, old.settled_at = "settled", "up", datetime(2026, 12, 3 + i, tzinfo=UTC)
        db.commit()
    from app.models.members import LinkedIdentity

    from app.db.base import utcnow

    db.add(LinkedIdentity(member_id=m.id, platform="telegram", platform_user_id="811", status="active", verified_at=utcnow()))
    db.commit()
    assert service.member_for_tg(db, 811).id == m.id and service.stats(db, service.Voter(member=m))["streak"] == 3  # the old, mixed count
    text = _cmd(db, bot, live, "/streak", uid=811, now=datetime(2026, 12, 8, 14, 0, tzinfo=UTC), author="Mixy")
    assert "battle streak</b>: 0 right in a row · best 0" in text  # three old calls right: not a battle streak


def test_leaderboard_hides_anonymous_players(db: Session, live: Any) -> None:
    bot = Bot()
    d0 = date(2026, 12, 7)
    for d in (d0, d0 + timedelta(days=1), d0 + timedelta(days=2)):
        q = _battle(db, d)
        db.add(PredVote(question_id=q.id, voter_key="tg:801", tg_user_id=801, option="crypto", via="telegram",
                        voted_at=service._aware(q.opens_at), status="counted"))
        db.commit()
        _lock(db, q)
        assert _settle(db, q, Market(_window_prices(d, {"BTC": 110.0}))) == "settled"
    db.add(PredTgUser(tg_user_id=801, first_name="Zed", anonymous=True))
    db.commit()
    at = datetime(2026, 12, 11, 22, 0, tzinfo=UTC)
    for group in (False, True):
        text = _cmd(db, bot, live, "/leaderboard", group=group, now=at)
        assert "1. Anonymous · 75 pts · 3/3" in text and "Zed" not in text
    db.scalar(select(PredTgUser).where(PredTgUser.tg_user_id == 801)).anonymous = False
    db.commit()
    assert "1. Zed · 75 pts" in _cmd(db, bot, live, "/leaderboard", now=at)  # named again once they choose it


def test_stats_shows_only_achievements_battles_can_earn(db: Session, live: Any) -> None:
    bot = Bot()
    text = _cmd(db, bot, live, "/stats", uid=802, now=datetime(2026, 12, 8, 14, 0, tzinfo=UTC))
    assert "Achievements (0 of 2)" in text and "First Call" in text and "Against the Crowd" in text
    for gone in ("Hat-trick", "Sharp Kiwi", "Oracle Kiwi", "Perfect Week", "Regular"):
        assert gone not in text
    assert "under 15% of players" in text  # the text matches the battle rule (rules.BATTLE_CONTRARIAN_SHARE)
    assert rules.BATTLE_CONTRARIAN_SHARE == 0.15


def test_predict_in_private_offers_the_special_battle(db: Session, live: Any) -> None:
    bot = Bot()
    now = datetime(2026, 12, 8, 14, 0, tzinfo=UTC)
    sp = battles.start_special(db, "btc_gold", now, settings=live)
    text = _cmd(db, bot, live, "/predict", now=now)
    assert "No Market Battle is open" not in text and sp.title in text
    assert bot.sent[-1][1]["buttons"][0][0]["callback_data"].startswith(f"pd:b:{sp.id}:")
    q = _battle(db, date(2026, 12, 8))
    _cmd(db, bot, live, "/predict", now=now)
    btns = bot.sent[-1][1]["buttons"]
    assert btns[0][0]["callback_data"] == f"pd:b:{q.id}:crypto"  # the main battle first
    assert any(b["callback_data"].startswith(f"pd:b:{sp.id}:") for row in btns for b in row)
    assert [b["callback_data"] for b in btns[-1]] == ["pd:bs", "pd:br"]  # one My stats / Rules row


def test_my_stats_right_after_a_first_pick(db: Session, live: Any) -> None:
    bot = Bot()
    q = _battle(db, date(2026, 12, 8))
    t = datetime(2026, 12, 8, 14, 0, tzinfo=UTC)
    asyncio.run(tg.handle_callback(db, bot, live, _cqb(f"pd:b:{q.id}:crypto", 901, "@testgroup"), t))
    asyncio.run(tg.handle_callback(db, bot, live, _cqb("pd:bs", 901, "@testgroup"), t))
    assert bot.answers[-1][0].startswith("⚔️ Your pick is in:") and "Crypto" in bot.answers[-1][0]
    asyncio.run(tg.handle_callback(db, bot, live, _cqb("pd:bs", 902, "@testgroup"), t))
    assert bot.answers[-1][0].startswith("No battles yet")  # somebody who hasn't picked
