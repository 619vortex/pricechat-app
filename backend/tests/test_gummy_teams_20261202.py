"""One team per person (teams.py). TEST FIXTURES: made-up people, a fake Telegram."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.gummy_game import characters, engine as e, league, menu, teams
from app.gummy_game import service as svc
from app.models.gummy_life import BkPlayer, GgPlayer, GgTeam
from tests.test_league_20261202 import MONDAY, NINE, S, Bot, put


def tap(db: Session, bot: Bot, who: str, action: str = "cuddle", uid: int = 5, chat: str = "supergroup", settings: Any = S) -> str:
    with characters.use(who) as c:
        asyncio.run(svc.handle_callback(db, bot, settings, {"id": "1", "data": c.prefix + action, "from": {"id": uid, "first_name": "Ann"},
                                                            "message": {"message_id": 5, "chat": {"id": -100 if chat != "private" else uid, "type": chat}}}))
    return str(bot.last("answer_callback")[1][1])


def points(db: Session, M: Any, uid: int = 5) -> int:
    return int(db.query(M.points).filter(M.tg_user_id == uid).scalar() or 0)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Any:
    now = [NINE + 3600]
    monkeypatch.setattr(svc.time, "time", lambda: now[0])
    return now


def test_the_first_care_is_the_side_and_the_other_bear_is_closed_until_monday(db: Session, clock: Any) -> None:
    put(db)
    bot = Bot()
    assert "TEAM GUMMY now" in tap(db, bot, "gummy")
    assert "TEAM GUMMY this season" in tap(db, bot, "baked") and bot.last("answer_callback")[2]["alert"]
    assert points(db, GgPlayer) > 0 and points(db, BkPlayer) == 0 and db.query(GgTeam).one().team == "gummy"
    assert teams.sizes(db, clock[0]) == {"gummy": 1, "baked": 0}
    assert "Monday" in teams.choose(db, S, 5, "baked", clock[0])
    for action in ("top", "help", "league"):
        tap(db, bot, "baked", action)  # looking is allowed
    clock[0] += 7 * e.DAY
    tap(db, bot, "baked")  # a new season: choose first
    assert "start=league" in bot.last("answer_callback")[2]["url"] and points(db, BkPlayer) == 0
    assert "TEAM BAKED until Sunday" in teams.choose(db, S, 5, "baked", clock[0])
    tap(db, bot, "baked")
    assert points(db, BkPlayer) > 0
    assert "TEAM BAKED this season" in tap(db, bot, "gummy")


def test_staying_keeps_the_side_and_locks_the_new_season(db: Session, clock: Any) -> None:
    put(db)
    bot = Bot()
    tap(db, bot, "gummy")
    clock[0] += 7 * e.DAY
    assert "now, until" not in tap(db, bot, "gummy") and db.query(GgTeam).one().week == teams.week(clock[0])
    assert "Monday" in teams.choose(db, S, 5, "baked", clock[0])


def test_somebody_who_played_both_chooses_and_keeps_what_they_earned(db: Session, clock: Any) -> None:
    put(db)
    for M in (GgPlayer, BkPlayer):
        db.add(M(tg_user_id=5, name="Ann", points=7, data=e.new_player("Ann") | {"points": 7}))
    db.commit()
    bot = Bot()
    assert "one team" in tap(db, bot, "gummy", chat="private") and bot.last("send_message")[1][2][0][0]["callback_data"] == "lg:join:gummy"
    assert points(db, GgPlayer) == 7 and db.query(GgTeam).count() == 0
    asyncio.run(league.handle_callback(db, bot, S, {"id": "1", "data": "lg:join:baked", "from": {"id": 5}, "message": {"message_id": 3, "chat": {"id": 5}}}))
    assert "TEAM BAKED" in bot.last("answer_callback")[1][1]
    tap(db, bot, "baked")
    assert points(db, BkPlayer) > 7 and points(db, GgPlayer) == 7
    asyncio.run(league.command(db, bot, S, 5, False, None, clock[0]))
    assert "You're TEAM BAKED" in bot.last("send_message")[1][1] and "join" not in str(bot.last("send_message")[1][2])


def test_without_the_league_there_are_no_teams(db: Session, clock: Any) -> None:
    put(db)
    bot, off = Bot(), SimpleNamespace(**{**S.__dict__, "league_mode": "off"})
    tap(db, bot, "gummy", settings=off)
    tap(db, bot, "baked", settings=off)
    assert points(db, GgPlayer) and points(db, BkPlayer) and db.query(GgTeam).count() == 0
