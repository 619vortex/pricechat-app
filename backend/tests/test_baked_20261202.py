"""BAKED (the same game engine, his own state), the two bears together, and the comedy desk (owner, 2026-12-02). TEST FIXTURES: made-up
people, fixed times, fake Telegram and chain clients. The comedy lines below are invented test data."""

from __future__ import annotations

import asyncio
import random
import time
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import baked_story, characters, comedy, duo, fun, preflight
from app.gummy_game import engine as e
from app.gummy_game import service as svc
from app.models.exchange import ExSetting
from app.models.gummy_life import BkPlayer, GgPlayer

NOON = 1_796_220_000.0
while e.is_night(NOON) or e.hour_of(NOON) > 9:
    NOON += 3600
GROUP = -100777
S = SimpleNamespace(gummy_life_mode="live", baked_life_mode="live", baked_life_chat="@bakedonsol", gummy_life_chat="@thegummyonsolana", gummy_welcome_mode="off",
                    baked_story_mode="off", gummy_story_mode="off", gummy_wallet_mode="off", baked_passport_mode="off", gummy_passport_mode="off",
                    gummy_tips_mode="live", baked_tips_mode="shadow", baked_trades_chat="@bakedonsol", baked_trades_min_usd=0.0, comedy_mode="live")


class Bot:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.mid = 500

    def _sent(self, chat: Any) -> dict[str, Any]:
        self.mid += 1
        return {"message_id": self.mid, "chat": {"id": GROUP, "username": "bakedonsol"}}

    async def send_animation(self, chat: Any, gif: bytes, caption: str, buttons: Any, html: bool = False, silent: bool = False) -> dict[str, Any]:
        self.calls.append(("animation", chat, caption, buttons))
        return self._sent(chat)

    async def send_message(self, chat: Any, text: str, buttons: Any = None, **kw: Any) -> dict[str, Any]:
        self.calls.append(("message", chat, text, buttons))
        return self._sent(chat)

    async def send_poll(self, chat: Any, question: str, options: list[str], **kw: Any) -> dict[str, Any]:
        self.calls.append(("poll", chat, question, options, kw.get("description")))
        return {**self._sent(chat), "poll": {"id": f"poll{self.mid}"}}

    async def stop_poll(self, chat: Any, mid: int) -> dict[str, Any]:
        self.calls.append(("stop", mid))
        return {"options": [{"text": "a", "voter_count": 1}, {"text": "b", "voter_count": 4}, {"text": "c", "voter_count": 0}]}

    async def get_chat(self, chat: Any) -> dict[str, Any]:
        return {"id": GROUP, "type": "supergroup", "title": "BAKED", "permissions": {"can_send_messages": True}}

    async def get_me(self) -> dict[str, Any]:
        return {"id": 1}

    async def get_chat_member(self, chat: Any, uid: int) -> dict[str, Any]:
        return {"status": "administrator", "can_pin_messages": True}

    async def get_chat_member_count(self, chat: Any) -> int:
        return 1000

    def __getattr__(self, name: str) -> Any:
        async def anything(*a: Any, **kw: Any) -> dict[str, Any]:
            self.calls.append((name, *a))
            return {}

        return anything


def run(x: Any) -> Any:
    return asyncio.run(x)


def rules_of(who: str) -> dict[str, Any]:
    with characters.use(who):
        return characters.rules()


def put(db: Session, key: str, value: dict[str, Any]) -> None:
    db.merge(ExSetting(key=key, value=value, updated_at=utcnow()))
    db.commit()


# --- one engine, two characters ---------------------------------------------------------------------------------------------------------


def test_the_default_is_gummy_and_the_two_never_share_rules_words_or_players() -> None:
    assert characters.current().key == "gummy" and characters.player_model() is GgPlayer
    with characters.use("baked"):
        assert characters.player_model() is BkPlayer and characters.words() is baked_story and svc.characters.current().prefix == "bk:"
        baked_lines = e.RULES["actions"]["feed"]["lines"]
    assert baked_lines != e.RULES["actions"]["feed"]["lines"] and characters.current().key == "gummy"


def test_every_rule_gummy_has_baked_has_too() -> None:
    g, b = rules_of("gummy"), rules_of("baked")
    assert set(g) <= set(b) and set(g["actions"]) == set(b["actions"]) and set(g["achievements"]) == set(b["achievements"])
    for name in ("feed", "slap", "heal", "educate", "exercise"):
        assert g["actions"][name].get("effects") == b["actions"][name].get("effects")
    text = str(b)
    assert "GUMMY Life" not in text


def test_bakeds_lines_mention_no_drugs_prices_or_trading() -> None:
    import json
    import re

    blob = json.dumps(rules_of("baked"), ensure_ascii=False) + " ".join(str(getattr(baked_story, n)) for n in dir(baked_story) if n.isupper())
    assert not re.search(r"\b(weed|cannabis|stoned|marijuana|joint|bong|420|buy now|to the moon|pump)\b", blob, re.I)


def test_baked_plays_in_his_own_table_and_state(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.community.reconnect.community_ids", lambda db: (GROUP, {GROUP}))
    bot = Bot()
    with characters.use("baked"):
        run(svc.post(db, bot, "@bakedonsol"))
        assert all(b["callback_data"].startswith("bk:") for row in bot.calls[0][3] for b in row if "callback_data" in b)
        assert "BAKED" in bot.calls[0][2] and "GUMMY" not in bot.calls[0][2]
        _, v, _ = svc.load(db)
        run(svc.handle_callback(db, bot, S, {"id": "1", "data": "bk:feed", "from": {"id": 9, "first_name": "Ann"},
                                             "message": {"message_id": v["msg"]["id"], "chat": {"id": GROUP, "type": "supergroup"}}}))
    db.commit()
    assert db.query(BkPlayer).count() == 1 and db.query(GgPlayer).count() == 0
    assert db.get(ExSetting, "gummy_life") is None and db.get(ExSetting, "baked_life") is not None


def test_bakeds_rewards_can_never_be_sent() -> None:
    from app.gummy_game import tips, wallet

    with characters.use("baked"):
        assert tips.mode(SimpleNamespace(baked_tips_mode="live", gummy_tips_mode="live")) == "off"
        assert tips.mode(S) == "shadow" and wallet.mode(SimpleNamespace(gummy_wallet_mode="live", baked_wallet_mode="live")) == "off"
    assert tips.mode(S) == "live"


def test_the_green_sprite_the_visitor_and_the_costumes_render() -> None:
    with characters.use("baked"):
        st = e.new_state(NOON, e.Rnd(3))
        a = svc._gif(svc.look(st, NOON))
        st["visitor_until"] = NOON + 100
        b = svc._gif(svc.look(st, NOON))
        st["costume"], st["costume_until"] = "shades", NOON + 100
        c = svc._gif(svc.look(st, NOON))
    d = svc._gif(svc.look(st, NOON))
    assert len({a, b, c, d}) == 4 and all(x.startswith(b"GIF8") for x in (a, b, c, d))


# --- the launch check ---------------------------------------------------------------------------------------------------------------------


class Rpc:
    def __init__(self, freeze: str | None = None) -> None:
        self.freeze = freeze

    def call(self, method: str, params: Any) -> Any:
        return {"value": {"data": {"program": "spl-token", "parsed": {"type": "mint", "info": {
            "mintAuthority": None, "freezeAuthority": self.freeze, "decimals": 6, "supply": "1000000", "isInitialized": True}}}}}


async def _market_ok(transport: Any = None) -> dict[str, Any]:
    return {"ok": True}


def test_live_posts_nothing_until_the_launch_check_passes(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(preflight, "_market", _market_ok)
    bot = Bot()

    async def none() -> None:
        return None

    monkeypatch.setattr(svc, "_market_mood", none)
    with characters.use("baked"):
        bad = run(preflight.check(db, bot, S, rpc=Rpc(freeze="someone")))
        assert not bad["ok"] and not bad["contract"]["ok"]
        assert run(svc.tick_job(db, bot, S)) == {"waiting": "launch check"} and not bot.calls
        assert run(preflight.check(db, bot, S, rpc=Rpc()))["ok"]
        assert "posted" in run(svc.tick_job(db, bot, S))
    assert preflight.last(db) == {}  # GUMMY's is his own


def test_a_group_the_bot_is_not_in_fails_the_check(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(preflight, "_market", _market_ok)

    class Out(Bot):
        async def get_chat_member(self, chat: Any, uid: int) -> dict[str, Any]:
            return {"status": "left"}

    with characters.use("baked"):
        assert not run(preflight.check(db, Out(), S, rpc=Rpc()))["telegram"]["ok"]


# --- buys and sells -------------------------------------------------------------------------------------------------------------------------


def test_round_trips_are_dropped_and_a_busy_minute_is_one_message() -> None:
    from app.earn import gummy_trades as gt

    def t(w: str, side: str, n: float = 10.0) -> dict[str, Any]:
        return {"wallet": w, "side": side, "gummy": n, "sig": w + side, "quote": None}

    assert [x["wallet"] for x in gt.genuine([t("A", "buy"), t("A", "sell"), t("B", "buy")])] == ["B"]
    with characters.use("baked"):
        text = gt.aggregate([t("A", "buy"), t("B", "buy"), t("C", "sell"), t("D", "buy")], 0.01)
        assert "3 buys" in text and "1 sell" in text and "BAKED" in text and "GUMMY" not in text
        assert gt.reaction(t("A", "buy")) in gt.BAKED_BUY and gt.reaction(t("A", "sell")) in gt.BAKED_SELL


def test_baked_trades_wait_for_the_launch_check(db: Session) -> None:
    from app.earn import gummy_trades as gt

    with characters.use("baked"):
        assert run(gt.run(db, Bot(), S, rpc=Rpc())) == {"skipped": "launch check not passed"}


# --- fun --------------------------------------------------------------------------------------------------------------------------------------


def test_three_people_together_start_a_scene_once(db: Session) -> None:
    v = {"game": e.new_state(NOON, e.Rnd(3))}
    out = [fun.after_tap(v, str(i), f"P{i}", "feed", {"days": []}, NOON + i) for i in range(3)]
    assert out[0]["announce"] == [] and "FOOD FIGHT" in out[2]["announce"][0]
    again = [fun.after_tap(v, str(i), f"P{i}", "feed", {"days": []}, NOON + 60 + i) for i in range(3)]
    assert not again[2]["announce"]


def test_costumes_and_streaks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fun, "COSTUME_ODDS", 1)
    v = {"game": e.new_state(NOON, e.Rnd(3))}
    day = e.day_key(NOON)
    out = fun.after_tap(v, "1", "Ann", "slap", {"days": [day, day - 1, day - 2]}, NOON, random.Random(1))
    assert "3 days in a row" in out["toast"][0] and v["game"]["costume"] in fun.COSTUMES


# --- the two of them --------------------------------------------------------------------------------------------------------------------------


def both_live(db: Session) -> None:
    for k in ("gummy_life", "baked_life"):
        put(db, k, {"game": e.new_state(NOON, e.Rnd(2)), "msg": {"chat": GROUP - (k == "gummy_life"), "id": 5}})


def at_hour(h: float, base: float = NOON) -> float:
    d = e.day_key(base) + 1
    t = base
    while e.day_key(t) < d:
        t += 600
    return t + (h - e.hour_of(t)) * 3600


def test_one_event_a_day_told_once_in_each_group_and_only_when_both_are_live(db: Session) -> None:
    v: dict[str, Any] = {"game": {}}
    assert duo.tick(db, S, v, at_hour(16)) == {"feed": [], "big": []}
    both_live(db)
    now = at_hour(16)
    a = duo.tick(db, S, v, now)["feed"]
    assert len(a) == 1 and duo.tick(db, S, v, now + 60)["feed"] == []
    with characters.use("baked"):
        b = duo.tick(db, S, v, now + 120)["feed"]
    assert len(b) == 1
    put(db, "baked_life", {"game": e.new_state(NOON, e.Rnd(2)), "msg": {"chat": GROUP, "id": 5}, "controls": {"duo": False}})
    assert duo.tick(db, S, v, now + 86400)["feed"] == []


def test_the_weekly_match_is_per_thousand_members() -> None:
    s = {"gummy": {"care": 10.0, "bosses": 1, "missions": 0}, "baked": {"care": 12.0, "bosses": 2, "missions": 0}}
    assert duo.decide(s) == ("baked", {"gummy": 0, "baked": 2})
    assert duo.decide({"gummy": s["gummy"], "baked": s["gummy"]})[0] is None


# --- the comedy desk: what may be said ---------------------------------------------------------------------------------------------------------

POLL = "Which spoon is the most judgemental?\n- The one at the back\n- The slightly bent one\n- All spoons, quietly"
ARG = "GUMMY: You breathed near my blanket.\nBAKED: It was my blanket until you cried on it.\nGUMMY: Those were medical tears.\nBAKED: The blanket is asking for a lawyer."


@pytest.mark.parametrize("fmt,text", [
    ("poll", POLL), ("argument", ARG), ("question", "What household object would you trust to raise your children, and why is it the kettle?"),
    ("trial", "BAKED is accused of stealing a nap from GUMMY.\nProsecution: the pillow was still warm.\nDefence: so was my client."),
    ("scandal", "GUMMY has been writing fan mail to a toaster. The toaster has not replied.\n- It is love\n- It is crumbs\n- The toaster is playing hard to get"),
    ("election", "Someone must guard the last biscuit\n- GUMMY: a plan drawn in crayon\n- BAKED: i will guard it with my mouth\n- a lamp: at least it's bright"),
    ("confession", "I told GUMMY the beeping was a song about him. He has requested it at parties.\nReply with the lie you're too deep into.")])
def test_good_pieces_pass(fmt: str, text: str) -> None:
    piece, why = comedy.check(fmt, {"text": text}, {}, [])
    assert piece is not None, why
    if piece["options"]:
        q, opts, desc = comedy.poll_parts(piece, fmt)
        assert "FICTION" in q and len(q) <= 300 and 2 <= len(opts) <= 10
    else:
        assert "fiction" in comedy.body(piece, fmt)


@pytest.mark.parametrize("text", [
    "Would you buy a kettle that judges you?", "Is BAKED listed on an exchange of glances?", "Does Vitalik own a kettle?", "Why do 3 kettles whisper?",
    "Have you seen @ann's kettle?", "Is the token kettle real?", "Why did {n9} hide the kettle?", "Does my neighbour Derek smell of soup?",
    "Who is stoned enough to hug a lamp?", "BREAKING: is the kettle awake?", "Not a question at all.", "Welche Gabel entscheidet heute wieder alles allein?", "Is the kettle fine :)?"])
def test_refused_pieces(text: str) -> None:
    assert comedy.check("question", {"text": text}, {"n1": "Ann"}, [])[0] is None


def test_a_repeat_is_refused_and_memory_names_nobody() -> None:
    q = "Which of your chairs secretly resents the sofa most of all?"
    assert comedy.check("question", {"text": q}, {}, [q])[1] == "too like something already used"
    piece, _ = comedy.check("question", {"text": "Who taught {n1} to fear the toaster so politely?"}, {"n1": "Ann"}, [])
    assert "Ann" in piece["lines"][0] and "Ann" not in piece["memo"]


def test_the_best_format_is_chosen_most_of_the_time_and_never_twice_running() -> None:
    posts = []
    for f, n in (("question", 1), ("poll", 9), ("scandal", 2), ("confession", 3), ("question", 1)):
        posts.append({"who": "gummy", "fmt": f, "status": "posted", "result": {"repliers": n, "voters": 0, "players": 0, "returning": 0, "passports": 0}})
    picks = [comedy.choose(posts, "gummy", random.Random(i)) for i in range(60)]
    assert "question" not in picks and picks.count("poll") > 30 and len(set(picks)) > 1
    assert comedy.choose([], "baked", random.Random(1)) in comedy.SOLO


# --- the comedy desk: a day --------------------------------------------------------------------------------------------------------------------


@pytest.fixture()
def pc(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The owner's PC: what it will answer. {"text": None} = it never answers."""
    box: dict[str, Any] = {"text": POLL, "asked": []}
    from app.intel import router
    from app.models.intel import IntelJob

    def enqueue(db: Session, kind: str, payload: dict[str, Any], **kw: Any) -> Any:
        assert payload["pc_only"] is True and kw["key"].startswith("cd:")
        box["asked"].append(payload)
        j = IntelJob(kind=kind, payload=payload, status="done" if box["text"] else "queued", priority="bulk", route="pc", key=kw["key"],
                     result={"output": {"text": box["text"]}} if box["text"] else None, result_by="pc" if box["text"] else None)
        db.add(j)
        db.flush()
        return j

    monkeypatch.setattr(router, "enqueue", enqueue)
    return box


def comedy_at(db: Session, bot: Bot, now: float, settings: Any = S) -> list[str]:
    _, v, _ = svc.load(db)
    return run(comedy.tick(db, bot, settings, v, now, random.Random(1)))


def slot(day_shift: int = 0) -> float:
    return at_hour(13.5) + day_shift * 86400


def test_a_piece_is_written_before_its_slot_and_posted_once(db: Session, pc: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    both_live(db)
    monkeypatch.setattr(comedy, "choose", lambda *a: "poll")
    bot, t = Bot(), slot()
    comedy_at(db, bot, t - 3600)
    comedy_at(db, bot, t - 1800)
    assert len(pc["asked"]) == comedy.CANDIDATES and not bot.calls
    for _ in range(3):
        comedy_at(db, bot, t + 60)
    polls = [c for c in bot.calls if c[0] == "poll"]
    assert len(polls) == 1 and "FICTION" in polls[0][2]
    p = comedy.state(db)["posts"][0]
    assert p["status"] == "posted" and p["poll"]


def test_no_answer_from_the_pc_means_no_post(db: Session, pc: dict[str, Any]) -> None:
    both_live(db)
    pc["text"] = None
    bot, t = Bot(), slot()
    for m in (-60, 0, 60, 130):
        comedy_at(db, bot, t + m * 60)
    assert not bot.calls and comedy.state(db)["posts"] == []


def test_shadow_posts_nothing_and_keeps_the_piece(db: Session, pc: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    both_live(db)
    monkeypatch.setattr(comedy, "choose", lambda *a: "poll")
    bot, t, shadow = Bot(), slot(), SimpleNamespace(**{**S.__dict__, "comedy_mode": "shadow"})
    comedy_at(db, bot, t - 3600, shadow)
    comedy_at(db, bot, t + 60, shadow)
    assert not bot.calls and comedy.state(db)["posts"][0]["status"] == "shadow"


def test_each_character_can_be_switched_off_by_itself(db: Session, pc: dict[str, Any]) -> None:
    both_live(db)
    put(db, "gummy_life", {"game": e.new_state(NOON, e.Rnd(2)), "msg": {"chat": GROUP, "id": 5}, "controls": {"comedy": False}})
    comedy_at(db, Bot(), slot() - 3600)
    assert pc["asked"] == []
    with characters.use("baked"):
        comedy_at(db, Bot(), slot() - 3600)
    assert pc["asked"]


def test_votes_replies_and_players_are_counted_and_the_winner_is_told(db: Session, pc: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    both_live(db)
    monkeypatch.setattr(comedy, "choose", lambda *a: "poll")
    bot, t = Bot(), slot()
    comedy_at(db, bot, t - 3600)
    comedy_at(db, bot, t + 60)
    p = comedy.state(db)["posts"][0]
    assert comedy.on_vote(db, {"poll_id": p["poll"], "user": {"id": 7}, "option_ids": [1]})
    assert comedy.on_vote(db, {"poll_id": p["poll"], "user": {"id": 7}, "option_ids": [0]})
    assert comedy.on_reply(db, p["chat"], 8, p["mid"]) and comedy.on_reply(db, p["chat"], 8, p["mid"])
    assert not comedy.on_vote(db, {"poll_id": "somebody else's", "user": {"id": 7}, "option_ids": [1]})
    day = e.day_key(t)
    db.add(GgPlayer(tg_user_id=9, name="Old", points=3, data={"days": [day - 9, day], "last": {"feed": t + 600}}))
    db.commit()
    lines = comedy_at(db, bot, t + 7 * 3600)
    r = comedy.state(db)["posts"][0]["result"]
    assert (r["voters"], r["repliers"], r["players"], r["returning"], r["passports"]) == (1, 1, 1, 1, 0)
    assert len(lines) == 1 and "The slightly bent one" in lines[0] and any("bent one" in m for m in comedy.state(db)["memory"])
    assert comedy.view(db, S)["formats"][1]["n"] == 1


def test_a_trial_is_the_same_in_both_groups_and_the_votes_are_added(db: Session, pc: dict[str, Any]) -> None:
    both_live(db)
    pc["text"] = "BAKED is accused of stealing a nap from GUMMY.\nProsecution: the pillow was still warm.\nDefence: so was my client."
    t = at_hour(19.5)
    while (e.day_key(t) + 3) % 7 != 1:
        t += 86400
    bot = Bot()
    put(db, comedy.KEY, {"posts": [], "memory": [], "shared": None, "chars": {k: {"day": e.day_key(t), "done": ["s0"], "job": None} for k in ("gummy", "baked")}})
    comedy_at(db, bot, t - 3600)
    with characters.use("baked"):
        comedy_at(db, bot, t - 3500)
    assert len(pc["asked"]) == comedy.CANDIDATES  # asked for once
    comedy_at(db, bot, t + 60)
    with characters.use("baked"):
        comedy_at(db, bot, t + 1900)
    polls = [c for c in bot.calls if c[0] == "poll"]
    assert len(polls) == 2 and polls[0][2] == polls[1][2] and polls[0][3] == comedy.VERDICTS["trial"]
    late = t + 8 * 3600
    comedy_at(db, bot, late)
    with characters.use("baked"):
        said = comedy_at(db, bot, late + 60)
    assert any("the trial: Not guilty" in x for x in said + comedy_at(db, bot, late + 120))
    assert comedy.state(db)["shared"]["result"]["counts"] == [2, 8, 0]


# --- the website and Admin ---------------------------------------------------------------------------------------------------------------------


def test_the_baked_page_is_404_while_off(client: TestClient) -> None:
    for path in ("/api/earn/baked", "/api/earn/baked/life.gif", "/api/earn/baked/card.png"):
        assert client.get(path).status_code == 404


def test_the_baked_page_shows_him_only_after_launch(client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config.settings import get_settings
    from app.earn import gummy_market

    monkeypatch.setattr(get_settings(), "baked_life_mode", "live")

    async def st(db: Session) -> dict[str, Any]:
        return {"token": {"symbol": characters.current().name}, "market": None, "mood": None, "chart": [], "source": {}}

    monkeypatch.setattr(gummy_market, "state", st)
    assert client.get("/api/earn/baked").json()["life"] is None
    put(db, "baked_life", {"game": e.new_state(time.time(), e.Rnd(2)), "msg": {"chat": GROUP, "id": 5}})
    d = client.get("/api/earn/baked").json()
    assert d["token"]["symbol"] == "BAKED" and d["life"]["stats"]["health"] and d["duo"]["friendship"] == 20 and d["caretakers"]["players"] == 0
    assert client.get("/api/earn/baked/life.gif").content.startswith(b"GIF8")


def test_admin_switches_change_one_character_only(db: Session) -> None:
    from app.gummy_game import brain

    with characters.use("baked"):
        brain.set_control(db, "comedy", False)
        assert svc.controls(db)["comedy"] is False
    assert svc.controls(db)["comedy"] is True
    with pytest.raises(ValueError):
        brain.set_control(db, "money", True)


def test_switching_the_passport_on_makes_each_profile_once(db: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config.settings import get_settings
    from app.members import gummy_passport

    for k in ("gummy_passport_mode", "baked_passport_mode", "gummy_life_mode", "baked_life_mode"):
        monkeypatch.setattr(get_settings(), k, "live")
    both_live(db)
    for who in ("gummy", "baked"):
        with characters.use(who):
            svc._passport_account(db, get_settings())
            first = gummy_passport.account(db)
            svc._passport_account(db, get_settings())
            assert gummy_passport.account(db).id == first.id
        d = client.get(f"/api/members/public/{who.upper()}").json()
        assert d["username"] == who.upper() and d["official"] is True and d["character"]["name"] == who.upper()
