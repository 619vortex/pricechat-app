"""The deeper Tamagotchi (pet.py, art.py), daily goals and their reward (goals.py), GUMMY vs BAKED (versus.py) and the Telegram Ads onboarding
(ads.py). TEST FIXTURES: made-up people, fixed times, fake Telegram and Solana clients."""

from __future__ import annotations

import asyncio
import random
import re
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import ads, art, characters, goals, pet, pet_words as W, versus
from app.gummy_game import engine as e
from app.gummy_game import service as svc
from app.models.exchange import ExSetting
from app.models.gummy_life import GgPlayer, GgReward, TgAdUser
from app.models.members import LinkedIdentity, Member

NOON = 1_796_220_000.0
while e.is_night(NOON) or e.hour_of(NOON) > 9:
    NOON += 3600
S = SimpleNamespace(gummy_life_mode="live", baked_life_mode="live", gummy_goals_mode="live", baked_goals_mode="prepare", gummy_pet_mode="live", baked_pet_mode="live",
                    tg_ads_mode="live", versus_mode="live", gummy_welcome_mode="off", gummy_passport_mode="off", baked_passport_mode="off", baked_life_chat="",
                    gummy_life_chat="", comedy_mode="off")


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


def new_game(stage: int = 0, counts: dict[str, int] | None = None) -> dict[str, Any]:
    g = e.new_state(NOON, e.Rnd(3))
    g["stage"] = stage
    g["evo_xp"] = e.RULES["evolutions"][stage]["xp"]
    pet.ensure(g, True, NOON, counts)
    return g


def put(db: Session, key: str, game: dict[str, Any], **extra: Any) -> None:
    db.merge(ExSetting(key=key, value={"game": game, "msg": {"chat": -100, "id": 5, "link": "https://t.me/x/5"}, **extra}, updated_at=utcnow()))
    db.commit()


def member(db: Session, tg: int) -> Member:
    from app.members import service

    m = service.create_member(db)
    service.link_identity(db, m, "telegram", str(tg), f"u{tg}", f"U{tg}")
    db.commit()
    return m


def tap(g: dict[str, Any], ps: dict[str, Any], uid: str, action: str, now: float, seed: int = 1) -> dict[str, list[str]]:
    out = e.act(g, ps, uid, f"N{uid}", action, now, e.Rnd(5))
    assert out["ok"], out["toast"]
    return pet.after_act(g, ps[uid], uid, f"N{uid}", action, now, out["announce"], random.Random(seed), said=out["toast"])


# --- the pet -----------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["gummy", "baked"])
def test_left_alone_for_three_weeks_he_is_poorly_never_dead_and_needs_never_fall_below_their_floor(who: str) -> None:
    with characters.use(who):
        g = new_game()
        now = NOON
        for _ in range(21 * 24):
            now += 3600
            e.tick(g, now, e.Rnd(1))
            pet.tick(g, now, random.Random(1))
        assert not g["dead"] and g["stats"]["health"] >= 1 and g["deaths"] == 0
        assert all(g["stats"][k] >= pet.FLOOR[k] for k in pet.NEEDS)


def test_without_the_pet_the_engine_is_unchanged() -> None:
    g = e.new_state(NOON, e.Rnd(3))
    for i in range(1, 20 * 24):
        e.tick(g, NOON + i * 3600, e.Rnd(1))
    assert g["dead"]  # the old rules still apply when the mode is off
    pet.ensure(g, False, NOON)
    assert "pet" not in g and not pet.on(g)


@pytest.mark.parametrize("action,branch", [("feed", "foodie"), ("educate", "scholar"), ("exercise", "athlete"), ("slap", "rascal"), ("rest", "dreamer"), ("wash", "sweetheart")])
def test_what_people_do_decides_who_he_becomes(action: str, branch: str) -> None:
    g, ps = new_game(1), {}
    for i in range(9):
        tap(g, ps, "1", action, NOON + i * 901)
    g["evo_xp"] = e.RULES["evolutions"][2]["xp"]
    g["stage"] = 2
    out: list[str] = []
    pet._evolved(g, out)
    assert g["pet"]["branch"] == branch and pet.stage_name(g) == W.BRANCH_NAMES["gummy"][branch][0] and out[0].startswith("✨")


def test_gummy_keeps_who_he_already_is() -> None:
    g = new_game(3, {"feed": 4, "educate": 90})
    assert g["pet"]["branch"] == "scholar" and g["stage"] == 3


def test_foods_are_discovered_and_the_first_to_find_one_is_named() -> None:
    g, ps = new_game(), {}
    love = [k for k, x in pet.tastes(g["pet"]).items() if x == "love"][0]
    t = NOON
    while pet.snack(t) != love:
        t += pet.SNACK_SECONDS
    out = tap(g, ps, "1", "feed", t)
    assert g["pet"]["known"][love]["by"] == "N1" and g["pet"]["react"]["k"] == "yum-" + love and any("N1 found out" in x for x in g["feed"])
    assert W.SERVED[love] in out["line"] and out["line"] in g["feed"]  # G1: one food per tap, the same in the popup and the feed
    assert len(set(pet.tastes(g["pet"]))) == 4


def test_an_illness_is_cured_together_or_passes_by_itself_and_never_takes_health() -> None:
    g, ps = new_game(), {}
    pet._fall_ill(g, "sticky", NOON)
    hp = g["stats"]["health"]
    tap(g, ps, "1", "wash", NOON + 1)
    tap(g, ps, "2", "wash", NOON + 2)
    out = tap(g, ps, "3", "heal", NOON + 3)
    assert g["pet"]["ill"] is None and g["pet"]["cures"] == 1 and any("N1, N2, N3" in x for x in out["announce"]) and g["stats"]["health"] >= hp
    pet._fall_ill(g, "hiccups", NOON)
    pet.tick(g, NOON + 8 * 3600, random.Random(9))
    assert g["pet"]["ill"] is None or g["pet"]["ill"]["key"] != "hiccups"


def test_naps_dreams_and_no_needs_at_night() -> None:
    g = new_game()
    g["stats"]["energy"] = 15.5
    pet.tick(g, NOON + 900, random.Random(4))
    assert g["pet"]["nap_until"] > NOON and g["pet"]["dream"]
    night = NOON
    while not e.is_night(night):
        night += 600
    g2 = new_game()
    g2["pet"]["t"] = night
    before = dict(g2["stats"])
    pet.tick(g2, night + 3 * 3600, random.Random(4))
    assert g2["stats"]["hygiene"] == before["hygiene"] and g2["stats"]["energy"] >= before["energy"] and g2["pet"]["dream"]
    with_dream = pet.look(g2, night + 3 * 3600)
    assert with_dream.split("/")[-1][-1] in "123456"


def test_the_bond_only_grows_a_little_a_day_and_he_remembers() -> None:
    g, ps = new_game(), {}
    for i, a in enumerate(["feed", "cuddle", "wash", "rest", "heal", "educate", "slap", "exercise", "feed", "cuddle", "wash"]):
        tap(g, ps, "1", a, NOON + i * 301)
    assert ps["1"]["bond"]["n"] == pet.BOND_DAY_CAP
    out = tap(g, ps, "1", "feed", NOON + 5 * 86400)
    assert W.WELCOME_BACK["gummy"] in out["toast"] and ps["1"]["bond"]["n"] > pet.BOND_DAY_CAP
    assert len(pet.me_text(g, ps["1"], NOON)) <= 200 and "familiar face" in pet.me_text(g, ps["1"], NOON)
    assert len(pet.me_text(g, None, NOON)) <= 200


def test_birthdays_outfits_and_generations() -> None:
    g, ps = new_game(), {}
    g["pet"]["t"] = NOON + 7 * 86400 - 60
    said = pet.tick(g, NOON + 7 * 86400, random.Random(2))
    assert any("BIRTHDAY" in x for x in said) and {"party", "wizard"} <= set(g["pet"]["wardrobe"])
    assert pet.tick(g, NOON + 7 * 86400 + 60, random.Random(2)) == []  # once
    ok, _ = pet.dress(g, "Ann", NOON + 7 * 86400)
    assert ok and g["pet"]["worn"] == "party" and not pet.dress(g, "Bob", NOON + 7 * 86400 + 5)[0]
    g["stage"], g["pet"]["stage"], g["pet"]["branch"] = 4, 4, "rascal"
    t = NOON + 15 * 86400
    assert pet.egg_ready(g, t)
    for i in range(pet.GEN_VOTES):
        ok, _, big = pet.egg_vote(g, str(i), f"N{i}", t + i)
    assert ok and big and g["stage"] == 0 and g["pet"]["gen"] == 2 and g["pet"]["hall"][0]["branch"] == "rascal" and not g["dead"]


def test_the_message_stays_short_and_the_buttons_fit_the_moment() -> None:
    for who in ("gummy", "baked"):
        with characters.use(who):
            g = new_game(4, {"feed": 50})
            g["feed"] = ["x" * 400] * 3
            pet._fall_ill(g, "sugar", NOON)
            assert len(re.sub(r"<[^>]+>", "", pet.caption(g, NOON))) <= 1024
            rows = pet.buttons(g, NOON, characters.current().prefix)
            data = [b["callback_data"].split(":")[1] for r in rows for b in r]
            # G1: the sugar crash needs rest, a walk and medicine, none of which has a button any more: one 💊 Cure does them in turn
            assert data == ["feed", "slap", "wash", "cure", "help", "menu"] and len(rows) == 3 and all(len(r) <= 4 for r in rows)
            assert pet.cure_action(g) in ("rest", "exercise", "heal") and "Cure ×3" in pet.caption(g, NOON)
            g["pet"]["ill"] = None
            g["mission"] = {"day": 1, "action": "educate", "text": "x", "progress": 0, "goal": 5, "done": False}
            assert "educate" in pet.actions(g, NOON)
    for a in pet.CARE:
        for who in ("gummy", "baked"):
            with characters.use(who):
                assert e.RULES["actions"][a]["lines"] and W.THINKS[who][a] and W.CONGRATS[who][a]


def test_bakeds_new_words_mention_no_drugs_or_trading() -> None:
    import json

    blob = json.dumps({k: getattr(W, k) for k in dir(W) if k.isupper()}, ensure_ascii=False) + json.dumps([versus.LEAD, versus.TRAIL, ads.HELLO, ads.PICK])
    assert not re.search(r"\b(weed|cannabis|stoned|marijuana|joint|bong|420|buy|sell|price|pump|profit)\b", blob, re.I)


def test_every_look_draws() -> None:
    looks = [(0, "ok", "", "", "", ""), (4, "boss", "", "athlete", "", ""), (2, "sleeping", "nightcap", "dreamer", "", "2"), (1, "dead", "", "", "", ""), (1, "sick", "", "", "", "sd")]
    for who in ("gummy", "baked"):
        for stage, cond, outfit, branch, react, marks in looks:
            assert art.frame(who, stage, cond, 2, True, outfit, True, branch, react, marks).size == (art.W, art.W)
    for o in W.OUTFITS:
        art.frame("gummy", 1, "ok", 1, outfit=o)
    for r in set(pet.REACT.values()) | {"yum", "yuck", "faint"}:
        assert r in art.REACT
        art.frame("baked", 1, "ok", 5, react=r)
    gif = art.gif(1, "happy", False, "", "gummy", False, "", "", "")
    assert gif[:6] == b"GIF89a" and len(gif) < 1_500_000
    for _, idle in W.IDLE.items():
        assert all(k in art.REACT for k, _ in idle)


# --- daily goals ------------------------------------------------------------------------------------------------------------------------------------


def test_goals_are_fixed_per_player_and_day_and_every_kind_of_care_comes_round() -> None:
    seen: set[str] = set()
    for d in range(20000, 20004):
        g = goals.make("77", d, goals.AREAS)
        assert g == goals.make("77", d, goals.AREAS) and 3 <= len(g) <= 4 and all(1 <= n <= 2 for n in g.values())
        seen |= set(g)
    assert seen == set(goals.AREAS)
    three_utc = (int(NOON) // 86400) * 86400 + 3 * 3600
    assert goals.day_of(three_utc) == goals.day_of(three_utc - 1) + 1  # 07:00 Dubai


def finish(db: Session, g: dict[str, Any], p: dict[str, Any], uid: str, now: float) -> list[str]:
    out: list[str] = []
    for a, n in goals.ensure(g, p, uid, now)["need"].items():
        for _ in range(n):
            out += goals.after_act(db, g, p, uid, "Ann", a, now)
    return out


def fund(db: Session, tokens: float, now: float, sol: float = 0.2) -> None:
    db.merge(ExSetting(key="gummy_wallet", value={"state": {"address": "B5bkgcqsRFcf4w8j8R9LNMvXjnY6jDZEYc6tQgTatYeZ"}}, updated_at=utcnow()))
    st = goals.state(db)
    st["treasury"] = {"tokens": tokens, "sol": sol, "at": now, "tried": now}
    goals._save(db, st)
    db.commit()


def test_a_claim_needs_finished_goals_a_passport_and_a_funded_treasury_and_comes_once_a_day(db: Session) -> None:
    g, p = new_game(), e.new_player("Ann")
    assert goals.claim(db, S, p, "5", NOON) == (False, "Finish today's goals first.")
    assert any("All your goals" in x for x in finish(db, g, p, "5", NOON))
    assert "Passport" in goals.claim(db, S, p, "5", NOON)[1]
    m = member(db, 5)
    assert not goals.claim(db, S, p, "5", NOON)[0]  # no treasury
    fund(db, 0, NOON)
    assert "isn't funded" in goals.claim(db, S, p, "5", NOON)[1]
    fund(db, 100, NOON - 7200)
    assert "checked" in goals.claim(db, S, p, "5", NOON)[1]  # a stale reading closes claims
    fund(db, 100, NOON, sol=0.001)
    assert "SOL" in goals.claim(db, S, p, "5", NOON)[1]
    fund(db, 100, NOON)
    ok, text = goals.claim(db, S, p, "5", NOON)
    assert ok and "Ann" in text and "+1 GUMMY" in text and goals.balance(db, m.id) == 1
    assert goals.claim(db, S, p, "5", NOON)[0] is False and goals.balance(db, m.id) == 1
    p2 = {**p}
    db.delete(db.query(LinkedIdentity).one())  # the same Telegram account on a second Passport: still once
    db.commit()
    member(db, 50)
    db.query(LinkedIdentity).one().platform_user_id = "5"
    db.commit()
    assert goals.claim(db, S, p2, "5", NOON)[0] is False and goals.liability(db) == 1


def test_claims_stop_at_the_daily_limit_and_at_what_the_treasury_holds(db: Session) -> None:
    g = new_game()
    for i in range(1, 4):
        member(db, i)
    fund(db, 2, NOON)
    got = []
    for i in range(1, 4):
        p = e.new_player(f"N{i}")
        finish(db, g, p, str(i), NOON)
        got.append(goals.claim(db, S, p, str(i), NOON)[0])
    assert got == [True, True, False]


def test_baked_is_prepared_but_never_claimable_until_live(db: Session) -> None:
    with characters.use("baked"):
        g, p = new_game(), e.new_player("Ann")
        member(db, 5)
        finish(db, g, p, "5", NOON)
        assert goals.claim(db, S, p, "5", NOON) == (False, "Claims aren't open yet.")
        a = goals.ensure_treasury(db)
        assert a and a == goals.ensure_treasury(db) and "wallet_enc" not in str(goals.view(db, S, NOON))


class Chain:
    def __init__(self) -> None:
        self.sent: list[bytes] = []
        self.result: dict[str, Any] | None = {"err": None, "confirmationStatus": "finalized"}
        self.accounts = True

    def mint_info(self, mint: str) -> tuple[str, int]:
        return "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", 6

    def token_balance(self, a: str, m: str) -> float:
        return 1000.0

    def sol_balance(self, a: str) -> int:
        return 200_000_000

    def blockhash(self) -> tuple[str, int]:
        return "11111111111111111111111111111111", 100

    def block_height(self) -> int:
        return 500

    def call(self, method: str, params: Any) -> Any:
        return {"value": {"x": 1} if self.accounts else None}

    def send(self, wire: bytes) -> str:
        assert len(wire) <= 1232  # a legal Solana transaction
        self.sent.append(wire)
        return "sig"

    def status(self, sig: str) -> Any:
        return self.result


def owed(db: Session, tg: int, n: int) -> Member:
    from app.members.solana_tx import address_of, new_seed
    from app.models.gummy_welcome import SolWallet

    m = member(db, tg)
    db.add(SolWallet(member_id=m.id, address=address_of(new_seed()), verified_at=utcnow()))
    db.add(GgPlayer(tg_user_id=tg, name=f"N{tg}", points=5, data={"days": [1, 2, 3]}))
    for i in range(n):
        db.add(GgReward(character="gummy", kind="claim", member_id=m.id, tg_user_id=tg, ref=str(i), amount=1, status="credited", details={}))
    db.commit()
    return m


def test_withdrawals_are_batched_paid_once_and_retried_safely(db: Session) -> None:
    import base64

    from app.members.solana_tx import address_of, new_seed
    from app.security.secrets import protect

    seed = new_seed()
    db.merge(ExSetting(key="gummy_wallet", value={"state": {"address": address_of(seed), "wallet_enc": base64.b64encode(protect(seed)).decode()}}, updated_at=utcnow()))
    ms = [owed(db, 100 + i, 12) for i in range(6)]
    few = owed(db, 200, 3)
    assert "start at 10" in goals.request_withdraw(db, S, few)[1]
    for m in ms:
        assert goals.request_withdraw(db, S, m)[0]
        assert not goals.request_withdraw(db, S, m)[0] and goals.balance(db, m.id) == 0
    assert goals.liability(db) == 75  # still promised until it is confirmed on chain
    chain = Chain()
    pay_at = (int(NOON) // 86400) * 86400 + goals.PAY_HOUR_UTC * 3600 + 60
    out = goals.pay(db, S, chain, pay_at)
    assert out["sent"] == 6 and len(chain.sent) == 2  # five people in one transaction, one in the next
    assert goals.pay(db, S, chain, pay_at + 60)["paid"] == 6 and len(chain.sent) == 2 and goals.liability(db) == 3
    assert "paid" in {r.status for r in db.query(GgReward).filter_by(kind="withdraw")}
    # a later one that fails on chain is sent again, alone, the next day
    m = ms[0]
    for i in range(50, 62):
        db.add(GgReward(character="gummy", kind="claim", member_id=m.id, tg_user_id=100, ref=str(i), amount=1, status="credited", details={}))
    db.commit()
    assert goals.request_withdraw(db, S, m)[0]
    goals.pay(db, S, chain, pay_at + 86400)
    chain.result = {"err": {"x": 1}}
    assert goals.pay(db, S, chain, pay_at + 86460)["retry"] == 1
    r = db.query(GgReward).filter_by(kind="withdraw", status="requested").one()
    assert r.details["alone"] and goals.balance(db, m.id) == 0 and goals.liability(db) == 15
    chain.result = None  # unknown to the network and expired: again, never twice at once
    goals.pay(db, S, chain, pay_at + 2 * 86400)
    assert goals.pay(db, S, chain, pay_at + 2 * 86400 + 60)["retry"] == 1
    # an account we already paid rent for and that was closed isn't paid for again
    chain.accounts = False
    n = len(chain.sent)
    goals.pay(db, S, chain, pay_at + 3 * 86400)
    assert len(chain.sent) == n and "Open a GUMMY token account" in db.query(GgReward).filter_by(kind="withdraw", status="requested").one().details["waiting"]


def test_nothing_is_sent_unless_the_mode_is_live(db: Session) -> None:
    owed(db, 1, 20)
    off = SimpleNamespace(**{**S.__dict__, "gummy_goals_mode": "prepare"})
    assert goals.pay(db, off, None, NOON) == {"paid": 0, "sent": 0, "retry": 0}
    assert not goals.request_withdraw(db, off, db.query(Member).one())[0]


def test_what_was_promised_cannot_be_tipped(db: Session) -> None:
    src = open("app/gummy_game/tips.py", encoding="utf-8").read()
    assert "gummy - goals.liability(db)" in src


def test_the_panel_and_the_numbers(db: Session) -> None:
    g, p = new_game(), e.new_player("Ann")
    text, kb = goals.panel(db, S, g, p, "5", NOON)
    assert "0/" in text and "07:00 Dubai" in text and any("url" in b for r in kb for b in r)
    finish(db, g, p, "5", NOON)
    fund(db, 100, NOON)
    assert "CLAIM" not in str(goals.panel(db, S, g, p, "5", NOON)[1])
    member(db, 5)
    assert "CLAIM 1 GUMMY" in str(goals.panel(db, S, g, p, "5", NOON)[1])
    goals.claim(db, S, p, "5", NOON)
    assert "Claimed today" in goals.panel(db, S, g, p, "5", NOON)[0]
    v = goals.view(db, S, NOON)
    assert (v["completions"], v["claims"], v["claimers"], v["conversions"], v["without_passport"]) == (1, 1, 1, 1, 1)


def test_goals_tapped_in_the_group_open_a_private_panel(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    put(db, "gummy_life", new_game())
    bot = Bot()
    run(svc.handle_callback(db, bot, S, {"id": "1", "data": "gg:goals", "from": {"id": 5, "first_name": "Ann"}, "message": {"message_id": 5, "chat": {"id": -100, "type": "supergroup"}}}))
    assert bot.last("answer_callback")[2]["url"].endswith("?start=gggoals")


# --- GUMMY vs BAKED ------------------------------------------------------------------------------------------------------------------------------------


def test_scoring_is_fair_to_the_smaller_group_and_rewards_balanced_care() -> None:
    day = e.day_key(NOON)
    mk = lambda people, acts: {"derby": {str(day): [10, 900.0, 800.0]}, "daily": {str(day): {"players": list(range(people)), "actions": acts}}}  # noqa: E731
    even, lop = dict.fromkeys(versus.CARE, 4), {"feed": 32}
    f = {"gummy": versus.day_facts(mk(60, even), 6000, day), "baked": versus.day_facts(mk(30, even), 3000, day)}
    s = versus.score(f)
    assert s["gummy"] == s["baked"] and s["gummy"]["people"] == 25
    assert versus.balance(even) == 100 and versus.balance(lop) == 0 and versus.balance({"feed": 1, "wash": 1}) < 10
    f["gummy"] = versus.day_facts(mk(60, lop), 6000, day)
    assert versus.score(f)["baked"]["total"] > versus.score(f)["gummy"]["total"]


def test_the_winner_is_announced_once_in_each_group_with_real_numbers(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.gummy_game.duo.active", lambda db, s: True)
    day = e.day_key(NOON)
    for k, h in (("gummy_life", 900.0), ("baked_life", 500.0)):
        put(db, k, e.new_state(NOON, e.Rnd(1)), derby={str(day): [10, h, 500.0]}, daily={str(day): {"players": ["1"], "actions": {"feed": 3}}})
    db.merge(ExSetting(key="gg_duo", value={"members": {"gummy": 6000, "baked": 3000}}, updated_at=utcnow()))
    db.commit()
    nine = NOON + 86400
    while e.hour_of(nine) < 9:
        nine += 600
    lines = {}
    for who in ("gummy", "baked"):
        with characters.use(who):
            _, v, _ = svc.load(db)
            lines[who] = versus.tick(db, S, v, nine)["big"]
            assert versus.tick(db, S, v, nine + 60)["big"] == []
    db.commit()
    assert len(lines["gummy"]) == len(lines["baked"]) == 1 and "BAKED 💚" in lines["gummy"][0]
    r = versus.view(db)["last"]
    assert r["score"]["gummy"]["people"] == 12.5 and r["score"]["baked"]["people"] == 25 and r["winner"] in ("gummy", "baked")
    off = SimpleNamespace(**{**S.__dict__, "versus_mode": "off"})
    assert versus.tick(db, off, {"game": {}}, nine) == {"feed": [], "big": []}


def test_trolling_uses_the_real_gap() -> None:
    x = {"facts": {"gummy": dict(health=90, happy=50, balance=10, people=1), "baked": dict(health=90, happy=50, balance=70, people=1)}}
    x["score"] = versus.score(x["facts"])
    assert "70" in versus.troll("gummy", x) and "70" in versus.troll("baked", x)
    same = {"facts": {w: dict(health=90, happy=50, balance=10, people=1) for w in ("gummy", "baked")}}
    same["score"] = versus.score(same["facts"])
    assert versus.troll("gummy", same) is None


# --- the ads onboarding --------------------------------------------------------------------------------------------------------------------------------


def cb(data: str, uid: int = 9) -> dict[str, Any]:
    return {"id": "1", "data": data, "from": {"id": uid, "first_name": "Ann"}, "message": {"message_id": 33, "chat": {"id": uid, "type": "private"}}}


def both(db: Session) -> None:
    for who, k in (("gummy", "gummy_life"), ("baked", "baked_life")):
        with characters.use(who):
            put(db, k, new_game())


def test_the_whole_funnel(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    both(db)
    ads.save_campaign(db, "tg1", "baked", "First", 50.0)
    bot = Bot()
    monkeypatch.setattr(ads, "_is_in", lambda m: False)  # in neither group yet
    run(ads.start(db, bot, S, 9, 9, "ad_b_tg1"))
    anim = bot.last("send_animation")
    assert anim[1][1][:6] == b"GIF89a" and "choose your bear" in anim[1][2] and "BAKED: " in anim[1][3][0][0]["text"]
    assert not re.search(r"token|GUMMY token|price|buy", anim[1][2], re.I)
    run(ads.handle_callback(db, bot, S, cb("tgad:pick:gummy")))
    run(ads.handle_callback(db, bot, S, cb("tgad:pick:baked")))
    screen = bot.last("edit_animation")[1]
    act = screen[4][0][0]["callback_data"]
    assert act.startswith("tgad:act:baked:")
    run(ads.handle_callback(db, bot, S, cb(act)))
    done = bot.last("edit_animation")[1]
    assert "TEAM BAKED" in done[3] and len(done[3]) <= 300 and not re.search(r"token|reward|claim|goal", done[3], re.I)
    assert done[4][0][0]["url"] == "https://t.me/x/5" and "TEAM BAKED" in done[4][0][0]["text"]
    u = db.query(TgAdUser).one()
    assert (u.campaign, u.who, u.existing) == ("tg1", "baked", False) and u.acted_at and not u.group_acted_at
    with characters.use("baked"):
        ps, _ = svc.players(db)
        assert ps["9"]["goals"] and sum(ps["9"]["counts"].values()) == 1  # the same player record the group uses
        # in the group: the same progress, and the join is seen
        before = dict(ps["9"]["counts"])
        ps["9"]["last"] = {}
        run(svc.handle_callback(db, bot, S, {"id": "2", "data": "bk:heal", "from": {"id": 9, "first_name": "Ann"}, "message": {"message_id": 5, "chat": {"id": -100, "type": "supergroup"}}}))
        assert sum(svc.players(db)[0]["9"]["counts"].values()) >= sum(before.values())
    db.refresh(u)
    if u.group_acted_at is None:  # (a cooldown answered the second tap)
        with characters.use("baked"):
            ads.on_action(db, S, 9, False)
    run(ads.start(db, bot, S, 9, 9, "ad_g_other"))  # a second ad changes nothing
    assert db.query(TgAdUser).count() == 1
    rep = ads.report(db, S)
    c = rep["campaigns"][0]
    assert (c["starts"], c["first_action"], c["joined"], c["group_action"], c["cost_per_player"]) == (1, 1, 1, 1, 50.0)
    assert rep["teams"]["baked"]["first_action"] == 1 and rep["teams"]["gummy"]["first_action"] == 0 and c["d1"]["pct"] is None


def test_people_who_already_play_are_not_counted_as_won_by_an_ad(db: Session) -> None:
    both(db)
    db.add(GgPlayer(tg_user_id=9, name="Ann", points=3, data={}))
    db.commit()
    run(ads.start(db, Bot(), S, 9, 9, "ad_c_unknown"))
    u = db.query(TgAdUser).one()
    assert u.existing and u.campaign == "other"
    assert ads.report(db, S)["total"]["first_action"] == 0


def test_preview_is_for_the_owner_only_and_off_is_off(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    both(db)
    monkeypatch.setattr("app.alerts.owner_chat", lambda db: "9")
    prev = SimpleNamespace(**{**S.__dict__, "tg_ads_mode": "preview"})
    bot = Bot()
    run(ads.start(db, bot, prev, 8, 8, "ad_c_x"))
    assert not bot.calls and db.query(TgAdUser).count() == 0
    run(ads.start(db, bot, prev, 9, 9, "ad_c_x"))
    assert bot.calls
    off = SimpleNamespace(**{**S.__dict__, "tg_ads_mode": "off"})
    b2 = Bot()
    run(ads.start(db, b2, off, 9, 9, "ad_c_x"))
    assert not b2.calls


def test_retention_counts_whole_days_only(db: Session) -> None:
    t0 = utcnow() - timedelta(days=8)
    d0 = e.day_key(t0.timestamp())
    db.add(TgAdUser(tg_user_id=1, campaign="x", link_who="both", who="gummy", started_at=t0, acted_at=t0, data={}))
    db.add(TgAdUser(tg_user_id=2, campaign="x", link_who="both", who="gummy", started_at=t0, acted_at=t0, data={}))
    db.add(GgPlayer(tg_user_id=1, name="a", points=1, data={"days": [d0, d0 + 1, d0 + 7]}))
    db.add(GgPlayer(tg_user_id=2, name="b", points=1, data={"days": [d0]}))
    db.commit()
    n = ads.report(db, S)["total"]
    assert n["d1"] == {"of": 2, "back": 1, "pct": 50.0} and n["d7"]["back"] == 1 and n["d30"]["pct"] is None


def test_the_dashboard_is_behind_the_owner_login(client: TestClient) -> None:
    from app.security.admin_auth import is_public

    assert not is_public("GET", "/api/tg-ads") and not is_public("POST", "/api/tg-ads/campaign")
    r = client.post("/api/tg-ads/campaign", json={"code": "tg1", "who": "both", "name": "One", "spend_usd": 10})
    assert r.status_code == 200 and r.json()["campaigns"][0]["link"].endswith("?start=ad_c_tg1")
    assert client.post("/api/tg-ads/campaign", json={"code": "tg1", "who": "gummy", "name": "", "spend_usd": 1}).status_code == 422
