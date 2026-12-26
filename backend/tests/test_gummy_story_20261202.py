"""GUMMY's story, friends and wallet (owner, 2026-12-02). TEST FIXTURES: made-up caretakers, fixed clocks, a fake Telegram client, made-up
DEX readings. Nothing is sent anywhere and no transaction exists in this code."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.gummy_game import engine as e
from app.gummy_game import service as svc
from app.gummy_game import story, wallet
from tests.test_gummy_life_20261202 import CHAT, NOON, Bot

DAY0 = e.day_start(NOON)
LIVE = SimpleNamespace(gummy_life_mode="live", gummy_welcome_mode="off", gummy_story_mode="live", gummy_wallet_mode="paper", gummy_life_chat="")
SHADOW = SimpleNamespace(gummy_life_mode="live", gummy_welcome_mode="off", gummy_story_mode="shadow", gummy_wallet_mode="off", gummy_life_chat="")


class PollBot(Bot):
    async def send_poll(self, chat: Any, question: str, options: list[str], **_: Any) -> dict[str, Any]:
        self.calls.append(("poll", question, options))
        return {"message_id": 900}

    async def stop_poll(self, chat: Any, mid: int) -> dict[str, Any]:
        self.calls.append(("stop_poll", mid))
        return {"options": [{"voter_count": 1}, {"voter_count": 5}, {"voter_count": 2}]}


def at(hour: float) -> float:
    return DAY0 + hour * 3600


def state(rnd_seed: int = 3) -> tuple[dict[str, Any], e.Rnd]:
    rnd = e.Rnd(rnd_seed)
    g = e.new_state(at(6), rnd)
    return {"game": g, "msg": {"chat": CHAT, "id": 77, "link": "https://t.me/x/77"}}, rnd


# --- the PC's words are refused unless they keep every rule ---------------------------------------------------------------------------


def test_accept_fills_placeholders_and_refuses_anything_ungrounded() -> None:
    p = story.build("diary", {"x": 1}, {"times_died": 3.0, "iq": 74.0}, ["Ann"])
    assert p["pc_only"] is True and "{n1}" in p["user"]
    v_iq = next(k for k, val in p["vmap"].items() if val == 74.0)
    assert story.accept({"text": f"Dear diary: my IQ is {{{v_iq}}}. {{n1}} says that's a lot."}, p) == "Dear diary: my IQ is 74.00. Ann says that's a lot."
    for bad in ("My IQ is 74 today.", "Ask @someone.", "Time to buy the dip.", "See https://x.y", "{n9} hates me", "short"):
        assert story.accept({"text": bad}, p) is None, bad


def test_pc_only_jobs_never_fall_back_to_a_paid_model(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.intel import router
    from app.models.intel import IntelJob

    called = []

    async def no_cloud(*a: Any, **k: Any) -> Any:
        called.append(1)
        raise AssertionError("must not be called")

    monkeypatch.setattr(router.anthropic_client, "write_json", no_cloud)
    job = IntelJob(kind="growth.write", priority="bulk", route="cloud", shadow=False, status="queued", attempts=0, max_attempts=2,
                   payload=story.build("bed", {}, {}, []))
    db.add(job)
    db.commit()
    out = asyncio.run(router.fallback(db, job, settings=SimpleNamespace(intel_enabled=True, intel_breaking_cloud_first=False)))
    assert out is None or True
    db.refresh(job)
    assert job.result_by == "rules" and called == []


# --- his day -----------------------------------------------------------------------------------------------------------------------


def run_day(db: Session, settings: Any, bot: Any, hours: list[float]) -> tuple[dict[str, Any], list[dict[str, list[str]]]]:
    v, rnd = state()
    outs = []
    for h in hours:
        e.tick(v["game"], at(h), rnd)
        outs.append(asyncio.run(story.tick(db, bot, settings, v, rnd, at(h))))
    return v, outs


def test_a_live_day_diary_work_vote_adventure_money_bed(db: Session) -> None:
    bot = PollBot()
    v, outs = run_day(db, LIVE, bot, [7.1, 9.1, 12.1, 14.1, 15.6, 17.1, 18.1, 23.1])
    feed = [x for o in outs for x in o["feed"]]
    big = [x for o in outs for x in o["big"]]
    assert feed[0].startswith("📔 Dear diary") and any(x.startswith("💼 GUMMY started work as") for x in feed)
    polls = [c for c in bot.calls if c[0] == "poll"]
    assert len(polls) == 1 and len(polls[0][2]) == 3  # one poll a day, three choices
    assert ("stop_poll", 900) in bot.calls and big and "8 votes" in big[0]
    chosen = v["story"]["adventure"]
    assert chosen["key"] == v["story"]["vote"]["options"][1]  # the option with 5 votes won
    assert sum(1 for x in feed if x.startswith("🎒")) == 3 and any(x.startswith("😴") for x in feed)
    assert "outfit" not in v["game"]  # off at bedtime


def test_shadow_decides_and_logs_but_posts_and_changes_nothing(db: Session) -> None:
    bot = PollBot()
    v, outs = run_day(db, SHADOW, bot, [7.1, 9.1, 12.1, 14.1])
    assert all(not o["feed"] and not o["big"] for o in outs) and bot.calls == []
    assert any("Dear diary" in x for x in v["story"]["shadow_log"]) and "outfit" not in v["game"]
    assert not any(x.startswith("📔") for x in v["game"]["feed"])


def test_off_does_nothing(db: Session) -> None:
    v, outs = run_day(db, SimpleNamespace(gummy_story_mode="off"), PollBot(), [7.1, 9.1])
    assert "story" not in v and all(o == {"feed": [], "big": []} for o in outs)


# --- friends (consent) ---------------------------------------------------------------------------------------------------------------


def test_friends_need_a_passport_and_say_yes_and_can_leave(db: Session) -> None:
    from app.members import service
    from app.models.gummy_life import GgPlayer

    bot = Bot()
    asyncio.run(story.friend_start(db, bot, 41, 41))
    assert "Price Chat Passport" in bot.calls[-1][2]  # no Passport: the invitation
    m = service.create_member(db)
    service.link_identity(db, m, "telegram", "41", "ann", "Ann")
    db.commit()
    asyncio.run(story.friend_start(db, bot, 41, 41))
    asyncio.run(story.friend_answer(db, bot, {"id": "c", "from": {"id": 41, "first_name": "Ann"}}, True))
    assert story.friends(db) == {"41": "Ann"}
    ps = {"41": {**e.new_player("Ann"), "day": e.day_key(NOON), "day_points": 7}, "42": {**e.new_player("Bob"), "day": e.day_key(NOON), "day_points": 20}}
    line = story.favourites_line(db, ps, e.day_key(NOON))
    assert line and "Ann" in line and "Bob" not in line  # only friends are named
    asyncio.run(story.friend_start(db, bot, 41, 41, forget=True))
    assert story.friends(db) == {} and db.scalar(select(GgPlayer).where(GgPlayer.tg_user_id == 41)).data["friend"] is False


# --- the wallet (paper) --------------------------------------------------------------------------------------------------------------


def test_paper_liquidity_maths() -> None:
    v, h = wallet.paper_values(1000, 1.0, 4.0)  # price x4: LP = 1000*2, hold = 1000*2.5
    assert (round(v), round(h)) == (2000, 2500)
    st: dict[str, Any] = {}
    m = {"price_usd": 0.0004, "liquidity_usd": 200_000.0, "volume_1h_usd": 10_000.0, "dex": "raydium", "main_pair": "PAIR"}
    assert wallet.step(st, m, 1000.0) and not wallet.step(st, m, 1500.0)  # hourly
    assert wallet.step(st, {**m, "price_usd": 0.0005}, 1000.0 + 3600)
    view = wallet.paper_view(st)
    assert view["value_usd"] < view["hodl_usd"] and view["il_pct"] < 0 and view["fees_usd"] > 0
    assert view["pool_share_pct"] > 0 and len(view["history"]) == 2


def test_the_wallet_is_his_own_never_shown_and_survives_key_rotation(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.members import gummy_welcome, solana

    monkeypatch.setattr(wallet, "mode", lambda settings=None: "paper")
    addr = wallet.ensure_wallet(db)
    assert solana.is_address(addr) and wallet.ensure_wallet(db) == addr
    assert gummy_welcome.state(db).get("wallet_address") != addr  # separate from the reward treasury
    v = wallet.view(db)
    assert v["address"] == addr and "wallet_enc" not in str(v) and "No transaction" in v["note"]
    assert not any(hasattr(wallet, n) for n in ("send", "sign", "transfer", "_send_tokens"))  # nothing can leave in paper mode


def test_wallet_endpoint_is_404_while_off(client: Any) -> None:
    assert client.get("/api/earn/gummy/wallet").status_code == 404


def test_outfit_changes_the_picture_and_look() -> None:
    from app.gummy_game import sprite

    g = {"stage": 0, "dead": False, "boss": None, "stats": {"health": 70, "food": 60, "happy": 50, "iq": 69}, "outfit": "apron"}
    assert svc.look(g, NOON).endswith(":apron") and svc._gif(svc.look(g, NOON)) != sprite.gif(0, "ok")
