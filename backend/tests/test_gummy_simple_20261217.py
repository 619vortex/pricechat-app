"""Simple mode for both bears (owner, 2026-12-17: "80% entertainment, 20% strategy ... A new player should understand the entire game within
five seconds"), behind GAME_SIMPLE. Off: the game as before. Live: Feed · Play · Wash · Hug, names-only menus, popups without numbers, a
three-line caption, no need bars, no ticker, three big moments a day, a weekly trophy picture, a three-page ☰ menu, simpler daily goals, no
team gate, random situations. TEST FIXTURES: made-up people, fixed times, a fake Telegram."""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import care, characters, chat, goals, home, league, levels, menu, pet, pixel_art, simple, situations
from app.gummy_game import engine as e
from app.gummy_game import g2_words as G
from app.gummy_game import levels_words as LW
from app.gummy_game import service as svc
from app.gummy_game import situations_words as SW
from app.models.exchange import ExSetting
from app.models.gummy_life import GgLeague, GgTeam
from tests.test_gummy_g1_20261204 import clock, press  # noqa: F401 - clock is a fixture
from tests.test_gummy_g2_20261205 import put_day, results
from tests.test_league_20261202 import MONDAY, NINE, S, Bot, put

BEARS = ("gummy", "baked")
H = 3600.0
DIGIT = re.compile(r"\d")


@pytest.fixture
def live(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(simple, "mode", lambda *a, **k: "live")


def bear(at: float = NINE, simple_on: bool = True, **st: float) -> dict[str, Any]:
    g = e.new_state(at, e.Rnd(3))
    pet.ensure(g, True, at)
    home.ensure(g, True, at)
    levels.ensure(g, True, at)
    g["stats"].update(food=50, happy=50, hygiene=50, affection=50, health=80, energy=80)
    g["stats"].update(st)
    g["home"].update(trash=0, water=90.0)
    if simple_on:
        g["simple"] = True
    return g


def texts(rows: list[list[dict[str, str]]]) -> list[str]:
    return [b["text"] for r in rows for b in r]


def setup(db: Session, who: str, **st: float) -> None:
    """The stored game of this bear: levels on, these needs, ticked now."""
    with characters.use(who):
        row, v, rnd = svc.load(db)
        g = v["game"]
        pet.ensure(g, True, svc.time.time())
        home.ensure(g, True, svc.time.time())
        levels.ensure(g, True, svc.time.time())
        g["stats"].update(st)
        g["home"].update(trash=0, water=90.0)
        g["last_tick"] = g["pet"]["t"] = svc.time.time()
        svc.save(db, row, v, rnd)
        db.commit()


def game(db: Session, who: str) -> dict[str, Any]:
    with characters.use(who):
        return svc.load(db)[1]["game"]


# --- 1. the group's buttons -------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", BEARS)
def test_the_buttons_are_feed_play_wash_hug_then_only_what_is_needed(who: str) -> None:
    with characters.use(who) as c:
        g = bear()
        rows = pet.buttons(g, NINE, c.prefix)
        assert texts([rows[0]]) == ["🍽 Feed", "🎾 Play", "🧼 Wash", "🫂 Hug"]
        assert [b["callback_data"] for b in rows[0]] == [c.prefix + x for x in ("o:feed", "o:play", "o:wash", "hug")]
        assert len(rows) == 2 and texts([rows[1]]) == ["☰ More"] and "❓ How to play" not in texts(rows)
        assert not any(DIGIT.search(t) or "XP" in t or "⏳" in t for t in texts(rows))
        g["stats"].update(affection=10, happy=60)  # he wants a hug most: Hug is green
        assert [b.get("style") for b in pet.buttons(g, NINE, c.prefix)[0]] == [None, None, None, "success"]
        g["stats"].update(affection=60, food=10)
        assert pet.buttons(g, NINE, c.prefix)[0][0].get("style") == "success"
        g["home"]["trash"] = 2  # rubbish: Tidy appears
        assert texts([pet.buttons(g, NINE, c.prefix)[-1]]) == ["🧹 Tidy", "☰ More"]
        g["home"]["broken"] = {"kind": "lamp", "by": [["1", "A"]]}
        pet._fall_ill(g, "sticky", NINE)  # wash and medicine: Cure appears
        last = texts([pet.buttons(g, NINE, c.prefix)[-1]])
        assert last == ["🧹 Tidy", "🔧 Fix", "💊 Cure", "☰ More"] and not any(DIGIT.search(t) for t in last)
        g["home"].update(trash=0, broken=None)
        g["pet"]["ill"] = None
        assert texts([pet.buttons(g, NINE, c.prefix)[-1]]) == ["☰ More"]


@pytest.mark.parametrize("who", BEARS)
def test_off_mode_keeps_todays_buttons(who: str) -> None:
    with characters.use(who) as c:
        g = bear(simple_on=False)
        rows = pet.buttons(g, NINE, c.prefix)
        assert [b["text"].split(" ", 1)[1] for b in rows[0]] == ["Feed", "Play", "Wash", "Tidy"] and "❓ How to play" in texts(rows)


# --- 2. the menus ----------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", BEARS)
def test_menus_show_names_only_two_a_row_and_hide_what_is_locked(who: str) -> None:
    with characters.use(who) as c:
        g = bear(hygiene=40)
        for m, title in (("feed", "🍽 What's {me} having?"), ("play", "🎾 What shall {me} play?"), ("wash", "🧼 How shall we wash {me}?")):
            care.open_menu(g, m, NINE, "1", "Ann")
            rows = pet.buttons(g, NINE, c.prefix)
            names = texts(rows[:-1])
            assert texts([rows[-1]]) == ["↩ Back"] and all(len(r) <= 2 for r in rows)
            assert names == [f"{LW.OPTIONS[k][who][0]} {LW.OPTIONS[k][who][1]}" for k in simple.choices(g, m, NINE)]
            assert not any(DIGIT.search(t) or "XP" in t or "🔒" in t or "♥" in t or "·" in t for t in texts(rows))
            assert not any(b.get("style") for r in rows for b in r)
            assert pet.caption(g, NINE) == f"<b>{title.format(me=c.name)}</b>"
        care.open_menu(g, "play", NINE, "1", "Ann")
        assert "Cuddle" not in " ".join(texts(pet.buttons(g, NINE, c.prefix)))  # Hug is its own button
        assert LW.OPTIONS["special"][who][1] not in " ".join(texts(pet.buttons(g, NINE, c.prefix)))  # level 5: hidden, not teased
        g["evo_xp"] = levels.total(5)
        assert LW.OPTIONS["special"][who][1] in " ".join(texts(pet.buttons(g, NINE, c.prefix)))  # it simply appears


# --- 3. popups -------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", BEARS)
def test_hug_is_one_tap_with_turns_of_lines_and_a_joke_while_resting(db: Session, clock: list[float], live: None, who: str) -> None:
    bot = Bot()
    setup(db, who, affection=30, happy=60)
    before = game(db, who)["evo_xp"]
    text = press(db, bot, who, "hug")
    assert text == simple.HUG[who][0].format(n="Ann")
    g = game(db, who)
    assert g["stats"]["affection"] >= 48 and g["pet"]["react"]["k"] == "cuddle+cuddle" and g["evo_xp"] > before  # XP still counts, unseen
    assert not care.menu_open(g, clock[0])
    clock[0] += 20
    assert press(db, bot, who, "hug", uid=2, name="Bo") == simple.HUG[who][1].format(n="Bo")
    clock[0] += 20
    text = press(db, bot, who, "hug")  # Ann again, within her rest
    assert text.split(". ")[0] + "." in [x.split(". ")[0] + "." for x in simple.REST[who]] and "Try Feed or Play." in text
    assert not DIGIT.search(text) and "min" not in text and "XP" not in text


@pytest.mark.parametrize("who", BEARS)
def test_care_popups_say_only_what_he_did(db: Session, clock: list[float], live: None, who: str) -> None:
    bot = Bot()
    setup(db, who, food=30)
    assert press(db, bot, who, "o:feed") == ""
    assert care.menu_open(game(db, who), clock[0]) == "feed"
    text = press(db, bot, who, "x:snack")
    assert text == LW.OPTIONS["snack"][who][3].format(n="Ann")  # no "+N shared XP", no achievement ("First Snack")
    assert "XP" not in text and "🏅" not in text and "✨" not in text and not DIGIT.search(text)
    assert bot.last("answer_callback")[2].get("alert") is False
    clock[0] += 30
    text = press(db, bot, who, "x:meal")  # her feed rests 5 minutes: a joke and a hint, no timer
    assert not DIGIT.search(text) and "Try Play or Wash." in text


@pytest.mark.parametrize("who", BEARS)
def test_refusals_are_in_character_without_mechanics(db: Session, clock: list[float], live: None, who: str) -> None:
    bot = Bot()
    setup(db, who, food=96, happy=95, affection=95, hygiene=96)
    for data in ("o:play", "o:wash", "x:wipe", "x:ball"):
        text = press(db, bot, who, data)
        assert "XP" not in text and "no wait" not in text and not DIGIT.search(text), (data, text)
    assert press(db, bot, who, "o:play") == simple.REFUSE["play"][who]
    assert press(db, bot, who, "o:wash") == simple.REFUSE["wash"][who]
    text = press(db, bot, who, "o:feed")  # he's full: the pet's own full line
    assert text.startswith("🙅 Ann offered") and "XP" not in text
    assert press(db, bot, who, "hug", uid=3) == simple.REFUSE["hug"][who]


@pytest.mark.parametrize("who", ["gummy"])  # (the fixture's people are TEAM GUMMY: in off mode BAKED asks them to join first)
def test_off_mode_popups_are_as_before(db: Session, clock: list[float], who: str) -> None:
    bot = Bot()
    setup(db, who, food=30)
    press(db, bot, who, "o:feed")
    text = press(db, bot, who, "x:snack")
    assert "shared XP" in text  # levels_words.GAINED, as today


def test_a_level_up_says_so_in_the_popup(db: Session, clock: list[float], live: None) -> None:
    bot = Bot()
    setup(db, "gummy", food=10)
    with characters.use("gummy"):
        row, v, rnd = svc.load(db)
        v["game"]["evo_xp"] = levels.total(2) - 1
        v["game"]["levels"]["seen"] = 1
        svc.save(db, row, v, rnd)
        db.commit()
    press(db, bot, "gummy", "o:feed")
    text = press(db, bot, "gummy", "x:meal")
    assert text.split("\n")[1].startswith("🎉 LEVEL 2!") and "XP" not in text


@pytest.mark.parametrize("who", BEARS)
def test_wash_with_one_choice_just_washes_and_tidy_just_tidies(db: Session, clock: list[float], live: None, who: str) -> None:
    bot = Bot()
    setup(db, who, hygiene=80)  # only a quick wipe is offered
    text = press(db, bot, who, "o:wash")
    assert text == LW.OPTIONS["wipe"][who][3].format(n="Ann") and game(db, who)["stats"]["hygiene"] >= 94
    setup(db, who, hygiene=40)
    assert press(db, bot, who, "o:wash", uid=2, name="Bo") == "" and care.menu_open(game(db, who), clock[0]) == "wash"
    with characters.use(who):
        row, v, rnd = svc.load(db)
        v["game"]["home"]["trash"] = 2
        svc.save(db, row, v, rnd)
        db.commit()
    text = press(db, bot, who, "tidy", uid=3, name="Cy")
    assert game(db, who)["home"]["trash"] == 1 and "XP" not in text and not DIGIT.search(text)


# --- 4. the caption --------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", BEARS)
def test_the_caption_is_three_lines_without_numbers(who: str) -> None:
    with characters.use(who) as c:
        g = bear()
        e._new_day(g, NINE, e.Rnd(1))  # today's mission: never shown
        g["league_today"] = {"day": MONDAY + 2, "gummy": 64, "baked": 58, "week": {"gummy": 2, "baked": 1}}
        wed = NINE + 2 * e.DAY
        cap = pet.caption(g, wed)
        assert cap.split("\n")[0].startswith(f"{c.emoji} <b>{c.name}</b>") and len(cap.split("\n")) <= 3
        assert not DIGIT.search(cap) and "🎯" not in cap and "⚔️" not in cap
        assert cap.split("\n")[-1] == simple.WEEK[who]["me" if who == "gummy" else "other"]
        simple.say(g, "🫂 Ann hugged him.", wed)
        assert pet.caption(g, wed + 60).split("\n")[1] == "🫂 Ann hugged him."
        assert "Ann" not in pet.caption(g, wed + simple.LAST_SECONDS + 1)  # gone after half an hour
        g["league_today"] = {"day": MONDAY, "gummy": 64, "baked": 58, "week": None}
        assert pet.caption(g, NINE).split("\n")[-1] == simple.WEEK[who]["monday"]
        g["home"]["broken"] = {"kind": "lamp", "by": []}
        assert pet.caption(g, NINE).split("\n")[-1] == "💡 The lamp broke! Tap Fix."
        pet._fall_ill(g, "sniffles", NINE)
        last = pet.caption(g, NINE).split("\n")[-1]
        assert last in (simple.ILL, simple.ILL_CURE) and "×" not in last
        pet.critical(g, NINE)
        cap = pet.caption(g, NINE)
        assert cap.split("\n")[0].startswith("🏥") and cap.split("\n")[-1] == simple.CRITICAL and not DIGIT.search(cap)
        assert pet.caption(g, NINE - 3 * H).startswith("🏥")  # day and night, as before


# --- 5. the picture --------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", BEARS)
def test_no_need_bars_and_the_room_reaches_the_bottom(who: str) -> None:
    lv = {"lv": 5, "tenth": 3, "moment": None, "legend": False}
    for cond, marks in (("ok", "m"), ("sleeping", ""), ("sick", "e"), ("critical", "")):
        im = np.asarray(pixel_art.render_frame(*_scene(who, cond, marks, lv, True)))
        bottom = im[pixel_art.SH:]
        assert bottom.reshape(-1, 3).std(axis=0).sum() > 0 and bottom.max() > 40  # floor, not a black or flat band
        assert not (bottom == np.array(pixel_art.HUD_BG)).all(axis=-1).any()
        old = np.asarray(pixel_art.render_frame(*_scene(who, cond, marks, lv, False)))
        assert (old[pixel_art.SH + 3] == np.array(pixel_art.HUD_BG)).all(axis=-1).mean() > 0.3  # off: the bars, as before
        assert (im[:10] == old[:10]).all()  # the level strip stays


def _scene(who: str, cond: str, marks: str, lv: dict[str, Any], full: bool) -> tuple[Any, Any, int]:
    sc = pixel_art.scene_of(2, cond, False, "", who, False, "", "", marks, "3001000", {"food": 10, "happy": 80, "hygiene": 50, "affection": 30},
                            lv, full=full)
    return sc, pixel_art.script(sc)[0], 0


def test_need_steps_never_redraw_the_picture_in_simple_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(svc, "_pixel", lambda: True)
    g = bear()
    a = svc.look(g, NINE)
    g["stats"].update(affection=95, happy=60)  # two bars' steps change
    assert svc.look(g, NINE) == a and "/ns." in a
    got: dict[str, Any] = {}
    monkeypatch.setattr(pixel_art, "gif", lambda *a, **k: got.update(k) or b"GIF")
    svc._gif(a)
    assert got.get("full") is True
    del g["simple"]
    assert svc.look(g, NINE) != a  # off: the bars' steps, as before


# --- 6. the chat -----------------------------------------------------------------------------------------------------------------------------


def test_no_ticker_the_line_goes_on_the_game_message() -> None:
    bot = Bot()
    v = {"game": bear(), "msg": {"chat": -100, "id": 5}}
    asyncio.run(chat.on_action(None, bot, v, "🍌 Ann fed GUMMY a banana.", NINE))
    assert not bot.calls and v["game"]["simple_last"]["t"] == "🍌 Ann fed GUMMY a banana." and v["msg"]["dirty"]


def test_at_most_three_big_moments_a_day_each_with_the_picture(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(svc, "_gif", lambda lk: b"GIF89a")
    bot = Bot()
    v = {"game": bear(), "msg": {"chat": -100, "id": 5, "link": "https://t.me/x/5"}}
    with characters.use("gummy"):
        lines = [LW.LEVEL_UP["gummy"].format(lv=n, what="x") for n in (2, 3)] + ["🎉 BIRTHDAY! GUMMY is 1 gummy year old.", "👑 crown",
                                                                                  "🎉 New outfit unlocked for GUMMY: shades!"]
        assert asyncio.run(chat.announce(bot, v, lines, NINE)) == 2
        assert [c[0] for c in bot.calls] == ["send_animation"] * 2 and bot.calls[0][1][2] == f"<b>{lines[0]}</b>"
        evo = LW.EVOLVED["gummy"].format(lv=3, form="Kid", what="y")
        assert asyncio.run(chat.announce(bot, v, [evo, LW.LEVEL_UP["gummy"].format(lv=4, what="z")], NINE + 60)) == 1  # the cap: 3 a day
        assert asyncio.run(chat.announce(bot, v, [G.CRITICAL["gummy"].format(n=2)], NINE + 120)) == 1  # safety alerts always go out
        assert v["big_day"]["n"] == 4
        assert asyncio.run(chat.announce(bot, v, [LW.LEVEL_UP["gummy"].format(lv=5, what="z")], NINE + e.DAY)) == 1  # a new day


@pytest.mark.parametrize("who", BEARS)
def test_no_daily_result_post_and_one_trophy_picture_when_the_week_ends(db: Session, live: None, monkeypatch: pytest.MonkeyPatch,
                                                                         who: str) -> None:
    put(db)
    db.merge(ExSetting(key=league.KEY, value={"first_week": league.week_of(MONDAY)}, updated_at=utcnow()))
    db.commit()
    said: dict[str, list[str]] = {}
    for i, w in enumerate(["baked", "baked", "gummy", "baked", "gummy", "baked", "gummy"]):
        put_day(db, MONDAY + i, {"gummy": 90 if w == "gummy" else 60, "baked": 90 if w == "baked" else 60}, {"gummy": 3, "baked": 3})
        said = results(db, NINE + (i + 1) * e.DAY - 9 * H + 60)  # 00:01 Dubai: the day just ended
        if i < 6:
            assert said == {"gummy": [], "baked": []}  # no "won the day" posts
    assert said["gummy"] == [simple.TROPHY_LOSE["gummy"].format(quote=G.WEEK_QUOTE["gummy"]["lose"])]
    assert said["baked"] == [simple.TROPHY_WIN["baked"].format(quote=G.WEEK_QUOTE["baked"]["win"])]
    assert db.query(GgLeague).filter_by(kind="season").one().winner == "baked"  # scored as before
    assert db.query(GgLeague).filter_by(kind="day").count() == 7
    with characters.use("baked"):
        assert pet.has_trophy(svc.load(db)[1]["game"], NINE + 7 * e.DAY)
    monkeypatch.setattr(svc, "_gif", lambda lk: ("BAKED:" + lk).encode())
    bot = Bot()
    with characters.use(who):
        row, v, rnd = svc.load(db)
        v["trophy_pic"] = {"who": "baked", "look": "p/2/ok//////"}
        assert asyncio.run(chat.announce(bot, v, said[who], NINE + 7 * e.DAY)) == 1
    assert bot.calls[0][0] == "send_animation" and bot.calls[0][1][1] == b"BAKED:p/2/ok//////" and "WINS" in bot.calls[0][1][2].upper()


@pytest.mark.parametrize("tipped", [True, False])
def test_the_night_post_is_a_thank_you_only_when_tips_were_sent(db: Session, clock: list[float], live: None, monkeypatch: pytest.MonkeyPatch,
                                                                tipped: bool) -> None:
    bot = Bot()
    setup(db, "gummy", food=30)
    press(db, bot, "gummy", "o:feed")
    press(db, bot, "gummy", "x:snack")
    from app.gummy_game import tips

    line = '🍬 <b>GUMMY\'s tips tonight:</b> Ann 100 GUMMY (<a href="https://solscan.io/tx/abc">tx</a>)'

    async def fake_run(*a: Any, **k: Any) -> str | None:
        return line if tipped else "💡 Top caretakers with a Price Chat Passport and a verified wallet get GUMMY's tips."

    monkeypatch.setattr(tips, "run", fake_run)
    clock[0] = NINE + 13 * H  # 22:00 Dubai
    bot = Bot()
    with characters.use("gummy"):
        asyncio.run(svc.tick_job(db, bot, S))
    sent = [c for c in bot.calls if c[0] == "send_message"]
    assert not any("caretakers</b>\n1." in str(c) or "Today's GUMMY caretakers" in str(c) for c in sent)  # no leaderboard
    thanks = [c for c in sent if "Thank you, caretakers" in str(c[1][1])]
    if tipped:
        assert len(thanks) == 1 and thanks[0][1][1].endswith(line)
    else:
        assert not thanks


def test_ticker_and_daily_posts_stay_in_off_mode(db: Session, clock: list[float]) -> None:
    bot = Bot()
    setup(db, "gummy", food=30)
    press(db, bot, "gummy", "feed")
    assert any(c[0] == "send_message" and "live" in str(c[1][1]) for c in bot.calls)  # the 🎮 ticker, as before


# --- 7. the ☰ menu ---------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", BEARS)
def test_the_menu_has_three_pages(db: Session, who: str) -> None:
    put(db)
    sg = SimpleNamespace(**{**vars(S), f"{who}_goals_mode": "prepare"})
    with characters.use(who) as c:
        g = bear()
        ps = {"5": e.new_player("Ann")}
        text, kb = menu.page(db, sg, "home", g, ps, "5", NINE)
        assert texts(kb) == ["👗 Wardrobe", "🖼 Album", "🎁 Today's gift"]
        assert "🍔" not in text and "💗" not in text and "Goals" not in text and "⚔️" not in text and "level 1" in text
        assert f"🎁 Today's gift: look after {c.name}" in text
        for old in ("care", "room", "food", "us", "top", "how", "league"):
            assert menu.page(db, sg, old, g, ps, "5", NINE) == (text, kb)  # gone: home
        g["pet"]["wardrobe"] = ["shades"]
        text, kb = menu.page(db, sg, "wear", g, ps, "5", NINE)
        assert "❓" in text and not DIGIT.search(text) and "·" not in text
        assert len(texts(kb)) == 2 and texts(kb)[1] == "‹ Back" and kb[0][0]["callback_data"] == c.prefix + "m:wear:shades"
        text, kb = menu.page(db, sg, "album", g, ps, "5", NINE)
        assert "Level 1" in text and "XP" not in text and "Generation 1" in text
        text, kb = menu.page(db, sg, "gift", g, ps, "5", NINE)
        assert text.startswith("🎁 <b>Today's gift</b>") and texts(kb)[-1] == "‹ Back"
        text, kb = menu.page(db, S, "home", g, ps, "5", NINE)  # goals off: no gift page
        assert texts(kb) == ["👗 Wardrobe", "🖼 Album"]


def test_old_start_links_and_pages_land_on_the_menu_home(db: Session, live: None, monkeypatch: pytest.MonkeyPatch) -> None:
    put(db)
    monkeypatch.setattr(svc, "_gif", lambda lk: b"GIF89a")
    sg = SimpleNamespace(**{**vars(S), "gummy_goals_mode": "prepare"})
    with characters.use("gummy"):
        row, v, rnd = svc.load(db)
        pet.ensure(v["game"], True, NINE)
        svc.save(db, row, v, rnd)
        db.commit()
        bot = Bot()
        asyncio.run(goals.open_panel(db, bot, sg, 5, 5))  # t.me/<bot>?start=gggoals
        assert [c[0] for c in bot.calls] == ["send_animation"] and "🖼 Album" in str(bot.calls[0][1][3])
        bot = Bot()
        cq = {"id": "1", "data": "gg:m:care", "from": {"id": 5, "first_name": "Ann"},
              "message": {"message_id": 9, "chat": {"id": 5, "type": "private"}, "animation": {}}}
        asyncio.run(menu.handle(db, bot, sg, cq, "m:care", 5, "Ann"))
        edit = [c for c in bot.calls if c[0] in ("edit_animation", "edit_caption")][0]
        assert "👗 Wardrobe" in str(edit[1]) and "Look after him" not in str(edit[1])


# --- 8. daily goals --------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", BEARS)
def test_new_goals_are_feed_play_wash_hug_and_todays_are_honoured(who: str) -> None:
    with characters.use(who):
        g = bear()
        sizes = set()
        for uid in range(1, 30):
            for day_ in range(3):
                p = e.new_player("x")
                q = goals.ensure(g, p, str(uid), NINE + day_ * e.DAY)
                assert set(q["need"]) <= set(goals.SIMPLE_AREAS) and all(n == 1 for n in q["need"].values())
                sizes.add(sum(q["need"].values()))
                assert goals.ensure(g, p, str(uid), NINE + day_ * e.DAY + 60) is q  # fixed for the day
        assert sizes == {3, 4}
        p = e.new_player("x")
        old = goals.ensure(bear(simple_on=False), p, "7", NINE)  # made before the switch: kept today
        assert goals.ensure(g, p, "7", NINE + 60)["need"] == old["need"]
        p = {**e.new_player("x"), "goals": {"day": goals.day_of(NINE), "need": {"slap": 1, "feed": 1}, "done": {}, "complete": False}}
        goals.after_act(None, g, p, "7", "x", "educate", NINE)  # a puzzle is Play
        assert p["goals"]["done"] == {"slap": 1}


@pytest.mark.parametrize("who", BEARS)
def test_the_gift_panel_is_one_line_and_the_claim_is_unchanged(db: Session, who: str) -> None:
    put(db)
    sl = SimpleNamespace(**{**vars(S), f"{who}_goals_mode": "live"})
    with characters.use(who) as c:
        g = bear()
        p = {**e.new_player("Ann"), "goals": {"day": goals.day_of(NINE), "need": {"feed": 1, "cuddle": 1, "wash": 1}, "done": {"feed": 1},
                                               "complete": False}}
        text, kb = goals.simple_panel(db, sl, g, p, "5", NINE)
        assert text.split("\n")[0] == f"🎁 <b>Today's gift</b>: look after {c.name} 3 times (2 to go)"
        assert text.split("\n")[2] == "🍽✓  🫂  🧼" and "▰" not in text and "⬜" not in text
        assert "Price Chat Passport" in texts(kb)[0]  # no Passport: the same button as before
        assert goals.claim(db, sl, p, "5", NINE) == (False, "Finish today's goals first.")


# --- 9. teams --------------------------------------------------------------------------------------------------------------------------------


def test_anyone_can_care_for_both_bears(db: Session, clock: list[float], live: None) -> None:
    bot = Bot()
    setup(db, "baked", food=30)
    assert db.query(GgTeam).filter_by(tg_user_id=5).one().team == "gummy"
    text = press(db, bot, "baked", "hug")
    assert "TEAM" not in text and text == simple.HUG["baked"][0].format(n="Ann")
    assert db.query(GgTeam).filter_by(tg_user_id=5).one().team == "gummy"  # untouched


def test_off_mode_keeps_the_team_gate(db: Session, clock: list[float]) -> None:
    bot = Bot()
    setup(db, "baked", food=30)
    assert "TEAM" in press(db, bot, "baked", "feed")


# --- 10. situations --------------------------------------------------------------------------------------------------------------------------


def _v(g: dict[str, Any], players: list[str] | None = None) -> dict[str, Any]:
    return {"game": g, "daily": {str(MONDAY): {"players": players if players is not None else ["1"]}}, "msg": {"chat": -100, "id": 5}}


@pytest.mark.parametrize("who", BEARS)
def test_one_situation_a_day_in_the_afternoon_when_someone_played(who: str) -> None:
    with characters.use(who):
        at = situations.start_at(MONDAY)
        assert NINE + 1 * H <= at <= NINE + 10.5 * H  # 10:00 to 19:30 Dubai
        g = bear()
        v = _v(g)
        assert situations.tick(v, at - 60) == [] and not g["situation"]["key"]
        assert situations.tick(v, at + 60) == [] and situations.is_open(g, at + 60)
        rows = pet.buttons(g, at + 60, characters.current().prefix)
        assert [b["style"] for b in rows[0]] == ["primary", "primary"] and texts([rows[1]])[3] == "🫂 Hug"
        cap = pet.caption(g, at + 60).split("\n")
        assert cap[0].startswith("<b>") and cap[1] == SW.ASK
        g2 = bear()
        assert situations.tick(_v(g2, []), at + 60) == [] and not situations.is_open(g2, at + 60)  # nobody played
        g3 = bear()
        pet.critical(g3, at)
        assert situations.tick(_v(g3), at + 60) == [] and not situations.is_open(g3, at + 60)  # not while seriously ill
        assert situations.tick(_v(g3), NINE + 11.5 * H) == [] and g3["situation"].get("skip")  # 20:30: not today


@pytest.mark.parametrize("who", BEARS)
def test_one_vote_each_then_the_result_plays_out(who: str) -> None:
    with characters.use(who) as c:
        g = bear()
        v = _v(g)
        at = situations.start_at(MONDAY) + 60
        situations.tick(v, at)
        sit = situations._get(g["situation"]["key"])
        xp = g["evo_xp"]
        assert situations.vote(g, "1", 1, at + 10) == (True, SW.VOTED.format(label=sit[2][1]))
        assert situations.vote(g, "1", 0, at + 20) == (False, SW.ALREADY.format(label=sit[2][1]))  # one vote a person
        assert situations.vote(g, "2", 1, at + 30)[0] and situations.vote(g, "3", 0, at + 40)[0]
        assert g["evo_xp"] == xp + 3 * situations.VOTE_XP  # hidden XP, whichever option
        assert situations.tick(v, at + situations.VOTE_SECONDS - 60) == []
        said = situations.tick(v, at + situations.VOTE_SECONDS + 1)
        assert said == [f"{sit[1].split(' ', 1)[0]} {sit[3][1]}"] and simple.kind(said[0], v) == "situation"
        assert g["pet"]["react"]["k"] == sit[4][1]
        assert pet.caption(g, at + situations.VOTE_SECONDS + 60).split("\n")[0] == f"{c.emoji} <b>{c.name}</b>: " + sit[3][1].replace("&", "&amp;")
        assert situations.vote(g, "4", 0, at + situations.VOTE_SECONDS + 60)[1] == SW.CLOSED
        assert situations.tick(v, at + 5 * H) == [] and g["situation"]["day"] == MONDAY  # one a day


@pytest.mark.parametrize("who", BEARS)
def test_situations_take_turns_without_repeats(who: str) -> None:
    with characters.use(who):
        g = bear()
        keys = []
        for d in range(len(SW.SITUATIONS[who])):
            g["situation"] = None
            keys.append(situations.pick(g, MONDAY + d))
        assert sorted(keys) == sorted(s[0] for s in SW.SITUATIONS[who])
        assert len(SW.SITUATIONS[who]) >= 10
        for key, q, a, r, pics in SW.SITUATIONS[who]:
            assert len(a) == 2 and len(r) == 2 and all(len(x) <= 30 for x in a) and all(pics)
            for word in ("token", "$", "price", "trade", "buy"):
                assert word not in (q + " ".join(r)).lower()


def test_a_vote_from_the_group_counts_once_and_never_for_goals(db: Session, clock: list[float], live: None) -> None:
    bot = Bot()
    setup(db, "gummy")
    with characters.use("gummy"):
        row, v, rnd = svc.load(db)
        v["game"]["last_care"] = clock[0]
        v["game"]["situation"] = None
        situations.tick(v, situations.start_at(e.day_key(clock[0])) + 60)
        v["game"]["situation"]["until"] = clock[0] + 600
        svc.save(db, row, v, rnd)
        db.commit()
    assert press(db, bot, "gummy", "sv:0").startswith("🗳 You voted")
    assert press(db, bot, "gummy", "sv:1").startswith("🗳 You've voted already")
    p = svc.players(db)[0].get("5") or {}
    assert not (p.get("counts") or {}) and game(db, "gummy")["situation"]["votes"] == {"5": 0}


# --- 11. rivalry -----------------------------------------------------------------------------------------------------------------------------


def test_the_visit_line_goes_on_the_game_message(db: Session, live: None, monkeypatch: pytest.MonkeyPatch) -> None:
    put(db)
    bot = Bot()
    with characters.use("gummy"):
        row, v, rnd = svc.load(db)
        asyncio.run(chat.on_action(db, bot, v, "🚪 BAKED is visiting the ward. He's in GUMMY's bed.", NINE))
    assert not bot.calls and simple.last_line(v["game"], NINE + 60).startswith("🚪 BAKED is visiting")
