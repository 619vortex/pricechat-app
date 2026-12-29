"""GUMMY's abilities and Admin › GUMMY Brain (owner, 2026-12-02). TEST FIXTURES: made-up state and caretakers, fixed clocks."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.gummy_game import abilities, brain, story
from app.gummy_game import engine as e
from app.gummy_game import service as svc
from tests.test_gummy_story_20261202 import LIVE, SHADOW, PollBot, at, run_day, state


def test_goals_are_set_in_the_morning_and_judged_at_night() -> None:
    v, rnd = state()
    st: dict[str, Any] = {}
    line = abilities.set_goals(st, v["game"], rnd)
    assert line.startswith("🎯 Today's goals:") and len(st["goals"]["keys"]) == 3
    verdict = abilities.judge_goals(st, v["game"])
    assert verdict.startswith("🎯 Goals:") and abilities.judge_goals(st, v["game"]) is None  # once


def test_a_mission_proposal_only_becomes_a_mission_when_approved(db: Session) -> None:
    v, rnd = state()
    st: dict[str, Any] = {}
    assert "proposes a mission" in abilities.propose_mission(st, rnd)
    assert abilities.apply_approved_mission(st, v["game"]) is None  # not approved: nothing changes
    st["proposals"][0]["status"] = "approved"
    line = abilities.apply_approved_mission(st, v["game"])
    assert line and v["game"]["mission"]["key"] == "gummy" and st["proposals"][0]["status"] == "used"


def test_live_day_includes_goals_proposal_challenge_and_verdict(db: Session) -> None:
    v, outs = run_day(db, LIVE, PollBot(), [7.1, 9.1, 12.1, 21.1])
    feed = [x for o in outs for x in o["feed"]]
    assert any(x.startswith("🎯 Today's goals") for x in feed) and any("proposes a mission" in x for x in feed)
    assert any(x.startswith("🎲") for x in feed) and any(x.startswith("🎯 Goals:") for x in feed)
    assert all("buy" not in x.lower().split() for x in feed)  # free challenges only


def test_celebrations_name_only_consenting_friends(db: Session) -> None:
    from app.members import service
    from app.models.gummy_life import GgPlayer

    friend = service.create_member(db)
    other = service.create_member(db)
    db.add(GgPlayer(tg_user_id=1, name="Ann", member_id=friend.id, data={"friend": True}))
    db.add(GgPlayer(tg_user_id=2, name="Bob", member_id=other.id, data={}))
    db.commit()
    st: dict[str, Any] = {}
    assert abilities.celebrate_evolutions(db, st) == []  # first look: just remembers ranks
    friend.rank_level, other.rank_level = 3, 3
    db.commit()
    lines = abilities.celebrate_evolutions(db, st)
    assert len(lines) == 1 and "Ann" in lines[0] and "Bob" not in lines[0]


def test_the_card_is_a_picture() -> None:
    v, rnd = state()
    png = abilities.card_png({"job": story.JOBS[0], "adventure": story.ADVENTURES[0], "diary": ["Dear diary: test line."]}, v["game"])
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


# --- GUMMY Brain -------------------------------------------------------------------------------------------------------------------


def test_brain_overview_and_overrides(db: Session, tmp_path: Any) -> None:
    s = SimpleNamespace(gummy_life_mode="live", gummy_story_mode="shadow", gummy_wallet_mode="off", secrets_file=str(tmp_path / "none"),
                        members_public_url="https://example.test")
    ov = brain.overview(db, s)
    assert ov["modes"] == {"game": "live", "story": "shadow", "wallet": "off"} and len(ov["upcoming"]) == len(brain.SCHEDULE)
    brain.set_override(db, "job", "dj")
    brain.set_override(db, "diary", "Dear diary: the nurses let me choose today. Bad idea.")
    with pytest.raises(ValueError):
        brain.set_override(db, "diary", "Buy now, 100 percent up")
    with pytest.raises(ValueError):
        brain.set_override(db, "job", "astronaut")
    assert brain.overview(db, s)["overrides"] == {"job": "dj", "diary": "Dear diary: the nurses let me choose today. Bad idea."}
    brain.memory(db, add="once ate a whole pizza box")
    assert "once ate a whole pizza box" in brain.overview(db, s)["memory"]
    brain.pause(db, True)
    assert brain.overview(db, s)["paused"] is True


def test_overrides_are_used_at_the_next_step_and_pause_stops_the_story(db: Session) -> None:
    v, rnd = state()
    v["story"] = {"day": None, "done": [], "diary": [], "memory": [], "ambition": None, "friends": {}, "jobs": [],
                  "overrides": {"job": "chef", "diary": "Dear diary: an admin wrote this. I approve."}}
    e.tick(v["game"], at(9.1), rnd)
    out = asyncio.run(story.tick(db, PollBot(), LIVE, v, rnd, at(9.1)))
    assert out["feed"][0] == "📔 Dear diary: an admin wrote this. I approve." and v["story"]["job"]["key"] == "chef"
    v["story"]["paused"] = True
    assert asyncio.run(story.tick(db, PollBot(), LIVE, v, rnd, at(23.1))) == {"feed": [], "big": []}


def test_brain_api_is_behind_the_admin_login(client: Any) -> None:
    from app.security.admin_auth import is_public

    assert not is_public("GET", "/api/gummy-brain") and not is_public("POST", "/api/gummy-brain/override")
    assert is_public("GET", "/api/earn/gummy/card.png")
