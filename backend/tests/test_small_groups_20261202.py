"""Targets for the people who really come, a retried member count and no ids in the public view. TEST FIXTURES: made-up people, a fake Telegram."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.gummy_game import abilities, characters, duo
from app.gummy_game import engine as e
from app.gummy_game import service as svc
from app.models.exchange import ExSetting
from tests.test_league_20261202 import MONDAY, NINE, put


def daily(*counts: int) -> dict[str, Any]:
    """Caretakers on the days before MONDAY, the last one yesterday."""
    return {str(MONDAY - len(counts) + i): {"players": [str(n) for n in range(c)]} for i, c in enumerate(counts) if c}


def test_the_crowd_is_the_middle_of_the_last_three_whole_days() -> None:
    assert svc.crowd({}, NINE) is None
    assert svc.crowd({"daily": {str(MONDAY): {"players": ["1"]}}}, NINE) is None  # today isn't over
    assert svc.crowd({"daily": daily(90, 4, 8, 6)}, NINE) == 6
    assert svc.crowd({"daily": daily(5, 0, 3)}, NINE) == 3  # nobody came one day


@pytest.mark.parametrize("who", ["gummy", "baked"])
def test_every_target_fits_the_crowd_and_never_passes_the_full_one(who: str) -> None:
    with characters.use(who):
        for d in range(5):
            full = e._mission_for(d)
            small, big = e._mission_for(d, 3.0), e._mission_for(d, 500.0)
            # G1: cooperation missions (people, pairs of kinds, three people within an hour), scaled to the people who come
            assert small["goal"] == {"*people": 3, "*pairs": 2, "*trio": 3}[small["action"]] and str(small["goal"]) in small["text"]
            assert big["goal"] == full["goal"] and big["text"] == full["text"]
        st: dict[str, Any] = {}
        abilities.propose_mission(st, e.Rnd(1), 3.0)
        p = st["proposals"][0]
        assert p["goal"] in (3, 6) and str(p["goal"]) in p["text"]
    assert [e.scaled(260, "boss", c) for c in (None, 0.0, 7.0, 99.0)] == [260, 60, 112, 260]


def test_the_boss_that_comes_has_the_small_groups_hit_points() -> None:
    with characters.use("gummy"):
        g = e.new_state(NINE, e.Rnd(3))
        g["gentle"], g["crowd"] = True, 3.0
        e.tick(g, NINE, e.Rnd(3))
        g["boss_plan"].update(at=NINE + 60, spawned=False)
        e.tick(g, NINE + 120, e.Rnd(3))
        assert g["boss"]["hp"] == g["boss"]["max"] == 60


def test_the_public_view_has_no_ids(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    put(db)
    monkeypatch.setattr(svc.time, "time", lambda: NINE)
    with characters.use("gummy"):
        row, v, rnd = svc.load(db)
        e.tick(v["game"], NINE, rnd)
        v["game"]["mission"]["people"] = ["6359691000"]
        svc.save(db, row, v, rnd)
        db.commit()
        out = svc.life_view(db)
    assert "6359691000" not in json.dumps(out) and set(out["mission"]) == {"day", "text", "goal", "progress", "done"}


def test_a_group_that_was_not_counted_is_tried_again_in_an_hour(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    put(db)
    db.get(ExSetting, "gg_duo").value = {"members": {"gummy": 6000}, "members_day": MONDAY}  # BAKED launched after today's count
    db.commit()
    now, asked = [NINE], []
    monkeypatch.setattr(duo.time, "time", lambda: now[0])

    class Client:
        ok = False

        async def get_chat_member_count(self, chat: int) -> int:
            asked.append(chat)
            if chat == -200 and not self.ok:
                raise RuntimeError("no")
            return 100

    c = Client()
    count = lambda: asyncio.run(duo.count_members(db, c))  # noqa: E731
    count()
    count()
    assert asked == [-100, -200]
    now[0], c.ok = now[0] + 3601, True
    count()
    assert duo.state(db)["members"] == {"gummy": 100, "baked": 100}
    now[0] += 7200
    count()
    assert len(asked) == 4  # once a day when everybody was counted
