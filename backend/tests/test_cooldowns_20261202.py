"""Every kind of care has its own rest (engine.cooldown), one person at a time, and the person sees it. TEST FIXTURES: made-up people."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.gummy_game import characters, engine, goals, menu, pet, teams
from app.gummy_game import service as svc
from tests.test_league_20261202 import S, Bot, put


def test_both_bears_have_a_rest_for_every_kind_of_care() -> None:
    for f in ("rules", "baked_rules"):
        r = json.loads((Path(engine.__file__).parent / f"{f}.json").read_text(encoding="utf-8"))
        assert set(r["cooldowns"]) == set(r["actions"]) - {"revive"} and all(3 <= m <= 15 for m in r["cooldowns"].values())


@pytest.mark.parametrize("who", ["gummy", "baked"])
def test_each_waits_its_own_time_and_only_for_the_one_who_did_it(who: str) -> None:
    with characters.use(who):
        p, t = engine.new_player("Ann"), 1_000_000.0
        for a in pet.CARE:
            p["last"][a] = t
            cd = engine.cooldown(a)
            assert engine.waiting(p, a, t + cd - 1) == 1 and engine.waiting(p, a, t + cd) == 0 and engine.waiting({}, a, t) == 0 and engine.waiting(None, a, t) == 0
        p["last"]["revive"] = t
        assert engine.waiting(p, "revive", t + 1) == 0
    assert (engine.left(45), engine.left(200), engine.left(0.4)) == ("45 s", "3:20 min", "1 s")


def tap(db: Session, bot: Bot, action: str, uid: int = 9) -> Any:
    asyncio.run(svc.handle_callback(db, bot, S, {"id": "1", "data": characters.current().prefix + action, "from": {"id": uid, "first_name": "Ann"},
                                                 "message": {"message_id": 5, "chat": {"id": uid, "type": "private"}}}))
    return bot.last("answer_callback")


@pytest.mark.parametrize("who", ["gummy", "baked"])
def test_the_popup_says_how_long_and_what_else_is_ready(db: Session, who: str) -> None:
    put(db)
    bot = Bot()
    with characters.use(who):
        teams.choose(db, S, 9, who, time.time())  # G1: the team is joined first, with one tap
        first = tap(db, bot, "cuddle")
        assert first[1][1].count("\n") == 0 and "Again in" not in first[1][1]  # G1: one short line, nothing else
        again = tap(db, bot, "cuddle")
        assert "Ready now:" in again[1][1] and " min" in again[1][1] and len(again[1][1]) <= 200 and again[2].get("alert") is True
        assert engine.RULES["actions"]["cuddle"]["label"] not in again[1][1].split("Ready now:")[1]
        ps, _ = svc.players(db)
        assert ps["9"]["counts"]["cuddle"] == 1  # the second one did nothing
        _, v, _ = svc.load(db)
        g, now = v["game"], time.time()
        text, kb = menu.page(db, S, "care", g, ps, "9", now)
        assert "1 of 8 resting" in text and any(b["text"].startswith("⏳ 5m") for r in kb for b in r)
        assert "Everything is ready" in menu.page(db, S, "care", g, ps, "77", now)[0]  # somebody else
        assert not any("⏳" in b["text"] for r in pet.buttons(g, now, "x:") for b in r)  # the shared message shows nobody's
        for k in ("care", "how"):
            assert len(menu.page(db, S, k, g, ps, "9", now)[0]) < 1024


def test_the_goals_panel_shows_what_rests(db: Session) -> None:
    put(db)
    with characters.use("gummy"):
        _, v, _ = svc.load(db)
        now, p = time.time(), engine.new_player("Ann")
        g = goals.ensure(v["game"], p, "9", now)
        a = next(iter(g["need"]))
        p["last"][a] = now
        _, kb = goals.panel(db, SimpleNamespace(**vars(S)), v["game"], p, "9", now)
        assert any(b["text"].startswith("⏳") and b["callback_data"] == "gg:" + a for r in kb for b in r)
