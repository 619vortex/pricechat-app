"""/gummy and /baked where members type them (QA 2026-12-08): /gummy answers in GUMMY's own group (@thegummyonsolana) as /baked does in
BAKED's; the League rules say how sides are really picked (a one-tap Join). Fake Telegram; community group id -100."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import characters, league
from app.gummy_game import service as svc
from app.models.exchange import ExSetting
from tests.test_league_20261202 import S, Bot, game

COMMUNITY, GUMMY_GROUP, BAKED_GROUP = -100, -300, -200


@pytest.fixture
def where(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    for who, chat in (("gummy", GUMMY_GROUP), ("baked", BAKED_GROUP)):
        c = characters.get(who)
        db.merge(ExSetting(key=c.state_key, value={"game": game(), "msg": {"chat": chat, "id": 5, "link": f"https://t.me/{who}/5"}}, updated_at=utcnow()))
    db.commit()
    monkeypatch.setattr("app.community.reconnect.community_ids", lambda db: (COMMUNITY, {COMMUNITY}))


def cmd(db: Session, who: str, chat: int, user: int = 5) -> Bot:
    bot = Bot()
    with characters.use(who):
        asyncio.run(svc.handle_command(db, bot, S, chat, user, chat < 0, 77))
    return bot


def test_gummy_answers_in_his_own_group(db: Session, where: None) -> None:
    assert "right here" in cmd(db, "gummy", GUMMY_GROUP).last("send_message")[1][1]


def test_baked_still_answers_in_his_own_group(db: Session, where: None) -> None:
    assert "right here" in cmd(db, "baked", BAKED_GROUP).last("send_message")[1][1]


def test_gummy_in_the_community_still_links_to_his_group(db: Session, where: None) -> None:
    assert "https://t.me/gummy/5" in cmd(db, "gummy", COMMUNITY).last("send_message")[1][1]


def test_both_stay_silent_in_other_groups(db: Session, where: None) -> None:
    assert cmd(db, "baked", -999).calls == [] and cmd(db, "gummy", -999).calls == []
    assert cmd(db, "gummy", BAKED_GROUP).calls == []  # GUMMY's command is not answered in BAKED's group


def test_league_rules_say_sides_are_picked_with_join() -> None:
    assert "first care picks your side" not in league.SEASON_RULES
    assert "Tap Join" in league.SEASON_RULES
