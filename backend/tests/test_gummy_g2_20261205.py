"""G2 of the GUMMY / BAKED simplification (owner, 2026-12-05: "Serious illness and cooperative recovery without permanent death. One simple daily
care score. Weekly community competition with a visible trophy. Equal underlying rules for both characters. Keep everything simple ... Preserve
player progress and existing rewards."). TEST FIXTURES: made-up people, fixed times, a fake Telegram."""

from __future__ import annotations

import asyncio
import copy
import random
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import activity, characters, chat, g2_words as G, league, pet
from app.gummy_game import engine as e
from app.gummy_game import service as svc
from app.models.exchange import ExSetting
from app.models.gummy_life import GgActivity, GgLeague
from tests.test_gummy_g1_20261204 import BEARS, bear, clock, press  # noqa: F401 - clock is a fixture
from tests.test_league_20261202 import MONDAY, NINE, S, Bot, put

H = 3600.0


def floor(g: dict[str, Any]) -> None:
    """Left alone long enough: health at the gentle floor, food empty."""
    g["stats"].update(health=e.GENTLE_FLOOR, food=0, happy=20)


def job(g: dict[str, Any], start: float, hours: float, step: float = 600) -> list[str]:
    """The minute job, every `step` seconds (engine then pet, as service.tick_job), from start for `hours`."""
    said: list[str] = []
    rnd = e.Rnd(1)
    g["last_tick"] = g["pet"]["t"] = start
    t = start
    while t < start + hours * H - 1e-6:
        t += step
        said += e.tick(g, t, rnd)
        said += pet.tick(g, t, random.Random(1))
    return said


def equal(g: dict[str, Any]) -> dict[str, Any]:
    """What service.load does to a game with the pet on: equal rules, bosses paused."""
    svc.equal_rules(g)
    g["no_bosses"] = not e.BOSSES
    return g


# --- serious illness ---------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", BEARS)
def test_hours_of_awake_neglect_make_him_critical_and_nothing_he_has_is_lost(who: str) -> None:
    with characters.use(who):
        g = equal(bear())
        g["pet"]["wardrobe"] = ["chefhat"]
        g.update(stage=2, evo_xp=1500)
        floor(g)
        said = job(g, NINE, pet.CRITICAL_HOURS - 0.5)
        assert not g["pet"]["critical"] and not [x for x in said if x.startswith("🏥")]
        said = job(g, NINE + (pet.CRITICAL_HOURS - 0.5) * H, 0.6)
        assert g["pet"]["critical"] and [x for x in said if x.startswith("🏥")] and chat.is_big(G.CRITICAL[who])
        assert not g["dead"] and g["stage"] == 2 and g["evo_xp"] == 1500 and g["pet"]["wardrobe"] == ["chefhat"]
        assert pet.look(g, NINE + 4 * H).split("/")[2] == "critical"
        lines = pet.caption(g, NINE + 4 * H).split("\n")
        assert lines[0].startswith("🏥") and lines[1] == "🏥 Nurse him back together: 0/2 people"
        assert pet.need(g, NINE + 4 * H)[0] == "cure" and pet.cure_action(g) == "heal"
        assert any(b["text"] == "💊 Cure" and b.get("style") == "success" for r in pet.buttons(g, NINE + 4 * H, "x:") for b in r)
        job(g, NINE + 4 * H, 30)  # it never gets worse, and never deadly, however long
        assert g["pet"]["critical"] and not g["dead"] and g["stats"]["health"] >= e.GENTLE_FLOOR


def test_a_night_never_counts_towards_it() -> None:
    g = equal(bear())
    floor(g)
    eleven = NINE + 14 * H  # 23:00 Dubai
    job(g, eleven, 9)  # 23:00 to 08:00: one awake hour before midnight, one after 07:00
    assert not g["pet"]["critical"] and abs(g["pet"]["neglect"] - 2.0) < 0.01
    assert g["stats"]["health"] == e.GENTLE_FLOOR  # and the night took nothing


def test_server_downtime_never_counts_towards_it() -> None:
    g = equal(bear())
    floor(g)
    job(g, NINE, 1)
    assert abs(g["pet"]["neglect"] - 1.0) < 0.01
    g["last_tick"] = g["pet"]["t"]
    t = NINE + 7 * H  # the job was down for six awake hours: one catch-up tick
    e.tick(g, t, e.Rnd(1))
    pet.tick(g, t, random.Random(1))
    assert not g["pet"]["critical"] and abs(g["pet"]["neglect"] - 1.0) < 0.01
    job(g, t, 1.5)
    assert not g["pet"]["critical"]
    job(g, t + 1.5 * H, 0.6)
    assert g["pet"]["critical"]  # three running hours in all


def test_any_care_that_lifts_him_starts_the_count_again() -> None:
    g = equal(bear())
    floor(g)
    job(g, NINE, 2.5)
    g["stats"]["food"] = 18  # somebody fed him
    job(g, NINE + 2.5 * H, 0.2)
    assert g["pet"]["neglect"] == 0 and not g["pet"]["critical"]


@pytest.mark.parametrize("who", BEARS)
def test_recovery_needs_different_people(who: str) -> None:
    with characters.use(who):
        g = equal(bear())
        pet.critical(g, NINE)
        g["today_n"] = {"day": MONDAY, "n": 5}

        def tap(uid: str, action: str = "feed", name: str = "") -> dict[str, Any]:
            player = e.new_player(name or "P" + uid)
            return pet.after_act(g, player, uid, name or "P" + uid, action, NINE + 60, [], random.Random(1))

        out = tap("1")
        assert out["nurse"] == "🏥 You're nursing him: 1/3 people. 2 more people and he pulls through."
        for action in ("slap", "wash", "feed", "heal"):  # one person, every kind of care: still one person
            out = tap("1", action)
        assert out["nurse"].startswith("🏥 You're already nursing him (1/3)") and g["pet"]["critical"]
        assert tap("2", "wash")["nurse"].endswith("One more person and he pulls through!")
        out = tap("3", "heal", "Cy")
        assert not g["pet"]["critical"] and out["saved_by"] == ["1", "2", "3"] and out["cured"] == G.SAVED[who].format(names="P1, P2 and Cy")
        assert out["announce"] == [out["cured"]] and chat.is_big(out["cured"])
        assert g["pet"]["react"]["k"] == "recover" and g["stats"]["health"] >= pet.RECOVER_HEALTH and g["pet"]["saved"] == 1
        assert pet.look(g, NINE + 120).split("/")[7] == "recover"


def test_a_small_group_needs_two_and_nobody_can_save_him_alone() -> None:
    g = equal(bear())
    pet.critical(g, NINE)
    assert pet.nursing(g, NINE) == (0, 2)  # nobody has played today yet
    g["today_n"] = {"day": MONDAY, "n": 1}
    for _ in range(5):
        pet.after_act(g, e.new_player("A"), "1", "A", "feed", NINE + 60, [], random.Random(1))
    assert g["pet"]["critical"]
    g["today_n"] = {"day": MONDAY, "n": 2}
    pet.after_act(g, e.new_player("B"), "2", "B", "slap", NINE + 90, [], random.Random(1))
    assert not g["pet"]["critical"]


def test_nursing_him_back_in_the_group_thanks_everyone_and_gives_the_achievement(db: Session, clock: list[float]) -> None:
    bot = Bot()
    with characters.use("gummy"):
        row, v, rnd = svc.load(db)
        pet.critical(v["game"], clock[0])
        v["game"]["last_tick"] = v["game"]["pet"]["t"] = clock[0]
        svc.save(db, row, v, rnd)
        db.commit()
    text = press(db, bot, "gummy", "feed", 1, "Ann")
    assert "🏥 You're nursing him: 1/2 people." in text  # only one person has played today
    text = press(db, bot, "gummy", "feed", 2, "Bob")  # two people played today: two are enough
    assert text.startswith("🎉 GUMMY PULLED THROUGH! Thank you, Ann and Bob.") and text.endswith("🏅 Lifesaver!") and len(text) <= 200
    with characters.use("gummy"):
        g = svc.load(db)[1]["game"]
        ps = svc.players(db)[0]
    assert not g["pet"]["critical"] and "🏥" not in pet.caption(g, clock[0]) and g["pet"]["react"]["k"] == "recover"
    saved = [p for p in ps.values() if "saved" in p["achievements"]]
    assert {p["name"] for p in saved} == {"Ann", "Bob"} and all(p["counts"]["saved"] == 1 for p in saved)
    said = [c[1][1] for c in bot.calls if c[0] == "send_message"]
    assert any("PULLED THROUGH" in x and "Ann and Bob" in x for x in said)  # the thank-you post in the group
    assert "doesn't need medicine" in press(db, bot, "gummy", "cure", 3, "Cy")
    assert db.scalar(select(GgActivity.kind).where(GgActivity.who == activity.GAME)) == "recovered"


def test_a_dead_bear_from_before_comes_back_critical_and_old_saves_load_without_loss(db: Session) -> None:
    put(db)
    with characters.use("baked"):
        row = db.get(ExSetting, characters.current().state_key)
        old = copy.deepcopy(dict(row.value))
        g = old["game"]
        for k in ("critical", "neglect", "saved"):  # a game saved before G2
            g["pet"].pop(k, None)
        g.update(dead=True, died_at=NINE, cause="starved", deaths=4, revives=3, evo_xp=2600, stage=3)
        g["pet"]["wardrobe"] = ["party", "chefhat"]
        g["stats"].update(health=0, food=0)
        row.value = old
        db.commit()
        _, v, _ = svc.load(db)
        n = v["game"]
        assert not n["dead"] and n["pet"]["critical"] and n["stats"]["health"] == e.GENTLE_FLOOR
        assert (n["deaths"], n["revives"], n["evo_xp"], n["stage"], n["pet"]["wardrobe"]) == (4, 3, 2600, 3, ["party", "chefhat"])
        assert n["pet"]["neglect"] == 0 and n["pet"]["saved"] == 0
        pet.ensure(n, False, NINE)  # with the pet off the old engine stands: nothing here changes it
        n["dead"] = True
        pet.upgrade(n, NINE)
        assert n["dead"]


# --- equal rules ----------------------------------------------------------------------------------------------------------------------------------


def test_both_bears_follow_the_same_numbers() -> None:
    out = {}
    for who in BEARS:
        with characters.use(who):
            g = equal(bear())
            job(g, NINE, 10)
            g2 = equal(bear())
            g2["stats"]["happy"] = 50
            pet.after_act(g2, e.new_player("A"), "1", "A", "wash", NINE, [], random.Random(1))
            out[who] = ({k: g["stats"][k] for k in ("food", "happy", "hygiene", "energy", "affection", "health")}, g2["stats"]["happy"],
                        sorted(e._mission_for(MONDAY + i, None, True)["goal"] for i in range(3)))
    assert out["gummy"] == out["baked"]
    with characters.use("gummy"):  # their own rules files still differ (GUMMY's missions are bigger): the equal ones are what's played
        assert sorted(e._mission_for(MONDAY + i)["goal"] for i in range(3)) != out["gummy"][2]
    with characters.use("baked"):
        g = equal(bear())
        before = dict(g["stats"])
        g["next_event_at"] = NINE + 60
        said = e.tick(g, NINE + 600, e.Rnd(2))
        assert said and said[0].startswith("📰") and g["stats"]["happy"] == pytest.approx(before["happy"] - 3.5 * 600 / H, abs=0.02)


# --- one daily care score ---------------------------------------------------------------------------------------------------------------------------


def day(stat: float, players: int, usual: int | None = None, taps: int = 1) -> dict[str, Any]:
    r = league._empty()
    r.update(n=600, sum={k: stat * 600 for k in league.STATS})
    r["care"] = {str(i): {"feed": taps} for i in range(players)}
    v: dict[str, Any] = {"league": {str(MONDAY): r}, "daily": {str(MONDAY): {"players": [str(i) for i in range(players)], "actions": {"feed": taps * players}}}}
    if usual is not None:
        for d in range(1, 4):
            v["daily"][str(MONDAY - d)] = {"players": [f"u{i}" for i in range(usual)]}
    return v


def test_the_score_is_one_number_care_and_together() -> None:
    f = league.simple_facts(day(80, 4, usual=5), MONDAY)
    assert (f["care"], f["carers"], f["target"], f["together"]) == (80, 4, 4, 100)
    s = league.simple_score({"gummy": f})["gummy"]
    assert s["total"] == 88 and isinstance(s["total"], int) and sum(w for w, _, _ in league.SIMPLE_ROUNDS.values()) == 100
    assert league.simple_score({"x": league.simple_facts(day(100, 9, usual=3), MONDAY)})["x"]["total"] == 100
    assert league.simple_score({"x": league.simple_facts({}, MONDAY)})["x"]["total"] == 0


def test_one_person_tapping_all_day_doesnt_raise_it() -> None:
    once, spam = (league.simple_score({"x": league.simple_facts(day(70, 1, usual=4, taps=t), MONDAY)})["x"]["total"] for t in (1, 60))
    assert once == spam
    together = league.simple_score({"x": league.simple_facts(day(70, 4, usual=4), MONDAY)})["x"]["total"]
    assert together > spam


def test_a_small_group_has_the_same_chance_as_a_big_one() -> None:
    big = league.simple_facts(day(75, 40, usual=50), MONDAY)
    small = league.simple_facts(day(75, 3, usual=3), MONDAY)
    s = league.simple_score({"gummy": big, "baked": small})
    assert s["gummy"]["total"] == s["baked"]["total"] and big["target"] == 40 and small["target"] == 3
    assert league.target(None) == 3 and league.target(1) == 2  # never fewer than two people for "together"


def test_the_caption_shows_the_score_and_the_week_when_it_means_something() -> None:
    g = bear()
    g["league_today"] = {"day": MONDAY, "gummy": 64, "baked": 58, "week": None}
    assert pet.score_line(g, NINE) == "⚔️ Care today: 🍬 GUMMY 64 · BAKED 💚 58"
    g["league_today"]["week"] = {"gummy": 3, "baked": 2}
    assert pet.score_line(g, NINE) == "⚔️ Care today: 🍬 GUMMY 64 · BAKED 💚 58 · 🏆 week 3–2"
    assert pet.caption(g, NINE).split("\n")[-1] == pet.score_line(g, NINE)


# --- the weekly trophy -----------------------------------------------------------------------------------------------------------------------------


def put_day(db: Session, d: int, care: dict[str, float], people: dict[str, int]) -> None:
    for who, chat_id in (("gummy", -100), ("baked", -200)):
        c = characters.get(who)
        row = db.get(ExSetting, c.state_key)
        v = copy.deepcopy(dict(row.value)) if row is not None else {"game": bear(), "msg": {"chat": chat_id, "id": 5}}
        r = league._empty()
        r.update(n=600, sum={k: care[who] * 600 for k in league.STATS})
        v.setdefault("league", {})[str(d)] = r
        v.setdefault("daily", {})[str(d)] = {"players": [str(i) for i in range(people[who])]}
        db.merge(ExSetting(key=c.state_key, value=v, updated_at=utcnow()))
    db.commit()


def results(db: Session, now: float) -> dict[str, list[str]]:
    out = {}
    for who in BEARS:
        with characters.use(who):
            row, v, rnd = svc.load(db)
            out[who] = league.tick(db, S, v, now)["big"]
            svc.save(db, row, v, rnd)
    db.commit()
    return out


def season(db: Session, winners: list[str]) -> dict[str, list[str]]:
    """A season week: each day the given bear is better looked after ("" = an exact tie); returns Monday's result posts."""
    put(db)
    db.merge(ExSetting(key=league.KEY, value={"first_week": league.week_of(MONDAY)}, updated_at=utcnow()))
    db.commit()
    for i, w in enumerate(winners):
        put_day(db, MONDAY + i, {"gummy": 90 if w == "gummy" else 60, "baked": 90 if w == "baked" else 60}, {"gummy": 3, "baked": 3})
        said = results(db, NINE + (i + 1) * e.DAY)
    return said


def test_the_day_result_is_two_numbers_and_the_week_so_far(db: Session) -> None:
    said = season(db, ["gummy", "baked", "gummy"])
    assert said["gummy"][0].startswith("🏆 GUMMY won the day! Yesterday's care score: 🍬 GUMMY 94 · BAKED 💚 76.")  # 60% care + 40% together
    assert said["gummy"][0].endswith("This week: GUMMY 2 · BAKED 1.") and said["baked"][0].endswith("This week: GUMMY 2 · BAKED 1.")
    with characters.use("gummy"):
        _, v, _ = svc.load(db)
        league.tick(db, S, v, NINE + 3 * e.DAY + 600)
        assert v["game"]["league_today"]["week"] == {"gummy": 2, "baked": 1}
        assert "K" in pet.look(v["game"], NINE + 3 * e.DAY + 600).split("/")[8]


def test_most_days_wins_the_week_and_holds_the_trophy(db: Session) -> None:
    said = season(db, ["baked", "baked", "gummy", "baked", "gummy", "baked", "gummy"])
    week = [x for x in said["gummy"] if "WEEK OVER" in x]
    assert week == [G.WEEK_WIN.format(winner="BAKED", a=4, b=3, quote=G.WEEK_QUOTE["gummy"]["lose"])] and "4 to 3 days" in week[0]
    assert [x for x in said["baked"] if "WEEK OVER" in x] == [G.WEEK_WIN.format(winner="BAKED", a=4, b=3, quote=G.WEEK_QUOTE["baked"]["win"])]
    monday = NINE + 7 * e.DAY
    with characters.use("baked"):
        g = svc.load(db)[1]["game"]
        assert pet.has_trophy(g, monday + 3600) and "T" in pet.look(g, monday + 60).split("/")[8] and g["pet"]["react"]["k"] == "trophy"
        assert pet.has_trophy(g, monday + 7 * e.DAY - 60) and not pet.has_trophy(g, monday + 7 * e.DAY + 60)  # until next Monday's result
        assert "champ_belt" in g["pet"]["wardrobe"]  # the champion's outfit, as before
    with characters.use("gummy"):
        g = svc.load(db)[1]["game"]
        assert not pet.has_trophy(g, monday + 3600) and "T" not in pet.look(g, monday + 3600).split("/")[8]
    assert db.query(GgLeague).filter_by(kind="season").one().winner == "baked"


def test_equal_days_go_to_points_and_a_perfect_tie_is_shared(db: Session) -> None:
    said = season(db, ["baked", "gummy", "", "", "", "", ""])
    assert "A perfect tie" in [x for x in said["gummy"] if "WEEK OVER" in x][0]
    for who in BEARS:
        with characters.use(who):
            assert pet.has_trophy(svc.load(db)[1]["game"], NINE + 7 * e.DAY + 3600)  # both hold it
    assert db.query(GgLeague).filter_by(kind="season").one().winner is None


def test_on_equal_days_the_care_points_decide(db: Session) -> None:
    put(db)
    db.merge(ExSetting(key=league.KEY, value={"first_week": league.week_of(MONDAY)}, updated_at=utcnow()))
    db.commit()
    plan = [(90, 60), (60, 70), (70, 70), (70, 70), (70, 70), (70, 70), (70, 70)]  # GUMMY wins by more on his day
    for i, (a, b) in enumerate(plan):
        put_day(db, MONDAY + i, {"gummy": a, "baked": b}, {"gummy": 3, "baked": 3})
        said = results(db, NINE + (i + 1) * e.DAY)
    line = [x for x in said["baked"] if "WEEK OVER" in x][0]
    assert "1 day each, so the care points decide: GUMMY" in line
    with characters.use("gummy"):
        assert pet.has_trophy(svc.load(db)[1]["game"], NINE + 7 * e.DAY + 3600)


def test_the_scoreboard_and_rules_say_the_simple_rules(db: Session) -> None:
    put(db)
    t = league.rules_text(False)
    assert "💗 60" in t and "🤝 40" in t and "same for both bears" in t and "challenge" not in t.lower()
    b = league.board(db, NINE)
    assert "💗 Care" in b and "🤝 Together" in b and "⚖️" not in b
    assert len(league.popup(db, "gummy", NINE)) <= 200 and "care score" in league.popup(db, "gummy", NINE)


# --- pictures and the log ----------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", BEARS)
def test_the_new_picture_states_render_even_before_they_are_drawn(who: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.gummy_game import pixel_art

    monkeypatch.setattr(pixel_art, "style", lambda: "pixel")
    with characters.use(who):
        g = bear()
        pet.critical(g, NINE)
        assert svc._gif(svc.look(g, NINE + 60)).startswith(b"GIF")
        g["pet"]["react"] = {"k": "recover", "until": NINE + 90}
        g["trophy"] = {"week": 1, "until": NINE + e.DAY}
        g["pet"]["critical"] = None
        lk = svc.look(g, NINE + 60)
        assert "/recover/" in lk and "T" in lk.split("/")[8] and svc._gif(lk).startswith(b"GIF")
        g["pet"]["react"] = {"k": "trophy", "until": NINE + 90}
        assert svc._gif(svc.look(g, NINE + 60)).startswith(b"GIF")


def test_game_moments_are_logged_without_anyone_in_them(db: Session) -> None:
    with characters.use("gummy"):
        activity.event(db, "critical", NINE)
        activity.record(db, 5, "feed", False, NINE)
        db.commit()
        r = activity.report(db, "gummy", MONDAY)
    assert r["active"] == 1 and r["events"] == {"critical": 1, "recovered": 0, "trophy": 0}
