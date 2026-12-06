"""The room they live in (home.py, home_art.py). TEST FIXTURES: made-up people, fixed times, a fake Telegram."""

from __future__ import annotations

import asyncio
import json
import random
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.gummy_game import art, characters, home, home_art, menu, pet, teams
from app.gummy_game import engine as e
from app.gummy_game import service as svc
from app.models.gummy_life import GgPlayer, GgTeam
from tests.test_league_20261202 import MONDAY, NINE, S, Bot, put

DAY0 = MONDAY * e.DAY - 4 * 3600  # that Monday, midnight in Dubai


def bear(crowd: float | None = None, at: float = NINE) -> dict[str, Any]:
    g = e.new_state(at, e.Rnd(3))
    pet.ensure(g, True, at)
    home.ensure(g, True, at)
    g["crowd"] = crowd
    return g


def tap(g: dict[str, Any], uid: str, chore: str, now: float, p: dict[str, Any] | None = None) -> dict[str, Any]:
    p = p if p is not None else e.new_player("P" + uid)
    return home.act(g, p, uid, "P" + uid, chore, now, random.Random(1))


def run(g: dict[str, Any], start: float, hours: float) -> list[str]:
    out, t = [], start
    while t < start + hours * 3600:
        t += 600
        out += home.tick(g, t, random.Random(int(t)))
    return out


def test_nobody_cleaning_fills_the_room_and_only_while_he_is_awake() -> None:
    g = bear()
    run(g, NINE, 6)
    assert 3 <= g["home"]["trash"] <= 5
    run(g, NINE + 6 * 3600, 9)
    full = g["home"]["trash"]
    assert full >= home.MOUSE and g["home"]["mouse"] and "🐭" in home.line(g)
    run(g, DAY0 + e.DAY, 7)
    assert g["home"]["trash"] == full  # a night adds nothing
    run(g, DAY0 + e.DAY + 7 * 3600, 16)
    run(g, DAY0 + 2 * e.DAY, 24)
    assert g["home"]["trash"] == home.MAX_TRASH and not g["dead"]


def test_a_long_pause_is_not_made_up_for() -> None:
    g = bear()
    home.tick(g, NINE + 9 * e.DAY, random.Random(1))
    assert g["home"]["trash"] <= home.MAX_TRASH and g["home"]["t"] <= NINE + 9 * e.DAY


def test_a_bigger_crowd_makes_more_mess_and_repairs_need_more_people() -> None:
    assert home._gap(bear(3)) > home._gap(bear(7)) > home._gap(bear(50)) == home.GAP_HOURS[0]
    assert (home.needed(bear(None)), home.needed(bear(3)), home.needed(bear(7))) == (2, 2, 3)


def test_filth_costs_cleanliness_but_never_below_the_floor() -> None:
    g, clean = bear(), bear()
    g["home"]["trash"] = 8
    clean["home"].update(trash=0, next=NINE + 1e6)
    run(g, NINE, 12)
    run(clean, NINE, 12)
    assert pet.FLOOR["hygiene"] <= g["stats"]["hygiene"] < clean["stats"]["hygiene"]


def test_one_tap_is_one_piece_and_the_mouse_leaves() -> None:
    g, p = bear(), e.new_player("Ann")
    g["home"].update(trash=6, mouse=True)
    assert tap(g, "1", "clean", NINE, p)["ok"] and g["home"]["trash"] == 5 and g["home"]["mouse"]
    no = tap(g, "1", "clean", NINE + 60, p)
    assert not no["ok"] and "Somebody else" in no["toast"] and g["home"]["trash"] == 5
    for i in range(2, 5):
        assert tap(g, str(i), "clean", NINE)["ok"]
    assert not g["home"]["mouse"]
    tap(g, "5", "clean", NINE)
    out = tap(g, "6", "clean", NINE)
    assert "potless" in out["toast"] and g["home"]["trash"] == 0 and g["pet"]["react"]["k"] == "cheer"
    assert not tap(g, "7", "clean", NINE)["ok"] and p["points"] == 1 and p["counts"]["clean"] == 1


def test_the_plant_droops_drinks_and_grows_on_watered_days() -> None:
    g = bear()
    g["home"]["water"] = 55.0
    run(g, NINE, 2)
    assert "water" in home.todo(g) and "thirsty" in home.line(g)
    assert tap(g, "1", "water", NINE + 7200)["ok"] and "water" not in home.todo(g)
    for d in range(home.BUDS):
        g["home"].update(n=80, dry=0, tidy=0)
        home._end_day(g, [])
    assert g["home"]["grown"] == 1
    g["home"].update(n=80, dry=3)
    home._end_day(g, [])
    assert g["home"]["grown"] == 1 and g["home"]["buds"] == 0  # nothing is lost either


def test_a_repair_takes_different_people_and_is_mended_overnight() -> None:
    g = bear(7)
    run(g, NINE, 10)
    assert g["home"]["broken"] and "fix" in home.todo(g)
    assert tap(g, "1", "fix", NINE)["ok"] and "done your part" in tap(g, "1", "fix", NINE + 99999)["toast"]
    tap(g, "2", "fix", NINE)
    out = tap(g, "3", "fix", NINE)
    assert "P1, P2, P3" in out["toast"] and g["home"]["broken"] is None
    g["home"]["broken"] = {"kind": "lamp", "by": []}
    home._end_day(g, [])
    assert g["home"]["broken"] is None


def test_tidy_days_need_somebody_to_have_cleaned_and_decorate_for_good() -> None:
    g, said = bear(), []
    g["home"].update(n=90, tidy=90, chores=0)
    home._end_day(g, said)
    assert g["home"]["tidy_days"] == 0 and not said
    for _ in range(16):
        g["home"].update(n=90, tidy=60, chores=1)
        home._end_day(g, said)
    assert len(said) == len(home.DECOR) and home.code(g, NINE)[-1] == "6"
    g["home"].update(n=90, tidy=0, chores=0)
    home._end_day(g, said)
    assert g["home"]["tidy_days"] == 16


def test_meals_leave_rubbish() -> None:
    g, p = bear(), e.new_player("Ann")
    for _ in range(home.EVERY_MEALS):
        pet.after_act(g, p, "1", "Ann", "feed", NINE, [], random.Random(1))
    assert g["home"]["trash"] == 3


@pytest.mark.parametrize("who", ["gummy", "baked"])
def test_the_picture_changes_with_the_room_and_the_message_fits(who: str) -> None:
    with characters.use(who):
        g = bear()
        g["home"].update(trash=8, mouse=True, water=5.0, broken={"kind": "pipe", "by": []}, tidy_days=16)
        lk = pet.look(g, NINE)
        assert len(lk.split("/")) == 10 and lk.endswith(home.code(g, NINE))
        pics = {art.frame(who, 0, "ok", 0, home=c).tobytes() for c in ("", "00-00-0", "30-00-0", "80m00-0", "00-02-0", "00-00l0", "00-00p0", "00-00w0", "00-00-6")}
        assert len(pics) == 9
        for r in ("sweep", "pour", "mend"):
            assert art.frame(who, 0, "ok", 2, react=r, home="30-00-0").size == (art.W, art.W)
        rows = pet.buttons(g, NINE, characters.current().prefix)
        # G1 (owner, 2026-12-04): 🧹 Tidy sits in the care row (red: the room is filthy), 🔧 Fix comes in the row under it only while needed
        assert rows[0][-1]["callback_data"].endswith(":tidy") and rows[0][-1]["style"] == "danger"
        assert [b["callback_data"].split(":")[1] for b in rows[1]] == ["fix"] and rows[1][0]["text"].endswith("0/2")
        g["feed"] = ["x" * 150] * 3
        assert len(pet.caption(g, NINE)) < 1024 and len(home.page(g, "GUMMY")) < 1024
        assert pet.need(g, NINE) == ("tidy", home.WANT[who])
        g["home"]["on"] = False
        assert len(pet.look(g, NINE).split("/")) == 9 and len(pet.buttons(g, NINE, "x:")) == 2 and len(pet.buttons(g, NINE, "x:")[0]) == 3


def test_every_code_is_drawn() -> None:
    g = bear()
    for trash in range(home.MAX_TRASH + 1):
        g["home"]["trash"] = trash
        assert home_art.parse(home.code(g, NINE))["trash"] == trash
    assert len(home_art.SPOTS) == home.MAX_TRASH


def on(**kw: Any) -> Any:
    return SimpleNamespace(**{**vars(S), "gummy_home_mode": "live", "baked_home_mode": "live", **kw})


@pytest.fixture
def room(db: Session, monkeypatch: pytest.MonkeyPatch) -> Session:
    put(db)
    monkeypatch.setattr(svc.time, "time", lambda: NINE + 3600)
    monkeypatch.setattr(svc, "_gif", lambda lk: lk.encode())
    for who in ("gummy", "baked"):
        with characters.use(who):
            row, v, rnd = svc.load(db)
            home.ensure(v["game"], True, NINE)
            svc.save(db, row, v, rnd)
    db.commit()
    return db


def press(db: Session, bot: Bot, who: str, data: str, uid: int = 5) -> str:
    with characters.use(who) as c:
        asyncio.run(svc.handle_callback(db, bot, on(), {"id": "1", "data": c.prefix + data, "from": {"id": uid, "first_name": "Ann"},
                                                        "message": {"message_id": 5, "chat": {"id": -100, "type": "supergroup"}}}))
    return str(bot.last("answer_callback")[1][1])


def test_a_chore_in_the_group_counts_picks_the_side_and_is_closed_to_the_other_team(room: Session) -> None:
    bot = Bot()
    # G1: the first chore asks first (never a silent team), one tap on 🚩 Join says yes, then the chore counts
    assert "Join TEAM GUMMY for this week?" in press(room, bot, "gummy", "clean") and room.query(GgTeam).count() == 0
    assert "TEAM GUMMY until Sunday" in press(room, bot, "gummy", "join")
    assert "Sunday" not in press(room, bot, "gummy", "clean")
    with characters.use("gummy"):
        _, v, _ = svc.load(room)
        day = str(e.day_key(NINE + 3600))
        assert v["game"]["home"]["trash"] == 1 and v["daily"][day]["players"] == ["5"] and v["daily"][day]["actions"] == {"clean": 1}
        assert "5" not in json.dumps(svc.life_view(room)["pet"]["home"]["decorations"]) and "by" not in svc.life_view(room)["pet"]["home"]
    assert room.query(GgTeam).one().team == "gummy" and room.query(GgPlayer).one().points == 1
    assert "TEAM GUMMY this season" in press(room, bot, "baked", "clean")
    with characters.use("baked"):
        assert svc.load(room)[1]["game"]["home"]["trash"] == 2
    assert teams.sizes(room, NINE) == {"gummy": 1, "baked": 0}


def test_off_means_no_chores(room: Session) -> None:
    teams.choose(room, on(), 5, "gummy", NINE + 3600)
    with characters.use("gummy"):
        row, v, rnd = svc.load(room)
        home.ensure(v["game"], False, NINE)
        svc.save(room, row, v, rnd)
        room.commit()
    assert press(room, Bot(), "gummy", "clean") == "Not yet."


def test_the_menu_has_a_room_page(room: Session) -> None:
    with characters.use("gummy"):
        _, v, _ = svc.load(room)
        text, kb = menu.page(room, on(), "room", v["game"], {}, "5", NINE + 3600)
        assert "Tidy days: 0" in text and kb[0][0]["callback_data"] == "gg:m:do:tidy"  # G1: one 🧹 Tidy for rubbish and the plant
        assert any(b["callback_data"] == "gg:m:room" for r in menu.page(room, on(), "home", v["game"], {}, "5", NINE + 3600)[1] for b in r)
