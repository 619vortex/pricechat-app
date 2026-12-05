"""Shared bear XP, permanent levels and the care menus (owner, 2026-12-05; preview artifact deebbb27): the main row stays Feed · Play · Wash ·
Tidy, each opens choices on the shared message, XP is the need a tap really filled, levels never go back, both bears have the same numbers.
TEST FIXTURES: made-up people, fixed times, a fake Telegram."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.gummy_game import care, characters, home, levels, pet, pixel_art, teams
from app.gummy_game import engine as e
from app.gummy_game import levels_words as LW
from app.gummy_game import service as svc
from app.models.gummy_life import GgTeam
from tests.test_league_20261202 import NINE, S, Bot, put

BEARS = ("gummy", "baked")
SL = SimpleNamespace(**vars(S), bear_levels_mode="live")


def bear(at: float = NINE, stage: int = 0, evo: float = 0) -> dict[str, Any]:
    g = e.new_state(at, e.Rnd(3))
    pet.ensure(g, True, at)
    home.ensure(g, True, at)
    g.update(stage=stage, evo_xp=evo)
    levels.ensure(g, True, at)
    g["stats"].update(food=50, happy=50, hygiene=50, affection=50, health=80, energy=80)
    g["home"].update(trash=0, water=90.0)
    return g


# --- the numbers ---------------------------------------------------------------------------------------------------------------------------


def test_the_level_curve_grows_and_matches_the_preview() -> None:
    assert [levels.curve(n) for n in (1, 2, 3)] == [120, 184, 256]
    assert (levels.total(10), levels.total(15), levels.total(20)) == (4056, 10416, 19046)
    assert max(levels.curve(n) for n in range(1, 40)) - levels.curve(14) == 50 * (39 - 14)  # a gentle tail: never much over a week a level
    assert levels.level_of(0)[0] == 1 and levels.level_of(119.9)[0] == 1 and levels.level_of(120)[0] == 2
    steps = [levels.curve(n) for n in range(1, 30)]
    assert steps == sorted(steps) and len(set(steps)) == len(steps)  # every level costs more than the last


def test_xp_is_half_the_need_really_filled_and_nothing_when_he_was_full() -> None:
    before = {"food": 50, "happy": 95, "hygiene": 50, "affection": 50}
    assert levels.care_xp(before, {**before, "food": 80}) == 15
    assert levels.care_xp(before, {**before, "happy": 100}) == 0  # mood was already full
    assert levels.care_xp({**before, "food": 85}, {**before, "food": 100}) == 8  # only what fit counts (15 → 7.5)
    assert levels.care_xp(before, {**before, "hygiene": 40}) == 0  # a cost alone: no XP, never negative
    assert levels.care_xp(before, {**before, "food": 80, "hygiene": 42}) == 11  # what it really did: +30 food, −8 clean


def test_both_bears_have_the_same_numbers_and_their_own_words() -> None:
    assert sorted(care.LIKES["gummy"].values()) == sorted(care.LIKES["baked"].values())
    assert care.LIKES["gummy"]["dance"] == care.LIKES["baked"]["puzzle"] and care.LIKES["gummy"]["puzzle"] == care.LIKES["baked"]["dance"]
    for k in care.OPTIONS:
        g, b = LW.OPTIONS[k]["gummy"], LW.OPTIONS[k]["baked"]
        assert g[3] != b[3] and "{n}" in g[3] and "{n}" in b[3]
    per_menu = {m: [k for k, o in care.OPTIONS.items() if o["menu"] == m] for m in ("feed", "play", "wash")}
    assert len(per_menu["feed"]) == 6 and len(per_menu["play"]) == 6 and "cuddle" in per_menu["play"] and len(per_menu["wash"]) == 4
    with characters.use("gummy"):
        ge = {k: care.effects(k) for k in care.OPTIONS}
    with characters.use("baked"):
        be = {k: care.effects(k) for k in care.OPTIONS}
    assert sum(sum(v.values()) for v in ge.values()) == sum(sum(v.values()) for v in be.values())  # mirrored likes: no bear is ahead


def test_switching_on_keeps_his_form_and_gives_the_matching_level() -> None:
    assert levels.level(bear()) == 1
    g = bear(stage=2, evo=1750)  # halfway between the old 1,000 and 2,500
    assert levels.level(g) in range(6, 10) and levels.stage_for(g) == 2
    assert g["levels"]["from"] == {"stage": 2, "evo_xp": 1750} and "shades" in g["pet"]["wardrobe"]  # level 4's outfit is already his
    g4 = bear(stage=4, evo=5600)
    assert levels.level(g4) >= 15 and levels.stage_for(g4) == 4
    levels.ensure(g, False, NINE)
    assert not levels.on(g) and g["stage"] == 2
    levels.ensure(g, True, NINE)
    assert levels.on(g) and levels.level(g) in range(6, 10)  # switching back on changes nothing


def test_a_new_level_announces_itself_unlocks_and_shows_on_the_picture() -> None:
    with characters.use("gummy"):
        g = bear()
        g["last_tick"] = NINE
        out: list[str] = []
        levels.add(g, levels.total(3) + 5, out, NINE)
        assert g["stage"] == 1 and any(x.startswith("🌟 EVOLUTION! Level 3") for x in out) and any(x.startswith("🎉 LEVEL 2!") for x in out)
        assert not any("evolved into" in x.lower() and not x.startswith("🌟") for x in out[2:])  # no second evolution line
        m = levels.moment(g, NINE)
        assert m and m["lv"] == 3 and m["evo"]
        code = levels.code(g, NINE)
        assert code.startswith("3.") and ".e3." in code and levels.parse(code)["moment"] == ("e", 3)
        assert levels.moment(g, NINE + levels.MOMENT_SECONDS + 1) is None


def test_mission_xp_still_counts_and_points_no_longer_feed_the_bear() -> None:
    g = bear()
    out: list[str] = []
    e.points_xp(g, 2, out)
    assert g["evo_xp"] == 0
    e._xp(g, e.RULES["missions"]["win_xp"], out)
    assert g["evo_xp"] == 80 and g["levels"]["today"] == 80


def test_the_daily_cap() -> None:
    g = bear()
    assert levels.add(g, 400, [], NINE) == 400 and levels.add(g, 100, [], NINE) == 50 and levels.add(g, 10, [], NINE) == 0
    assert levels.add(g, 30, [], NINE + e.DAY) == 30  # a new Dubai day


def test_a_good_day_gives_forty_and_a_neglected_one_nothing() -> None:
    for need, bonus in ((80, 40), (40, 0)):
        with characters.use("baked"):
            g = bear()
            out: list[str] = []
            for i in range(10):
                g["stats"].update(food=need, happy=need, hygiene=need, affection=need)
                levels.tick(g, NINE + i * 700, out)
            before = g["evo_xp"]
            levels.tick(g, NINE + e.DAY, out)
            assert g["evo_xp"] - before == bonus
            assert any("A good day" in x for x in out) == bool(bonus)


def test_a_new_generation_keeps_his_level_and_restarts_his_forms() -> None:
    with characters.use("gummy"):
        g = bear(stage=4, evo=5000)
        g["born_at"] = NINE - 20 * e.DAY
        lv = levels.level(g)
        for i in range(pet.GEN_VOTES):
            pet.egg_vote(g, str(i), f"P{i}", NINE)
        assert g["pet"]["gen"] == 2 and g["stage"] == 0 and levels.level(g) == lv and g["levels"]["hatch"] == g["evo_xp"]
        out: list[str] = []
        levels.add(g, levels.STAGE_XP[1], out, NINE)
        assert g["stage"] == 1 and any("evolved" in x.lower() or x.startswith("🌟") for x in out)  # he grows up again


# --- the menus ------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", BEARS)
def test_the_main_row_stays_feed_play_wash_tidy_and_opens_menus(who: str) -> None:
    with characters.use(who) as c:
        g = bear()
        rows = pet.buttons(g, NINE, c.prefix)
        assert [b["text"].split(" ", 1)[1] for b in rows[0]] == ["Feed", "Play", "Wash", "Tidy"]
        assert [b["callback_data"] for b in rows[0]] == [c.prefix + "o:" + m for m in ("feed", "play", "wash", "tidy")]
        assert rows[-1][0]["text"] == "❓ How to play"
        care.open_menu(g, "feed", NINE)
        rows = pet.buttons(g, NINE, c.prefix)
        assert rows[-1] == [{"text": "↩ Back", "callback_data": c.prefix + "o:back"}]
        texts = [r[0]["text"] for r in rows[:-1]]
        assert len(texts) == 5 and texts[-1].startswith("🔒") and "level 3" in texts[-1]  # 4 foods now, the next one to look forward to
        assert all("🍔+" in t and ("XP" in t) for t in texts[:-1])
        assert pet.caption(g, NINE).startswith("<b>🍽 Feed")
        assert not care.menu_open(g, NINE + care.MENU_SECONDS + 1)  # it goes back by itself
        assert pet.buttons(g, NINE + care.MENU_SECONDS + 1, c.prefix)[0][0]["callback_data"] == c.prefix + "o:feed"


def test_wash_offers_only_what_he_needs() -> None:
    with characters.use("gummy"):
        g = bear()
        g["stats"]["hygiene"] = 95
        assert care.closed_reason(g, "wash", NINE) == LW.SPOTLESS["gummy"]
        g["stats"]["hygiene"] = 75
        assert care.choices(g, "wash", NINE)[0] == ["wipe"]
        g["stats"]["hygiene"] = 50
        assert care.choices(g, "wash", NINE)[0] == ["wipe", "bath"]
        g["levels"]["messy_at"] = NINE - 600
        assert "teeth" in care.choices(g, "wash", NINE)[0] and "teeth" not in care.choices(g, "wash", NINE + 3 * 3600)[0]
        g["stats"].update(happy=95, affection=95)
        assert care.closed_reason(g, "play", NINE) == LW.PLAYED_OUT["gummy"]


@pytest.fixture
def clock(db: Session, monkeypatch: pytest.MonkeyPatch) -> list[float]:
    put(db)
    now = [NINE + 3600]
    monkeypatch.setattr(svc.time, "time", lambda: now[0])
    monkeypatch.setattr(svc, "_gif", lambda lk: b"GIF89a")
    for uid in range(1, 10):
        db.add(GgTeam(tg_user_id=uid, team="gummy", week=teams.week(now[0])))
        db.add(GgTeam(tg_user_id=uid + 100, team="baked", week=teams.week(now[0])))
    db.commit()
    for who in BEARS:
        with characters.use(who):
            row, v, rnd = svc.load(db)
            g = v["game"]
            home.ensure(g, True, now[0])
            levels.ensure(g, True, now[0])
            g["stats"].update(food=50, happy=50, hygiene=50, affection=50, health=80)
            g["home"].update(trash=0, water=90.0)
            g["last_tick"] = g["pet"]["t"] = now[0]
            svc.save(db, row, v, rnd)
            db.commit()
    return now


def press(db: Session, bot: Bot, who: str, data: str, uid: int = 5, name: str = "Ann") -> str:
    with characters.use(who) as c:
        asyncio.run(svc.handle_callback(db, bot, SL, {"id": "1", "data": c.prefix + data, "from": {"id": uid, "first_name": name},
                                                      "message": {"message_id": 5, "chat": {"id": -100, "type": "supergroup"}}}))
    return str(bot.last("answer_callback")[1][1])


def shown(bot: Bot) -> list[list[dict[str, str]]]:
    """The buttons of the last edit of the game message (caption only, or with a new picture)."""
    c = next(c for c in reversed(bot.calls) if c[0] in ("edit_caption", "edit_animation"))
    return c[1][3] if c[0] == "edit_caption" else c[1][4]


def game(db: Session, who: str) -> dict[str, Any]:
    with characters.use(who):
        return svc.load(db)[1]["game"]


@pytest.mark.parametrize("who", BEARS)
def test_open_pick_and_back_to_the_main_row(db: Session, clock: list[float], who: str) -> None:
    bot = Bot()
    uid = 5 if who == "gummy" else 105
    assert press(db, bot, who, "o:feed", uid) == ""
    assert care.menu_open(game(db, who), clock[0]) == "feed"
    assert shown(bot)[-1][0]["text"] == "↩ Back"  # the shared message shows the choices
    xp0 = game(db, who)["evo_xp"]
    text = press(db, bot, who, "x:meal", uid)
    g = game(db, who)
    assert g["stats"]["food"] >= 79 and g["evo_xp"] - xp0 == 14 and not care.menu_open(g, clock[0])  # +30 food −3 clean: 13.5 → 14
    assert LW.OPTIONS["meal"][who][3].format(n="Ann")[:20] in text and "+14 shared XP" in text
    assert g["pet"]["react"]["k"] == LW.OPTIONS["meal"][who][2] + "+meal"
    with characters.use(who):
        p = svc.players(db)[0][str(uid)]
    assert p["points"] >= 1 and p["counts"]["feed"] == 1  # personal points as before
    assert shown(bot)[0][0]["callback_data"].endswith("o:feed")
    press(db, bot, who, "o:play", uid)
    press(db, bot, who, "o:back", uid)
    assert not care.menu_open(game(db, who), clock[0])


def test_a_full_bear_a_locked_choice_and_a_resting_choice(db: Session, clock: list[float]) -> None:
    bot = Bot()
    assert press(db, bot, "gummy", "x:feast") == LW.LOCKED.format(lv=9)
    with characters.use("gummy"):
        row, v, rnd = svc.load(db)
        v["game"]["stats"]["food"] = 95
        svc.save(db, row, v, rnd)
        db.commit()
    xp0 = game(db, "gummy")["evo_xp"]
    assert press(db, bot, "gummy", "o:feed").startswith("🙅 Ann offered GUMMY more food.")
    assert game(db, "gummy")["evo_xp"] == xp0 and not care.menu_open(game(db, "gummy"), clock[0])
    with characters.use("gummy"):
        row, v, rnd = svc.load(db)
        v["game"]["stats"].update(food=50, happy=40)
        v["game"]["evo_xp"] = levels.total(5) + 1
        v["game"]["levels"]["seen"] = 5
        svc.save(db, row, v, rnd)
        db.commit()
    press(db, bot, "gummy", "x:special")
    clock[0] += 600
    assert "more min" in press(db, bot, "gummy", "x:special")  # Talent show rests 30 min for that person
    assert "more min" not in press(db, bot, "gummy", "x:special", uid=6, name="Ben")


def test_tidy_does_one_job_at_once_and_offers_a_menu_for_more(db: Session, clock: list[float]) -> None:
    bot = Bot()
    assert press(db, bot, "gummy", "o:tidy") == LW.ROOM_CLEAN
    with characters.use("gummy"):
        row, v, rnd = svc.load(db)
        v["game"]["home"].update(trash=1)
        svc.save(db, row, v, rnd)
        db.commit()
    xp0 = game(db, "gummy")["evo_xp"]
    text = press(db, bot, "gummy", "o:tidy")
    assert game(db, "gummy")["home"]["trash"] == 0 and game(db, "gummy")["evo_xp"] - xp0 == 6 and "+6 shared XP" in text
    with characters.use("gummy"):
        row, v, rnd = svc.load(db)
        v["game"]["home"].update(trash=2, water=10.0)
        svc.save(db, row, v, rnd)
        db.commit()
    assert press(db, bot, "gummy", "o:tidy", uid=6, name="Ben") == "" and care.menu_open(game(db, "gummy"), clock[0]) == "tidy"
    rows = shown(bot)
    assert [r[0]["callback_data"][-5:] for r in rows[:-1]] == ["clean", "water"]


def test_the_how_to_play_explains_menus_and_levels(db: Session, clock: list[float]) -> None:
    bot = Bot()
    text = press(db, bot, "baked", "help", uid=105)
    assert text == LW.HOW_TO["baked"] and len(text) <= 200 and "level" in text and len(LW.HOW_TO["gummy"]) <= 200


def test_off_changes_nothing() -> None:
    with characters.use("gummy") as c:
        g = e.new_state(NINE, e.Rnd(3))
        pet.ensure(g, True, NINE)
        home.ensure(g, True, NINE)
        assert [b["callback_data"] for b in pet.buttons(g, NINE, c.prefix)[0]] == [c.prefix + a for a in ("feed", "slap", "wash", "tidy")]
        e.points_xp(g, 2, [])
        assert g["evo_xp"] == 2  # personal points still feed his XP while the levels are off


@pytest.mark.parametrize("who", BEARS)
def test_the_picture_draws_the_level_strip_unlocks_sparkles_and_moments(who: str) -> None:
    with characters.use(who):
        for lv, react, mom in ((1, "", None), (12, "eat-noodles+meal", None), (20, "", ("e", 20)), (17, "wash+bath", ("u", 17))):
            b = pixel_art.gif(3, "ok", False, "", who, False, "foodie", react, "", "3001000", {"food": 50, "happy": 50, "hygiene": 50, "affection": 50},
                              lv={"lv": lv, "tenth": 4, "moment": mom, "legend": lv >= 20})
            assert b[:6] == b"GIF89a" and len(b) > 5000


def test_the_level_code_reaches_the_pixel_picture(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake(*a: Any, **kw: Any) -> bytes:
        seen.update(kw)
        return b"PIX"

    monkeypatch.setattr("app.gummy_game.pixel_art.gif", fake)
    with characters.use("gummy"):
        assert svc._gif("p/2/ok////eat-noodles+meal//3001000/n0123.7.3.u7.") == b"PIX"
    assert seen["lv"] == {"lv": 7, "tenth": 3, "moment": ("u", 7), "legend": False}


def test_two_players_cannot_pull_a_menu_away_from_each_other(db: Session, clock: list[float]) -> None:
    bot = Bot()
    assert press(db, bot, "gummy", "o:feed", uid=5, name="Ann") == ""
    busy = press(db, bot, "gummy", "o:back", uid=6, name="Ben")
    assert busy.startswith("Ann is choosing food") and care.menu_open(game(db, "gummy"), clock[0]) == "feed"
    assert press(db, bot, "gummy", "o:play", uid=6, name="Ben").startswith("Ann is choosing food")  # a stale Play button
    assert press(db, bot, "gummy", "o:feed", uid=6, name="Ben") == "" and game(db, "gummy")["levels"]["menu"]["uid"] == "5"
    text = press(db, bot, "gummy", "x:snack", uid=6, name="Ben")  # Ben may pick from Ann's menu: that's cooperation
    assert "Ben" in text and not care.menu_open(game(db, "gummy"), clock[0])
    clock[0] += care.GUARD_SECONDS + 1
    press(db, bot, "gummy", "o:play", uid=5, name="Ann")
    clock[0] += care.GUARD_SECONDS + 1
    assert press(db, bot, "gummy", "o:back", uid=6, name="Ben") == ""  # after the guard anyone can close it


def test_a_tap_that_would_do_nothing_is_refused_and_costs_nothing(db: Session, clock: list[float]) -> None:
    bot = Bot()
    with characters.use("gummy"):
        row, v, rnd = svc.load(db)
        v["game"]["stats"].update(happy=95, affection=95)
        svc.save(db, row, v, rnd)
        db.commit()
    xp0 = game(db, "gummy")["evo_xp"]
    assert press(db, bot, "gummy", "x:cuddle") == LW.USELESS
    with characters.use("gummy"):
        p = svc.players(db)[0].get("5") or {}
    assert game(db, "gummy")["evo_xp"] == xp0 and "cuddle" not in (p.get("last") or {})


def test_room_jobs_earn_at_most_sixty_xp_a_day_for_any_crowd() -> None:
    g = bear()
    got = [levels.tidy_xp(g, "clean", NINE) for _ in range(12)]
    assert sum(got) == levels.TIDY_DAY_CAP and got[-1] == 0
    assert levels.tidy_xp(g, "fix", NINE + e.DAY) == 12


@pytest.mark.parametrize("who", BEARS)
def test_late_levels_put_trinkets_on_his_shelf(who: str) -> None:
    from PIL import Image

    from app.gummy_game import pixel_kit, pixel_levels

    with characters.use(who):
        a, b = Image.new("RGBA", (160, 160)), Image.new("RGBA", (160, 160))
        pixel_levels.trinkets(pixel_kit.Pen(a), who, 20, 0)
        pixel_levels.trinkets(pixel_kit.Pen(b), who, 24, 0)
        assert a.getbbox() is None and b.getbbox() is not None


def test_with_equal_rules_both_bears_menus_give_the_same_numbers() -> None:
    nums = {}
    for who in BEARS:
        with characters.use(who):
            g = bear()
            g["equal"] = True
            nums[who] = {k: (care.effects(k, g), care.preview(g, k)) for k in care.OPTIONS}
    assert nums["gummy"] == nums["baked"]
