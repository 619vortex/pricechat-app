"""The GUMMY VS BAKED Tamagotchi League (app/gummy_game/league.py). TEST FIXTURES: made-up people, fixed times, a fake Telegram client."""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import ads, art, characters, comedy, duo, league, pet, pet_words as W
from app.gummy_game import engine as e
from app.gummy_game import service as svc
from app.models.exchange import ExSetting
from app.models.gummy_life import GgLeague, GgPlayer
from app.models.intel import IntelJob

MONDAY = 20_790 - (20_790 + 3) % 7  # a Dubai day number that is a Monday
NINE = MONDAY * e.DAY - 4 * 3600 + 9 * 3600.0  # that Monday, 09:00 Dubai
S = SimpleNamespace(gummy_life_mode="live", baked_life_mode="live", gummy_goals_mode="off", baked_goals_mode="off", gummy_pet_mode="live", baked_pet_mode="live",
                    tg_ads_mode="live", versus_mode="live", league_mode="live", gummy_welcome_mode="off", gummy_passport_mode="off", baked_passport_mode="off",
                    comedy_mode="off", gummy_life_chat="", baked_life_chat="")


class Bot:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def __getattr__(self, name: str) -> Any:
        async def anything(*a: Any, **kw: Any) -> dict[str, Any]:
            self.calls.append((name, a, kw))
            return {"message_id": 7, "status": "member"}

        return anything

    def last(self, name: str) -> tuple:
        return next(c for c in reversed(self.calls) if c[0] == name)


def run(x: Any) -> Any:
    return asyncio.run(x)


@pytest.fixture(autouse=True)
def both_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.gummy_game.duo.active", lambda db, s: True)


def game() -> dict[str, Any]:
    g = e.new_state(NINE, e.Rnd(3))
    pet.ensure(g, True, NINE)
    return g


def put(db: Session, **leagues: Any) -> None:
    for who, chat in (("gummy", -100), ("baked", -200)):
        c = characters.get(who)
        db.merge(ExSetting(key=c.state_key, value={"game": game(), "msg": {"chat": chat, "id": 5, "link": f"https://t.me/{who}/5"}, "league": leagues.get(who) or {}}, updated_at=utcnow()))
    db.merge(ExSetting(key="gg_duo", value={"members": {"gummy": 6000, "baked": 3000}}, updated_at=utcnow()))
    db.commit()


def rec(people: int = 0, stat: float = 80, **kw: Any) -> dict[str, Any]:
    r = league._empty()
    r.update(n=10, sum=dict.fromkeys(league.STATS, stat * 10), weak=stat * 10, steady=10)
    r["care"] = {str(i): {"feed": 1, "wash": 1} for i in range(people)}
    r.update(kw)
    return r


def test_button_spam_is_worth_almost_nothing() -> None:
    v = {"game": game()}
    for i in range(40):
        league.on_care(v, "1", "feed", NINE + i * 301)
    eff = league.effective(v["league"][str(MONDAY)]["care"])
    assert eff["feed"] == 1.75 and v["league"][str(MONDAY)]["moments"] == 0
    many = {str(i): {a: 1} for i, a in enumerate(league.CARE * 2)}
    assert league.balance(league.effective(many)) == 100 and league.balance(eff) == 0


def test_a_team_moment_needs_three_people_with_three_different_kinds_soon_after_each_other() -> None:
    def moments(*taps: tuple[str, str, float]) -> int:
        v = {"game": game()}
        for u, a, t in taps:
            league.on_care(v, u, a, NINE + t)
        return v["league"][str(MONDAY)]["moments"]

    assert moments(("1", "feed", 0), ("2", "wash", 60), ("3", "heal", 120)) == 1
    assert moments(("1", "feed", 0), ("2", "feed", 60), ("3", "feed", 120)) == 0  # the same button
    assert moments(("1", "feed", 0), ("1", "wash", 60), ("1", "heal", 120)) == 0  # one person
    assert moments(("1", "feed", 0), ("1", "wash", 1), ("1", "heal", 2), ("2", "feed", 3), ("3", "feed", 4)) == 0  # two only copied the favourite
    assert moments(("1", "feed", 0), ("2", "wash", 60), ("3", "heal", 2000)) == 0  # too far apart
    v = {"game": game()}
    for k in range(10):
        for u, a in (("1", "feed"), ("2", "wash"), ("3", "heal")):
            league.on_care(v, u, a, NINE + k * 1300)
    assert v["league"][str(MONDAY)]["moments"] <= league.TEAM_MAX_EACH


def test_care_gives_less_each_time_and_always_costs_something_but_never_below_the_floor() -> None:
    g = game()
    g["stats"].update(food=20, happy=60, energy=60, affection=20)
    b = dict(g["stats"])
    g["stats"]["affection"] += 10
    league.soften(g, b, 0, "cuddle")
    assert g["stats"]["affection"] == 30 and g["stats"]["energy"] == 57
    b = dict(g["stats"])
    g["stats"]["affection"] += 10
    league.soften(g, b, 3, "cuddle")
    assert g["stats"]["affection"] == 32
    g["stats"]["energy"] = 15
    league.soften(g, dict(g["stats"]), 0, "cuddle")
    assert g["stats"]["energy"] == 15
    g["stats"]["energy"] = 12
    league.soften(g, dict(g["stats"]), 0, "cuddle")
    assert g["stats"]["energy"] == 12
    costly = {a for a in league.CARE if a in league.TRADEOFF or a in pet.COST or min([0, *e.RULES["actions"][a]["effects"].values()]) < 0}
    assert costly == set(league.CARE)


def test_nothing_counts_at_night() -> None:
    v = {"game": game()}
    night = NINE - 7 * 3600
    assert e.is_night(night)
    league.sample(v, night)
    assert league.on_care(v, "1", "feed", night) == [] and "league" not in v


def test_a_smaller_group_has_the_same_chance_and_a_day_is_100_points() -> None:
    assert sum(w for w, _, _ in league.ROUNDS.values()) == 100
    f = {"gummy": league.day_facts({"league": {str(MONDAY): rec(40)}}, 6000, MONDAY), "baked": league.day_facts({"league": {str(MONDAY): rec(20)}}, 3000, MONDAY)}
    s = league.score(f)
    assert s["gummy"]["total"] == s["baked"]["total"] and s["gummy"]["people"] == 10
    perfect = rec(0, 100, moments=8, care={str(i): {a: 1 for a in league.CARE} for i in range(12)})
    f = {w: league.day_facts({"league": {str(MONDAY): perfect}}, 3000, MONDAY) for w in ("gummy", "baked")}
    assert league.score(f)["gummy"]["total"] == 100


def test_there_is_a_different_challenge_every_weekday_and_each_is_0_to_100() -> None:
    keys = [league.challenge(MONDAY + i)["key"] for i in range(7)]
    assert len(set(keys)) == 7 and league.challenge(MONDAY + 7)["key"] == keys[0]
    busy = rec(0, 60, care={str(i): {a: 1 for a in league.CARE} for i in range(12)})
    lazy = rec(0, 60, care={"1": {"feed": 9}})
    for k in keys:
        for r in (busy, lazy, league._empty()):
            assert 0 <= league.challenge_value(k, r, league.effective(r["care"])) <= 100
    for k in ("school", "pace", "house"):
        assert league.challenge_value(k, busy, league.effective(busy["care"])) > league.challenge_value(k, lazy, league.effective(lazy["care"]))


def play_day(db: Session, day: int, strong: str) -> None:
    put(db, **{w: {str(day): rec(30, 90 if w == strong else 50)} for w in ("gummy", "baked")})


def results(db: Session, now: float) -> dict[str, list[str]]:
    out = {}
    for who in ("gummy", "baked"):
        with characters.use(who):
            row, v, rnd = svc.load(db)
            out[who] = league.tick(db, S, v, now)["big"]
            assert league.tick(db, S, v, now + 60)["big"] == []
            svc.save(db, row, v, rnd)
    db.commit()
    return out


def test_a_season_days_crown_champion_outfit_and_permanent_records(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(league, "SIMPLE", False)  # the six-round League, kept in the code (G2's own season test: test_gummy_g2_20261205)
    db.merge(ExSetting(key=league.KEY, value={"first_week": league.week_of(MONDAY)}, updated_at=utcnow()))
    for i in range(7):
        play_day(db, MONDAY + i, "baked" if i < 5 else "gummy")
        if i == 6:
            break
        said = results(db, NINE + (i + 1) * e.DAY)
        assert len(said["gummy"]) == len(said["baked"]) == 1 and ("BAKED won the day" in said["gummy"][0]) == (i < 5)
        with characters.use("baked" if i < 5 else "gummy"):
            g = svc.load(db)[1]["game"]
            assert league.crowned(g, NINE + (i + 1) * e.DAY + 3600) and not league.crowned(g, NINE + (i + 2) * e.DAY + 60)
            assert "K" in pet.look(g, NINE + (i + 1) * e.DAY + 3600).split("/")[-1]
        assert league.season_now(db, MONDAY + i + 1)["wins"]["baked"] == min(i + 1, 5)
    said = results(db, NINE + 7 * e.DAY)
    assert len(said["gummy"]) == 2 and "SEASON 1 CHAMPION: BAKED, 5 days to 2" in said["gummy"][1] and "SEASON 1 CHAMPION" in said["baked"][1]
    with characters.use("baked"):
        assert "champ_belt" in svc.load(db)[1]["game"]["pet"]["wardrobe"]
        stage = svc.load(db)[1]["game"]["stage"]
    with characters.use("gummy"):
        assert "champ_belt" not in svc.load(db)[1]["game"]["pet"]["wardrobe"]
    assert league.season_now(db, MONDAY + 7)["name"] == "Season 2" and league.season_now(db, MONDAY + 7)["played"] == 0
    assert stage == 0 and db.query(GgLeague).filter_by(kind="day").count() == 7 and db.query(GgLeague).filter_by(kind="season").count() == 1
    h = league.history(db)
    assert h["titles"] == {"gummy": 0, "baked": 1} and h["streak"] == ("baked", 5) and h["days"]["wins"] == {"gummy": 2, "baked": 5}
    assert [t["n"] for t in league.trophies(db, "baked")] == [1] and league.trophies(db, "gummy") == []
    league._record(db, "day", MONDAY, "gummy", {})  # a result can't be written twice
    assert db.scalar(select(GgLeague.winner).where(GgLeague.kind == "day", GgLeague.ref == MONDAY)) == "baked"
    assert "Season 1: 👑 BAKED (🍬 2–5 💚)" in league.history_text(db)


def test_the_champions_passport_trophy(db: Session) -> None:
    from app.members import gummy_passport
    from app.models.members import Badge, MemberBadge

    with characters.use("baked"):
        a = gummy_passport.ensure_account(db)
        db.commit()
        for n in (1, 2):
            league._prize(db, {"feed": [], "rev": 0}, SimpleNamespace(data={"n": n, "outfit": "champ_belt"}))
    db.commit()
    assert db.query(MemberBadge).join(Badge, Badge.id == MemberBadge.badge_id).filter(Badge.key == "league_champion", MemberBadge.member_id == a.id).count() == 1


def test_before_the_first_monday_it_is_the_pre_season(db: Session) -> None:
    put(db)
    with characters.use("gummy"):
        _, v, _ = svc.load(db)
        league.tick(db, S, v, NINE + 2 * e.DAY)
    assert league.season_now(db, MONDAY + 2)["name"] == "Pre-season" and league.season_now(db, MONDAY + 7)["name"] == "Season 1"


def test_a_day_it_was_not_running_has_no_result(db: Session) -> None:
    put(db)
    assert results(db, NINE) == {"gummy": [], "baked": []} and db.query(GgLeague).count() == 0


def test_a_tap_in_the_game_is_scored_softened_and_never_changes_the_daily_goal_reward(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    put(db)
    monkeypatch.setattr(svc.time, "time", lambda: NINE + 3600)
    bot = Bot()
    cq = lambda a: {"id": "1", "data": f"gg:{a}", "from": {"id": 5, "first_name": "Ann"}, "message": {"message_id": 5, "chat": {"id": -100, "type": "supergroup"}}}  # noqa: E731
    run(svc.handle_callback(db, bot, S, cq("cuddle")))  # G1: the first care asks to join the team first, and counts nothing
    assert "Join TEAM GUMMY" in bot.last("answer_callback")[1][1] and str(MONDAY) not in (svc.load(db)[1].get("league") or {})
    run(svc.handle_callback(db, bot, S, cq("join")))
    run(svc.handle_callback(db, bot, S, cq("cuddle")))
    _, v, _ = svc.load(db)
    assert v["league"][str(MONDAY)]["care"] == {"5": {"cuddle": 1}}
    run(svc.handle_callback(db, bot, S, cq("league")))
    text = bot.last("answer_callback")[1][1]
    assert "Today 🍬" in text and len(text) <= 200 and bot.last("answer_callback")[2]["alert"]
    src = open("app/gummy_game/goals.py", encoding="utf-8").read()
    assert "league" not in src and "versus" not in src
    off = SimpleNamespace(**{**S.__dict__, "league_mode": "off"})
    monkeypatch.setattr(svc.time, "time", lambda: NINE + 7200)
    run(svc.handle_callback(db, bot, off, cq("cuddle")))
    assert svc.load(db)[1]["league"][str(MONDAY)]["care"] == {"5": {"cuddle": 1}}
    assert db.query(GgPlayer).one().points == 2


def test_the_scoreboard_is_in_both_groups_and_the_private_bot_without_flooding(db: Session) -> None:
    put(db)
    bot = Bot()
    for chat in (-100, -200):
        assert run(league.command(db, bot, S, chat, True, 1, NINE))
    assert len(bot.calls) == 2 and "GUMMY VS BAKED" in bot.calls[0][1][1]
    run(league.command(db, bot, S, -100, True, 1, NINE + 60))
    run(league.command(db, bot, S, -999, True, 1, NINE))
    assert len(bot.calls) == 2  # every five minutes at most, and only in the bears' groups
    run(league.command(db, bot, S, 9, False))
    kb = bot.calls[-1][1][2]
    assert [b["callback_data"] for r in kb for b in r if "callback_data" in b] == ["lg:join:gummy", "lg:join:baked", *[f"lg:{k}" for k in league.tabs()]]
    assert "plan" not in league.tabs()  # G2: no weekday challenges with the one care score
    for k in league.tabs():
        run(league.handle_callback(db, bot, S, {"id": "1", "data": f"lg:{k}", "message": {"message_id": 3, "chat": {"id": 9}}}))
        text = bot.last("edit_message_text")[1][2]
        assert 20 < len(re.sub("<[^>]+>", "", text)) < 4000
    n = len(bot.calls)
    off = SimpleNamespace(**{**S.__dict__, "league_mode": "off"})
    assert run(league.command(db, bot, off, 9, False)) is False and len(bot.calls) == n


def test_the_rules_people_read_are_the_rules_that_are_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(league, "SIMPLE", False)  # the six-round League's rules (G2's: test_gummy_g2_20261205)
    t = league.rules_text()
    for w, icon, _ in league.ROUNDS.values():
        assert f"{icon} {w}" in t
    s = league.schedule_text(MONDAY + 2)
    assert all(c["name"] in s and c["rule"] in s for c in league.CHALLENGES) and s.count("👉") == 1 and "👉 <b>Wed" in s
    assert not re.search(r"\b(buy|sell|price|bet|wager)\b", s, re.I)


def test_advice_comes_from_the_real_numbers(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(league, "SIMPLE", False)  # the six-round League's advice (G2's: test_gummy_g2_20261205)
    put(db, gummy={str(MONDAY): rec(30, 95, moments=0)}, baked={str(MONDAY): rec(0, 95)})
    x = league.live(db, NINE)
    assert league.advice("gummy", x)[0] == "team" and "8 team moments left" in league.advice("gummy", x)[1]
    assert "Nobody" in league.advice("baked", x)[1]
    assert league.troll("gummy", x) and league.troll("baked", x)
    for w in ("gummy", "baked"):
        for words in (league.LEAD, league.TRAIL):
            assert set(words[w]) == {"team", "challenge"}


def test_the_ai_line_is_the_pcs_only_with_a_real_number_and_every_rule(db: Session) -> None:
    put(db, gummy={str(MONDAY): rec(30, 95)}, baked={str(MONDAY): rec(20, 60)})
    x = league.live(db, NINE)
    p = league.build("gummy", x)
    assert p["pc_only"] and not re.search(r"\d", re.sub(r"\{v\d\}", "", p["user"].split("What his")[1]))
    ok = {"text": "BAKED has {v2} points and a pillow, I have {v1} and a fever. Three of you, three different jobs, off you go."}
    line = league.accept(ok, p)
    assert line and f"{x['score']['gummy']['total']:g}" in line.replace(".00", "")
    for bad in ("BAKED is losing and everybody knows it here.", "He has 40 points and I have {v1}.", "Buy a token, {v1} is my score today.", "I have {v1} and he smokes weed all day.", "{v9} is the score of the day."):
        assert league.accept({"text": bad}, p) is None
    db.add(IntelJob(id=77, kind="growth.write", priority="bulk", route="pc", payload=p, status="done", attempts=1, max_attempts=2, shadow=False, expires_at=utcnow(), result_by="cloud", result={"output": ok}))
    db.commit()
    assert league.ai_line(db, {"ai": {"k": 77}}, "k") is None  # not the PC's
    db.get(IntelJob, 77).result_by = "pc"
    db.commit()
    assert league.ai_line(db, {"ai": {"k": 77}}, "k")


def test_the_old_matches_are_quiet_while_the_league_is_on(db: Session) -> None:
    put(db)
    db.merge(ExSetting(key="gg_duo", value={"friendship": 20, "history": [], "week": 1, "members": {}}, updated_at=utcnow()))
    db.commit()
    with characters.use("gummy"):
        _, v, _ = svc.load(db)
        assert not [x for x in duo.tick(db, S, v, NINE + 2 * 3600)["big"] if "wins the week" in x or "draw" in x]
        off = SimpleNamespace(**{**S.__dict__, "league_mode": "off"})
        db.merge(ExSetting(key="gg_duo", value={"friendship": 20, "history": [], "week": 1, "members": {}}, updated_at=utcnow()))
        db.commit()
        assert [x for x in duo.tick(db, off, v, NINE + 2 * 3600)["big"] if "GUMMY vs BAKED" in x]


def test_the_ads_onboarding_shows_the_league(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    put(db)
    bot = Bot()
    run(ads.start(db, bot, S, 9, 9, "ad_c_x"))
    cb = lambda d: {"id": "1", "data": d, "from": {"id": 9, "first_name": "Ann"}, "message": {"message_id": 33, "chat": {"id": 9, "type": "private"}}}  # noqa: E731
    act = bot.last("send_animation")[1][3][1][0]["callback_data"]
    assert act.startswith("tgad:act:baked:")
    run(ads.handle_callback(db, bot, S, cb(act)))
    done = bot.last("edit_animation")[1]
    assert "Today: GUMMY" in done[3] and len(done[3]) <= 300
    run(ads.handle_callback(db, bot, S, cb("tgad:league:baked")))
    assert "GUMMY VS BAKED" in bot.last("send_message")[1][1]


def test_champion_outfits_draw_and_are_only_won() -> None:
    for k in league.CHAMPION_OUTFITS:
        assert "need" not in W.OUTFITS[k] and art.frame("gummy", 1, "ok", 1, outfit=k).size == (art.W, art.W)
    plain, king = art.frame("baked", 1, "ok", 1), art.frame("baked", 1, "ok", 1, marks="K")
    assert plain.tobytes() != king.tobytes()
    assert comedy.FORBIDDEN.search(" ".join([*league.SEASON_WIN.values(), *league.SEASON_LOSE.values()])) is None
