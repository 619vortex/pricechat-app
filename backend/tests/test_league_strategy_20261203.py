"""The strategic League rules (app/gummy_game/strategy.py, LEAGUE_STRATEGY). TEST FIXTURES: made-up people, fixed times, a fake Telegram client."""

from __future__ import annotations

import random
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import characters, league, pet, strategy
from app.gummy_game import engine as e
from app.gummy_game import service as svc
from app.models.exchange import ExSetting
from app.models.gummy_life import GgTeam

from tests.test_league_20261202 import MONDAY, NINE, S, Bot, game, put, rec, run

LIVE = SimpleNamespace(**{**S.__dict__, "league_strategy": "live"})
PREVIEW = SimpleNamespace(**{**S.__dict__, "league_strategy": "preview"})
OWNER = 777


@pytest.fixture(autouse=True)
def both_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.gummy_game.duo.active", lambda db, s: True)
    monkeypatch.setattr("app.members.gummy_welcome.is_owner_tg", lambda db, uid: int(uid) == OWNER)


def taps(*kinds: tuple[str, float]) -> dict[str, Any]:
    r: dict[str, Any] = {}
    for i, (a, t) in enumerate(kinds):
        strategy.record(r, str(i), a, t, True)
    return r


def test_the_switch_is_off_unless_the_league_is_live_and_it_says_so() -> None:
    assert strategy.mode(S) == "off" and strategy.mode(LIVE) == "live" and strategy.mode(PREVIEW) == "preview"
    assert strategy.mode(SimpleNamespace(**{**LIVE.__dict__, "league_mode": "off"})) == "off"


def test_team_freshness_three_full_taps_an_hour_then_less() -> None:
    got = []
    r: dict[str, Any] = {}
    for i in range(9):
        got.append(strategy.fresh(r, "feed", NINE + i * 60))
        strategy.record(r, str(i), "feed", NINE + i * 60, True)
    assert got == [1, 1, 1, 0.6, 0.35, 0.2, 0.1, 0.1, 0.1]
    assert strategy.fresh(r, "wash", NINE + 600) == 1  # another kind is fresh
    assert strategy.fresh(r, "feed", NINE + 3600 + 6 * 60 + 1) == 1  # the rolling hour: only the last two are inside it
    assert strategy.fresh(taps(("feed", NINE), ("feed", NINE + 1), ("feed", NINE + 2)), "feed", NINE + 3601) == 1
    # the day's plan: its two kinds get four full taps an hour
    four = taps(*[("feed", NINE + i) for i in range(4)])
    assert strategy.fresh(four, "feed", NINE + 10, None) == 0.35 and strategy.fresh(four, "feed", NINE + 10, "feast") == 0.6
    assert strategy.fresh(taps(*[("feed", NINE + i) for i in range(3)]), "feed", NINE + 10, "feast") == 1


def test_freshness_stacks_with_the_persons_own_repeats() -> None:
    g = game()
    g["stats"].update(food=20)
    b = dict(g["stats"])
    g["stats"]["food"] += 18
    league.soften(g, b, 1, "feed", 0.6)  # the 2nd tap of the person (0.6) when the team has had 3 already (0.6)
    assert g["stats"]["food"] == e.r2(20 + 18 * 0.6 * 0.6)


def test_energy_is_the_budget_costs_tiredness_and_bedtimes() -> None:
    g = game()
    for a, d in (("feed", 2), ("heal", 3), ("cuddle", 1), ("wash", 0)):
        g["stats"]["energy"] = 50
        strategy.charge(g, a)
        assert g["stats"]["energy"] == 50 - d
    g["stats"]["energy"] = 16
    strategy.charge(g, "heal")
    assert g["stats"]["energy"] == e.GENTLE_FLOOR  # never below the gentle floor
    g["stats"]["energy"] = 12
    strategy.charge(g, "heal")
    assert g["stats"]["energy"] == 12  # already below it: nothing more taken
    tired = {**g["stats"], "energy": 20, "food": 30, "hygiene": 30}
    assert strategy.look({}, tired, "feed", NINE)["factor"] == 0.5 and strategy.look({}, tired, "rest", NINE)["factor"] == 1
    awake = {**tired, "energy": 80}
    assert strategy.look({}, awake, "rest", NINE)["factor"] == 0.3 and strategy.look({}, {**tired, "energy": 70}, "rest", NINE)["factor"] == 1


def test_useful_or_wasted() -> None:
    ok = {"health": 50, "happy": 50, "food": 50, "hygiene": 50, "energy": 50, "affection": 50, "iq": 50}

    def why(a: str, r: dict[str, Any] | None = None, **st: float) -> str | None:
        return strategy.look(r or {}, {**ok, **st}, a, NINE + 100)["why"]

    assert all(why(a) is None for a in league.CARE)
    assert why("feed", taps(*[("feed", NINE + i) for i in range(3)])) is None  # 0.6 is still useful
    assert why("feed", taps(*[("feed", NINE + i) for i in range(4)])) == "stale"  # 0.35
    assert why("feed", energy=24) == "tired" and why("rest", energy=10) is None
    assert why("feed", food=90) == "full" and why("feed", food=89) is None
    assert why("heal", health=90) == "healthy"
    assert why("rest", energy=71) == "awake"
    assert why("wash", hygiene=96) == "maxed" and why("wash", hygiene=95) is None and why("cuddle", affection=99) == "maxed"
    assert why("educate", iq=240) is None  # IQ isn't a need


def test_a_wasted_tap_is_not_punished() -> None:
    g = game()
    g["stats"].update(health=95, happy=50)
    before = dict(g["stats"])
    e._apply(g, e.RULES["actions"]["heal"]["useless_effects"])  # what the engine does to useless medicine
    assert g["stats"]["happy"] < 50
    strategy.unpunish(g, before, {"why": "healthy"})
    assert g["stats"]["happy"] == 50


def test_feedback_says_what_happened_and_what_to_do_instead() -> None:
    st = {"health": 60, "happy": 60, "food": 42, "hygiene": 20, "energy": 50, "affection": 60, "iq": 10}
    assert strategy.feedback({}, st, {**st, "food": 60}, "feed", {"useful": True, "why": None}, NINE) == "✅ Useful: food 42 → 60"
    stale = taps(*[("feed", NINE + i) for i in range(5)])
    said = strategy.feedback(stale, st, st, "feed", {"useful": False, "why": "stale", "plan": None}, NINE + 60)
    assert said.startswith("🙅 He's had enough snacks this hour.") and "Wash" in said  # his lowest need that is still fresh
    assert "first" in strategy.feedback({}, st, st, "feed", {"useful": False, "why": "tired"}, NINE)
    for why in ("full", "healthy", "awake", "maxed"):
        assert len(strategy.feedback({}, st, st, "heal", {"useful": False, "why": why, "plan": None}, NINE)) < 120


def test_plans_on_offer_and_the_winner() -> None:
    for d in range(MONDAY, MONDAY + 14):
        offer = strategy.offered(d, league.challenge(d)["key"])
        assert len(offer) == 3 and strategy.suited(league.challenge(d)["key"]) in offer
    assert {strategy.SUITS[c["key"]] for c in league.CHALLENGES} == {"spa", "feast", "study", "training"}
    d = MONDAY  # Spring Clean: Spa suits it
    offer = strategy.offered(d, "clean")
    other = next(p for p in offer if p != "spa")
    assert strategy.winner({}, d, "clean") == "spa"  # no votes
    assert strategy.winner({"1": other, "2": other, "3": "spa"}, d, "clean") == other  # plurality
    assert strategy.winner({"1": other, "2": "spa"}, d, "clean") == "spa"  # a tie
    third = next(p for p in offer if p not in ("spa", other))
    assert strategy.winner({"1": other, "2": third}, d, "clean") == "spa"  # a tie without the suited plan: still the suited plan
    out = next(p for p in strategy.PLAN_ORDER if p not in offer)
    assert strategy.winner({"1": out}, d, "clean") == "spa"  # a plan not on offer doesn't count


def test_the_plan_bonus() -> None:
    r = {"useful": {"wash": 2, "heal": 2, "feed": 8}}
    assert strategy.with_bonus(80, r, "spa") == 88.0
    r["useful"]["feed"] = 9
    assert strategy.with_bonus(80, r, "spa") == 80
    assert strategy.with_bonus(95, {"useful": {"wash": 1}}, "spa") == 100
    assert strategy.with_bonus(80, {}, "spa") == 80


def test_wellbeing_is_the_best_ten_awake_hours() -> None:
    r: dict[str, Any] = {}
    for h in range(17):
        t = NINE - 2 * 3600 + h * 3600 + 60  # 07:01 Dubai onwards
        x = 90 if h < 10 else 10
        strategy.sample(r, {"health": x, "happy": x, "food": x, "hygiene": x, "energy": x, "affection": x}, False, t)
    assert len(r["hours"]) == 17 and strategy.wellbeing(r) == 90
    r2: dict[str, Any] = {}
    strategy.sample(r2, {"health": 90, "happy": 60, "food": 30, "hygiene": 80, "energy": 80, "affection": 80}, False, NINE)
    assert strategy.wellbeing(r2) == 6.0  # one hour of (90 + 60 + 30) / 3, the other nine not played
    dead: dict[str, Any] = {}
    strategy.sample(dead, {"health": 90, "happy": 90}, True, NINE)
    assert strategy.wellbeing(dead) == 0
    v = {"game": game()}
    league.sample(v, NINE)
    assert "hours" not in v["league"][str(MONDAY)]  # strategy off: nothing new is kept
    league.sample(v, NINE + 60, True)
    assert v["league"][str(MONDAY)]["hours"]["9"][0] == 1


def test_teamwork_counts_useful_care_only_and_four_moments_are_full_marks() -> None:
    v = {"game": game()}
    said = []
    for u, a, ok in (("1", "feed", True), ("2", "wash", False), ("3", "heal", True)):
        said += league.on_care(v, u, a, NINE + int(u) * 60, ok, True)
    r = v["league"][str(MONDAY)]
    assert r["moments"] == 1 and r["s"]["moments"] == 0 and said == []  # the classic moment happened, not the strategic one
    said = []
    for k in range(5):
        for u, a in (("a", "feed"), ("b", "wash"), ("c", "heal")):
            said += league.on_care(v, f"{u}{k}", a, NINE + 3600 + k * 1300 + ord(u), True, True)
    assert r["s"]["moments"] == 5 and said == [f"🤝 Team moment {n}/4: 3 people, useful care, one bear." for n in range(1, 5)]
    f = league.day_facts_s(v, 3000, MONDAY, "spa", set())
    assert f["team"] == 100 and f["moments"] == 5 and f["useful"] == 17
    # preview: the strategic moments are counted, the classic one is announced
    v2 = {"game": game()}
    out = []
    for u, a in (("1", "feed"), ("2", "wash"), ("3", "heal")):
        out += league.on_care(v2, u, a, NINE + int(u), True, False)
    assert out == ["🤝 Team moment 1/8: 3 people, different care, one bear."] and v2["league"][str(MONDAY)]["s"]["moments"] == 1


def test_taking_part_counts_voters_and_any_care() -> None:
    r = rec(0)
    r["care"] = {"1": {"feed": 1}, "2": {"wash": 1, "heal": 1}}
    f = league.day_facts_s({"league": {str(MONDAY): r}}, 1000, MONDAY, None, {"2", "3", "4"})
    assert f["caretakers"] == 4 and f["people"] == 4 and f["voters"] == 3
    assert league.day_facts({"league": {str(MONDAY): r}}, 1000, MONDAY)["caretakers"] == 1  # the classic rule: two kinds


def test_a_strategic_day_is_at_most_100_and_a_perfect_one_is_100() -> None:
    assert sum(w for w, _, _ in strategy.ROUNDS.values()) == 100
    perfect = rec(0, 100, care={str(i): {a: 1 for a in league.CARE} for i in range(12)})
    perfect["hours"] = {str(h): [60, 6000.0] for h in range(7, 24)}
    perfect["s"] = {"window": [], "moments": 6, "inm": {}}
    perfect["useful"] = {"wash": 10, "heal": 10}
    f = {w: league.day_facts_s({"league": {str(MONDAY): perfect}}, 3000, MONDAY, "spa", set()) for w in ("gummy", "baked")}
    s = league.score(f)
    assert s["gummy"]["total"] == 100 and set(s["gummy"]) == {*strategy.ROUNDS, "total"}
    for stat in (0, 37, 64, 100):
        some = rec(5, stat)
        some["hours"] = {str(h): [10, stat * 10.0] for h in range(7, 24)}
        f = {"gummy": league.day_facts_s({"league": {str(MONDAY): some}}, 3000, MONDAY, "spa", {"x"}), "baked": league.day_facts_s({}, 9000, MONDAY, None, set())}
        assert all(0 <= x["total"] <= 100 for x in league.score(f).values())


def test_equal_bears_only_while_strategy_is_live() -> None:
    def drained(who: str, on: bool) -> dict[str, float]:
        with characters.use(who):
            g = e.new_state(NINE, e.Rnd(3))
            pet.ensure(g, True, NINE)
            g["stats"].update(food=90, happy=90, hygiene=90, energy=90, affection=90)
            g["next_event_at"] = None
            g["boss_plan"] = {"day": MONDAY, "at": NINE + 10 * e.DAY, "key": "x", "spawned": True}
            strategy.equalize(g, on)
            e.tick(g, NINE + 3600, e.Rnd(1))
            pet.tick(g, NINE + 3600, random.Random(1))
            return {k: g["stats"][k] for k in ("food", "happy", "hygiene", "energy", "affection")}

    assert drained("gummy", True) == drained("baked", True)
    assert drained("gummy", True) == pytest.approx({"food": 83.5, "happy": 86.5, "hygiene": 87.75, "energy": 86.5, "affection": 89.1}, abs=0.1)
    assert drained("gummy", False) != drained("baked", False)
    g = game()
    strategy.equalize(g, True)
    strategy.equalize(g, False)
    assert "equal_decay" not in g


def team(db: Session, uid: int, who: str) -> None:
    db.add(GgTeam(tg_user_id=uid, team=who, week=(MONDAY + 3) // 7))
    db.commit()


def test_the_vote_one_per_account_changeable_until_midnight_for_their_own_team(db: Session) -> None:
    put(db)
    team(db, 11, "gummy")
    team(db, 12, "gummy")
    team(db, 13, "baked")
    offer = strategy.offered(MONDAY + 1, league.challenge(MONDAY + 1)["key"])
    best = strategy.suited(league.challenge(MONDAY + 1)["key"])
    other = next(p for p in offer if p != best)
    assert "opens at 09:00" in league.vote(db, LIVE, 11, other, NINE - 60)  # before the results
    assert "You voted" in league.vote(db, LIVE, 11, best, NINE + 60)
    assert "changed your vote" in league.vote(db, LIVE, 11, other, NINE + 120)
    league.vote(db, LIVE, 12, other, NINE + 180)
    league.vote(db, LIVE, 13, best, NINE + 240)
    assert "join a team" in league.vote(db, LIVE, 99, best, NINE)
    assert league.vote(db, S, 11, best, NINE) == "Not yet."  # strategy off
    late = NINE + 15 * 3600 - 60  # 23:59 Dubai
    league.vote(db, LIVE, 12, other, late)
    assert "opens at 09:00" in league.vote(db, LIVE, 12, best, late + 120)  # 00:01: closed
    vs = league.votes(db)
    assert vs[str(MONDAY + 1)] == {"gummy": {"11": other, "12": other}, "baked": {"13": best}}
    assert league.plan_of(vs, "gummy", MONDAY + 1) == other and league.plan_of(vs, "baked", MONDAY + 1) == best
    assert league.voters_of(vs, "gummy", MONDAY) == {"11", "12"}
    league.vote(db, LIVE, 12, best, NINE + 300)
    assert league.plan_of(league.votes(db), "gummy", MONDAY + 1) == best  # one each: a tie goes to the plan that suits the challenge
    assert league.vote(db, PREVIEW, 11, best, NINE) == "Not yet."  # preview: only the owner
    team(db, OWNER, "baked")
    assert "You voted" in league.vote(db, PREVIEW, OWNER, best, NINE)


def cq(a: str, uid: int, chat: int = -100) -> dict[str, Any]:
    return {"id": "1", "data": f"gg:{a}", "from": {"id": uid, "first_name": f"P{uid}"}, "message": {"message_id": 5, "chat": {"id": chat, "type": "supergroup"}}}


def stats(db: Session, **st: float) -> None:
    for uid in (*range(1, 7), OWNER):  # G1: everybody here already joined TEAM GUMMY (a team is never given silently)
        team(db, uid, "gummy")
    with characters.use("gummy"):
        row, v, rnd = svc.load(db)
        v["game"]["stats"].update(st)
        v["game"]["last_tick"] = NINE + 3600
        v["game"]["pet"]["t"] = NINE + 3600
        v["game"]["hug_at"] = NINE + 3600  # no group hug in these taps (a hug is everybody's and is never softened)
        v["team_at"] = dict.fromkeys(("feed", "heal", "slap", "educate", "exercise"), NINE + 3600)  # nor a fun.py scene
        v["game"]["boss_plan"] = {"day": MONDAY, "at": NINE + 10 * 3600, "key": e.RULES["boss"]["list"][0]["key"], "spawned": True}
        svc.save(db, row, v, rnd)
    db.commit()


def test_a_tap_live_freshness_energy_and_the_private_answer(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    put(db)
    monkeypatch.setattr(svc.time, "time", lambda: NINE + 3600)
    stats(db, food=10, energy=60, hygiene=60, happy=60, health=60, affection=60)
    bot = Bot()
    food = []
    for uid in range(1, 6):
        run(svc.handle_callback(db, bot, LIVE, cq("feed", uid)))
        food.append(svc.load(db)[1]["game"]["stats"]["food"])
    gains = [round(b - a, 2) for a, b in zip([10, *food], food)]
    assert gains == [18, 18, 18, 10.8, 6.3]
    toast = bot.last("answer_callback")[1][1]
    assert toast.startswith("🙅 He's had enough snacks this hour.") and len(toast) <= 200
    _, v, _ = svc.load(db)
    r = v["league"][str(MONDAY)]
    # G2: with the pet on both bears always drain alike (strategy's numbers, plus IQ)
    assert r["useful"] == {"feed": 4} and r["taps"] == 5 and v["game"]["equal_decay"] == {**strategy.EQUAL_DECAY, "iq": pet.EQUAL_DECAY["iq"]}
    assert v["game"]["stats"]["energy"] == 60 - 2 * 5  # every snack costs 2 energy
    run(svc.handle_callback(db, bot, LIVE, cq("wash", 6)))
    assert bot.last("answer_callback")[1][1].startswith("✅ Useful: cleanliness")


def test_a_tap_too_tired_gives_half(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    put(db)
    monkeypatch.setattr(svc.time, "time", lambda: NINE + 3600)
    stats(db, energy=20, hygiene=10, food=60)
    bot = Bot()
    run(svc.handle_callback(db, bot, LIVE, cq("wash", 1)))
    assert svc.load(db)[1]["game"]["stats"]["hygiene"] == 10 + 35 * 0.5
    assert "Too tired" in bot.last("answer_callback")[1][1]


def test_preview_changes_nothing_and_only_the_owner_hears_it(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    put(db)
    monkeypatch.setattr(svc.time, "time", lambda: NINE + 3600)
    stats(db, food=10, energy=60)
    bot = Bot()
    for uid in (1, 2, 3, 4):
        run(svc.handle_callback(db, bot, PREVIEW, cq("feed", uid)))
    assert not bot.last("answer_callback")[1][1].startswith(("✅", "🙅", "🧪"))  # an ordinary player: the toast as it was
    run(svc.handle_callback(db, bot, PREVIEW, cq("feed", OWNER)))
    assert bot.last("answer_callback")[1][1].startswith("🧪 🙅 He's had enough snacks")
    _, v, _ = svc.load(db)
    assert v["game"]["stats"]["food"] == 100  # full effect every time: nothing was softened by the strategy
    assert v["game"]["stats"]["energy"] == 60 and v["game"]["equal_decay"] == pet.EQUAL_DECAY  # G2's equal bears, not the strategy's
    assert v["league"][str(MONDAY)]["taps"] == 5  # but it was counted for the preview
    put(db)
    plain = league.board(db, NINE + 3600, PREVIEW)
    mine = league.board(db, NINE + 3600, PREVIEW, owner=True)
    assert "Strategy preview" not in plain and "Strategy preview" in mine and "New score" in mine and "💖" in mine
    run(league.command(db, bot, PREVIEW, OWNER, False, now=NINE + 3600))
    kb = bot.last("send_message")[1][2]
    assert any(b.get("callback_data", "").startswith("lg:vote:") for r in kb for b in r)
    run(league.command(db, bot, PREVIEW, 5, False, now=NINE + 3600))
    kb = bot.last("send_message")[1][2]
    assert not any(b.get("callback_data", "").startswith("lg:vote:") for r in kb for b in r) and "Strategy preview" not in bot.last("send_message")[1][1]


def test_vote_buttons_on_the_board_live(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    put(db)
    team(db, 11, "gummy")
    monkeypatch.setattr(league.time, "time", lambda: NINE + 3600)
    bot = Bot()
    assert run(league.command(db, bot, LIVE, -100, True, 1, NINE + 3600))
    text, kb = bot.calls[-1][1][1], bot.calls[-1][1][2]
    votes = [b["callback_data"] for b in kb[0]]
    assert len(votes) == 3 and all(x.startswith("lg:vote:") for x in votes) and "Today's plan" in text and "💖" in text
    run(league.handle_callback(db, bot, LIVE, {"id": "1", "data": votes[0], "from": {"id": 11}, "message": {"message_id": 3, "chat": {"id": -100}}}))
    assert "TEAM GUMMY" in bot.last("answer_callback")[1][1] and bot.last("edit_message_text")
    assert league.votes(db)[str(MONDAY + 1)]["gummy"] == {"11": votes[0][len("lg:vote:"):]}
    run(league.command(db, bot, LIVE, -200, True, 1, NINE - 3 * 3600))  # 06:00: no vote buttons before the results
    assert not bot.calls[-1][1][2][0][0]["callback_data"].startswith("lg:vote:")


def test_the_results_say_todays_plan_and_credit_useful_care(db: Session) -> None:
    db.merge(ExSetting(key=league.KEY, value={"first_week": league.week_of(MONDAY)}, updated_at=utcnow()))
    day = {**rec(4, 80), "useful": {"wash": 3}, "useful_by": {"1": 2, "2": 1}, "taps": 9, "hours": {"9": [10, 800.0]}}
    put(db, gummy={str(MONDAY): day}, baked={str(MONDAY): rec(2, 50)})
    out = {}
    for who in ("gummy", "baked"):
        with characters.use(who):
            row, v, rnd = svc.load(db)
            out[who] = league.tick(db, LIVE, v, NINE + e.DAY)["big"]
            svc.save(db, row, v, rnd)
    line = out["gummy"][0]
    assert "GUMMY won the day" in line and "Useful care: 🍬 GUMMY 3 from 2 people v BAKED 💚 0 from 0 people" in line
    assert "Today's plan for GUMMY" in line and "9 taps" not in line
    d = league.rows(db, "day")[0]
    assert "wellbeing" in d.data["score"]["gummy"] and d.data["score"]["gummy"]["total"] <= 100


def test_the_rules_people_read_are_the_strategic_rules_when_live() -> None:
    t = league.rules_text(True)
    for w, icon, _ in strategy.ROUNDS.values():
        assert f"{icon} {w}" in t
    for p in strategy.PLANS.values():
        assert p["name"] in t
    assert "60%, 35%, 20%, 10%" in t and "Under 25 energy" in t and "same speed" in t
    assert league.rules_text(False) == league.rules_text()  # off: the rules as they were


def test_cuddle_costs_one_energy_in_total_only_when_strategic():
    """Owner, 2026-12-03: "Cuddles should cost one energy in total"; the live game (strategy off) keeps the League's own 3."""
    from app.gummy_game import league, strategy

    def run(strategic):
        g = {"stats": {"energy": 60.0, "affection": 50.0, "happy": 50.0}}
        before = dict(g["stats"])
        league.soften(g, before, 0, "cuddle", strategic=strategic)
        if strategic:
            strategy.charge(g, "cuddle")
        return 60.0 - g["stats"]["energy"]

    assert run(True) == 1.0
    assert run(False) == 3.0
