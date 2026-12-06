"""G1 of the GUMMY / BAKED simplification (owner, 2026-12-04: "two adorable, funny, living Tamagotchi characters ... a living pet, not a
dashboard"): a three-line message, Feed · Play · Wash · Tidy, one food per tap, a full bear, no hidden reaction taps, no silent teams,
cooperation missions, paused bosses, fair tie-breaks, the privacy-conscious activity log. TEST FIXTURES: made-up people, fixed times, a fake
Telegram."""

from __future__ import annotations

import asyncio
import json
import random
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.gummy_game import activity, characters, home, pet, teams, tips
from app.gummy_game import engine as e
from app.gummy_game import pet_words as W
from app.gummy_game import service as svc
from app.models.gummy_life import GgActivity, GgPlayer, GgTeam
from tests.test_gummy_tips_20261202 import DAY, members
from tests.test_league_20261202 import MONDAY, NINE, S, Bot, put

BEARS = ("gummy", "baked")


def bear(at: float = NINE) -> dict[str, Any]:
    g = e.new_state(at, e.Rnd(3))
    pet.ensure(g, True, at)
    home.ensure(g, True, at)
    g["stats"].update(food=70, happy=70, hygiene=70, affection=70, health=80, energy=80)
    g["home"].update(trash=0, water=90.0)
    e._new_day(g, at, e.Rnd(1))  # today's mission
    return g


# --- the message ---------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", BEARS)
def test_the_caption_is_at_most_three_short_lines_with_no_dashboard(who: str) -> None:
    with characters.use(who):
        g = bear()
        g["feed"] = ["🎭 an idle line that used to fill the caption"] * 3
        cap = pet.caption(g, NINE)
        assert len(cap.split("\n")) <= 3 and characters.current().name in cap
        for word in ("▰", "IQ", "✨", "age ", "🎭", "<blockquote>", "Evolution"):
            assert word not in cap
        g["league_today"] = {"day": MONDAY, "gummy": 54, "baked": 49}
        assert cap.count("\n") < pet.caption(g, NINE).count("\n") and "GUMMY 54 · BAKED 💚 49" in pet.caption(g, NINE)
        pet._fall_ill(g, "sniffles", NINE)
        g["home"]["broken"] = {"kind": "pipe", "by": []}
        lines = pet.caption(g, NINE).split("\n")
        assert len(lines) == 3 and "Sniffles" in lines[1] and "💊 Cure ×2" in lines[1] and "Feed ×1" in lines[1]  # the illness comes first
        g["pet"]["ill"] = None
        assert "2 different people (0/2)" in pet.caption(g, NINE).split("\n")[1]
        g["home"]["broken"] = None
        assert pet.caption(g, NINE).split("\n")[1].startswith("🎯 ")  # otherwise today's cooperation mission
        assert pet.caption(g, NINE - 3 * 3600).startswith("💤")  # 06:00: asleep


@pytest.mark.parametrize("who", BEARS)
def test_the_buttons_are_feed_play_wash_tidy_then_only_what_is_needed(who: str) -> None:
    with characters.use(who) as c:
        g = bear()
        rows = pet.buttons(g, NINE, c.prefix)
        assert [b["text"].split(" ", 1)[1] for b in rows[0]] == ["Feed", "Play", "Wash", "Tidy"]  # the same four words for both bears
        assert [b["callback_data"] for b in rows[0]] == [c.prefix + a for a in ("feed", "slap", "wash", "tidy")]
        assert len(rows) == 2 and [b["text"] for b in rows[1]] == ["❓ How to play", "☰ More"]
        pet._fall_ill(g, "sugar", NINE)
        g["home"]["broken"] = {"kind": "lamp", "by": [["1", "A"]]}
        extra = [b["text"] for b in pet.buttons(g, NINE, c.prefix)[1]]
        assert extra[0] == "💊 Cure" and extra[1].startswith("🔧 Fix 1/")
        pet._fall_ill(g, "hiccups", NINE)  # Play and a cuddle: Play has a button, the cuddle comes through Cure
        assert pet.cure_action(g) == "cuddle"
        g["pet"]["ill"]["done"]["cuddle"] = 1
        assert pet.cure_action(g) is None and "💊 Cure" not in json.dumps(pet.buttons(g, NINE, c.prefix), ensure_ascii=False)
        assert all("Play ×2" in x for x in [pet.caption(g, NINE).split("\n")[1]])


@pytest.mark.parametrize("who", BEARS)
def test_how_to_play_is_a_short_popup(db: Session, who: str) -> None:
    put(db)
    bot = Bot()
    with characters.use(who) as c:
        asyncio.run(svc.handle_callback(db, bot, S, {"id": "1", "data": c.prefix + "help", "from": {"id": 5, "first_name": "Ann"}}))
    text = bot.last("answer_callback")[1][1]
    assert text == W.HOW_TO[who] and len(text) < 200 and all(w in text for w in ("Feed", "Play", "Wash", "Tidy"))


# --- a tap ----------------------------------------------------------------------------------------------------------------------------------


def press(db: Session, bot: Bot, who: str, data: str, uid: int = 5, name: str = "Ann", chat: str = "supergroup") -> str:
    with characters.use(who) as c:
        asyncio.run(svc.handle_callback(db, bot, S, {"id": "1", "data": c.prefix + data, "from": {"id": uid, "first_name": name},
                                                     "message": {"message_id": 5, "chat": {"id": -100 if chat != "private" else uid, "type": chat}}}))
    return str(bot.last("answer_callback")[1][1])


@pytest.fixture
def clock(db: Session, monkeypatch: pytest.MonkeyPatch) -> list[float]:
    put(db)
    now = [NINE + 3600]
    monkeypatch.setattr(svc.time, "time", lambda: now[0])
    monkeypatch.setattr(svc, "_gif", lambda lk: b"GIF89a")
    for uid in range(1, 10):
        db.add(GgTeam(tg_user_id=uid, team="gummy", week=teams.week(now[0])))
    db.commit()
    return now


def stats(db: Session, **st: float) -> None:
    row, v, rnd = svc.load(db)
    v["game"]["stats"].update(st)
    v["game"]["last_tick"] = v["game"]["pet"]["t"] = svc.time.time()
    svc.save(db, row, v, rnd)
    db.commit()


def test_feeding_a_full_bear_changes_nothing_and_says_so(db: Session, clock: list[float]) -> None:
    bot = Bot()
    with characters.use("gummy"):
        stats(db, food=95, happy=40, health=60)
        text = press(db, bot, "gummy", "feed")
        assert text.startswith("🙅 Ann offered GUMMY more food.") and len(text) <= 200  # the full line itself is picked at random
        g = svc.load(db)[1]["game"]
        assert g["stats"]["happy"] == 40 and g["stats"]["health"] == 60 and g["stats"]["food"] == 95  # no mood, nothing
        p = svc.players(db)[0]["5"]
        assert p["points"] == 0 and "feed" not in p["counts"] and g["pet"]["react"]["k"].startswith("full-")  # the full-belly animation (refinement)
        assert db.scalar(select(GgActivity.kind)) == "full"
        assert "wait" in press(db, bot, "gummy", "feed").lower() or "again" in bot.last("answer_callback")[1][1].lower()  # the usual rest


def test_one_food_per_tap_named_the_same_everywhere(db: Session, clock: list[float]) -> None:
    bot = Bot()
    with characters.use("gummy"):
        stats(db, food=30)
        text = press(db, bot, "gummy", "feed")
        food = pet.snack(clock[0])
        assert W.SERVED[food] in text and text.split("\n")[1:] == ["🏅 First Snack!"]  # one line, and the achievement it earned
        g = svc.load(db)[1]["game"]
        assert text.split("\n")[0] in g["feed"] and not any("gummy bear" in x or "whole pizza" in x or "cereal" in x for x in g["feed"])  # no second food
        assert any(c[0] == "send_message" and W.SERVED[food] in str(c[1]) for c in bot.calls) or bot.last("send_message")  # the ticker too
    lines = {f: W.FOOD_LINES[w][f] for w in BEARS for f in W.FOODS}
    assert len(set(W.FOOD_LINES["gummy"].values())) == len(W.FOODS) == len(set(W.FOOD_LINES["baked"].values())) and lines
    assert not set(W.LOVES["gummy"]) & set(W.HATES["gummy"]) and not set(W.LOVES["baked"]) & set(W.HATES["baked"])


def test_the_popup_is_one_line_and_never_cut_mid_word() -> None:
    long = "word " * 60
    out = svc.cut(long)
    assert len(out) <= 200 and out.endswith("…") and out[:-1].split(" ")[-1] == "word"
    got = svc.fit("🍕 Ann fed GUMMY a slice of pizza. He ate the crust first, to build suspense.", "🏅 First Snack!", "x" * 190)
    assert got.split("\n") == ["🍕 Ann fed GUMMY a slice of pizza. He ate the crust first, to build suspense.", "🏅 First Snack!"]


def test_play_fills_love_and_turns_into_a_cuddle_when_he_needs_one(db: Session, clock: list[float]) -> None:
    bot = Bot()
    with characters.use("gummy"):
        stats(db, affection=30, happy=50)
        text = press(db, bot, "gummy", "slap")
        g = svc.load(db)[1]["game"]
        assert g["pet"]["react"]["k"] == "cuddle" and text.split("\n")[0] in [x.format(name="Ann") for x in W.PLAY_HUG["gummy"]]
        assert g["stats"]["affection"] >= 38  # Play: +8 love
        stats(db, affection=80)
        clock[0] += 200
        text = press(db, bot, "gummy", "slap", uid=2, name="Bo")
        assert text.split("\n")[0] in [x.format(name="Bo") for x in e.RULES["actions"]["slap"]["lines"]]
    assert pet.AFFECTION == {"slap": 8, "feed": 3, "wash": 3}


def test_old_buttons_still_work_and_cure_does_the_illness_kind(db: Session, clock: list[float]) -> None:
    bot = Bot()
    with characters.use("gummy"):
        row, v, rnd = svc.load(db)
        pet._fall_ill(v["game"], "sticky", clock[0])  # wash 2, medicine 1
        svc.save(db, row, v, rnd)
        db.commit()
        text = press(db, bot, "gummy", "cure")
        assert text.startswith("💊 Ann") and "2 more to go" in text and "healthy" not in text  # a nursing line, never the old heal joke
        assert svc.players(db)[0]["5"]["counts"] == {"heal": 1}
        press(db, bot, "gummy", "wash", uid=2, name="Bo")
        text = press(db, bot, "gummy", "wash", uid=3, name="Cy")
        assert text.startswith("🎉 CURED!") and "Ann" in text and "Bo" in text and "Cy" in text  # the thank-you names the helpers
        assert "doesn't need medicine" in press(db, bot, "gummy", "cure", uid=4)
        clock[0] += 3600
        press(db, bot, "gummy", "educate", uid=4)  # an old button on an old message
        assert svc.players(db)[0]["4"]["counts"] == {"educate": 1}


def test_tidy_cleans_and_waters_the_plant(db: Session, clock: list[float]) -> None:
    bot = Bot()
    with characters.use("gummy"):
        row, v, rnd = svc.load(db)
        home.ensure(v["game"], True, clock[0])
        v["game"]["home"].update(trash=1, water=20.0)
        svc.save(db, row, v, rnd)
        db.commit()
        assert "plant got a drink" in press(db, bot, "gummy", "tidy")
        h = svc.load(db)[1]["game"]["home"]
        assert h["trash"] == 0 and h["water"] == 70.0
        assert "spotless" in press(db, bot, "gummy", "tidy", uid=2).lower()
        assert svc.players(db)[0]["5"]["counts"] == {"clean": 1, "water": 1}


def test_reactions_never_act_or_pick_a_team(db: Session, clock: list[float]) -> None:
    bot = Bot()
    r = {"chat": {"id": -100}, "message_id": 5, "user": {"id": 50, "first_name": "Zed"}, "old_reaction": [], "new_reaction": [{"type": "emoji", "emoji": "🔥"}]}
    with characters.use("gummy"):
        assert asyncio.run(svc.on_reaction(db, bot, S, r)) is False
    assert db.query(GgTeam).filter(GgTeam.tg_user_id == 50).count() == 0 and db.query(GgPlayer).count() == 0 and not bot.calls


# --- missions, bosses ---------------------------------------------------------------------------------------------------------------------


def test_cooperation_missions_need_different_people() -> None:
    with characters.use("gummy"):
        g = bear()
        d = e.day_key(NINE)
        g["mission"] = {**e._mission_for(1, 4.0), "day": d}
        assert g["mission"]["action"] == "*trio" and g["mission"]["goal"] == 3
        for i, a in enumerate(("feed", "feed", "slap", "feed")):  # one person doing three kinds never counts as three
            e.coop(g, "1" if i < 3 else "2", a, NINE + i)
        assert g["mission"]["progress"] == 2 and not g["mission"]["done"]
        assert e.coop(g, "3", "clean", NINE + 7200) == []  # more than an hour after the others: a new start
        out = e.coop(g, "4", "wash", NINE + 7300) + e.coop(g, "5", "feed", NINE + 7400)
        assert out and out[0].startswith("🎯 Mission done") and g["mission"]["done"] and g["evo_xp"] >= e.RULES["missions"]["win_xp"]
        g["mission"] = {**e._mission_for(2, 4.0), "day": d}
        assert g["mission"]["action"] == "*pairs" and g["mission"]["goal"] == 2
        for uid, a in (("1", "feed"), ("1", "feed"), ("1", "wash"), ("2", "slap"), ("2", "clean")):
            e.coop(g, uid, a, NINE)
        assert g["mission"]["done"]
        g["mission"] = {**e._mission_for(0, 3.0), "day": d}
        for uid in ("1", "2", "3"):
            e.coop(g, uid, "clean", NINE)
        assert g["mission"]["done"] and g["mission"]["goal"] == 3
    for f in ("rules.json", "baked_rules.json"):
        ms = json.loads((Path(e.__file__).parent / f).read_text(encoding="utf-8"))["missions"]
        assert {m["action"] for m in ms["list"]} == {"*people", "*trio", "*pairs"} and ms["win_xp"] == 80  # the same reward as before


def test_bosses_are_paused_and_one_already_there_leaves_without_stealing() -> None:
    with characters.use("gummy"):
        g = bear()
        g["no_bosses"] = True
        g["boss"] = {"key": "rug", "hp": 100, "max": 260, "ends_at": NINE + 60, "hits": {"1": 12}}
        food = g["stats"]["food"]
        e.tick(g, NINE + 600, e.Rnd(1))
        assert g["boss"] is None and g["stats"]["food"] >= food - 6 and not any("got away" in x for x in g["feed"])
        g["boss_plan"].update(at=NINE + 700, spawned=False)
        e.tick(g, NINE + 3 * 3600, e.Rnd(1))
        assert g["boss"] is None and not any("BOSS" in x for x in g["feed"])
        assert "Rug" not in pet.caption(g, NINE + 3 * 3600)
    assert e.BOSSES is False


def test_the_service_switches_bosses_off(db: Session) -> None:
    put(db)
    with characters.use("baked"):
        assert svc.load(db)[1]["game"]["no_bosses"] is True


# --- fair rankings ------------------------------------------------------------------------------------------------------------------------


def p(name: str, pts: int, kinds: int = 1, at: float | None = None, day: int = MONDAY) -> dict[str, Any]:
    return {**e.new_player(name), "day": day, "day_points": pts, "tie": {"day": day, "kinds": ["feed", "slap", "wash", "clean"][:kinds], "at": at}}


def test_ties_are_points_then_kinds_then_who_got_there_first_never_names_or_ids() -> None:
    ps = {"9": p("Zoe", 40, 2, NINE + 100), "1": p("Abe", 40, 3, NINE + 900), "5": p("Max", 40, 3, NINE + 50), "7": p("Ann", 12)}
    assert [x[2] for x in svc.board(ps, MONDAY)] == ["Max", "Abe", "Zoe", "Ann"]
    assert [x[0] for x in svc.board(ps, MONDAY)] == [1, 2, 3, 4]
    with characters.use("gummy"):
        assert "Max (40 points)" in e.crown(e.new_state(NINE, e.Rnd(1)), ps, MONDAY)
        both = {"1": p("Abe", 40, 3, NINE + 50), "2": p("Zed", 40, 3, NINE + 50)}
        line = e.crown(e.new_state(NINE, e.Rnd(1)), both, MONDAY)
        assert "Abe & Zed" in line  # a complete tie crowns both
        assert [x[0] for x in svc.board(both, MONDAY)] == [1, 1]
        top = e.leaderboard({**both, "3": p("Cy", 5)}, NINE, "3")
        assert top.startswith("Today: 1.Abe 40 · 1.Zed 40 · 3.Cy 5")


def test_tips_never_break_a_tie_by_name_or_id(db: Session) -> None:
    ps, _ = members(db)
    for uid in ("101", "102", "103"):
        ps[uid]["day_points"] = 50
        ps[uid]["tie"] = {"day": DAY, "kinds": ["feed", "wash"], "at": 1000.0}
    ps["101"]["tie"]["at"] = 900.0  # Ann got there first
    tips.update_config(db, {"per_day": 2})
    chosen, _ = tips.pick(db, ps, DAY)
    assert [c["name"] for c in chosen] == ["Ann"]  # Bo and Cy tie for the last place: neither is picked over the other
    tips.update_config(db, {"per_day": 3})
    assert [c["name"] for c in tips.pick(db, ps, DAY)[0]] == ["Ann", "Bo", "Cy"] or [c["name"] for c in tips.pick(db, ps, DAY)[0]] == ["Ann", "Cy", "Bo"]
    assert all(c["points"] == 50 for c in tips.pick(db, ps, DAY)[0])


# --- the activity log -----------------------------------------------------------------------------------------------------------------------


def test_the_activity_log_has_no_ids_or_names_and_keeps_ninety_days(db: Session, clock: list[float]) -> None:
    bot = Bot()
    with characters.use("gummy"):
        stats(db, food=30)
        press(db, bot, "gummy", "feed", uid=7, name="Gail")
        press(db, bot, "gummy", "wash", uid=7, name="Gail", chat="private")
    rows = db.scalars(select(GgActivity)).all()
    assert [(r.game, r.kind, r.private) for r in rows] == [("gummy", "feed", False), ("gummy", "wash", True)]
    assert rows[0].who == activity.who(7) != activity.who(8) and "7" not in rows[0].who.replace(activity.who(7), "") and len(rows[0].who) == 32
    blob = json.dumps([[r.who, r.kind] for r in rows])
    assert "Gail" not in blob and not re.search(r"\b7\b", blob)
    old = GgActivity(at=datetime.now(timezone.utc) - timedelta(days=91), game="gummy", who="x" * 32, kind="feed", private=False)
    other = GgActivity(at=datetime.now(timezone.utc) - timedelta(days=91), game="baked", who="x" * 32, kind="feed", private=False)
    db.add_all([old, other])
    db.commit()
    with characters.use("gummy"):
        assert activity.purge(db, datetime.now(timezone.utc).timestamp()) == 1
    assert db.query(GgActivity).count() == 3  # the other game's rows are its own job's


def test_retention_numbers() -> None:
    day = 20_800
    t = lambda d, h=12.0: (d * 86400 - 4 * 3600 + h * 3600)  # noqa: E731  (Dubai time)
    rows = [("a", t(day - 1)), ("a", t(day, 9)), ("a", t(day, 9.2)), ("a", t(day, 15)),  # a: back the next day, two sessions
            ("b", t(day - 3)), ("b", t(day)),  # b: first seen 3 days ago, back
            ("c", t(day - 7)),  # c: first seen 7 days ago, not back
            ("d", t(day)), ("e", t(day - 1))]  # d: new today; e: yesterday only
    s = activity.summary(rows, day)
    assert (s["active"], s["new"], s["returning"], s["sessions"], s["repeat_sessions"]) == (3, 1, 2, 4, 1)
    assert s["d1"] == {"cohort": 2, "back": 1, "rate": 0.5} and s["d3"]["rate"] == 1.0 and s["d7"] == {"cohort": 1, "back": 0, "rate": 0.0}
    assert activity.summary([], day)["d1"]["rate"] is None


# --- words ---------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", BEARS)
def test_enough_lines_where_repetition_was_worst(who: str) -> None:
    with characters.use(who):
        for a in ("wash", "cuddle", "rest", "slap"):
            assert len(set(e.RULES["actions"][a]["lines"])) >= 6, a
        assert e.RULES["actions"]["slap"]["label"] == "Play" and e.RULES["actions"]["wash"]["label"] == "Wash" and e.RULES["actions"]["feed"]["label"] == "Feed"
        assert not any("slap" in x.lower() for x in e.RULES["actions"]["slap"]["lines"])
    for table in (W.PLAY_HUG, W.FULL, W.LOVES, W.HATES):
        assert len(set(table[who])) >= (6 if table in (W.PLAY_HUG, W.FULL) else 3)
    assert len(home.DID["clean"][who]) >= 6
    assert not hasattr(W, "TRAIT_LINES")
    random.seed(1)
