"""GUMMY Life Support (owner, 2026-12-02). TEST FIXTURES: made-up caretakers and fixed times; a fake Telegram client records every
call. The parity test runs the same scripted session through the Python engine and the preview's JavaScript copy (node)."""

from __future__ import annotations

import asyncio
import json
import math
import random
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.gummy_game import engine as e
from app.gummy_game import service as svc
from app.gummy_game import sprite
from app.models.gummy_life import GgPlayer

ROOT = Path(__file__).resolve().parents[2]
NOON = 1_796_220_000.0  # a Dubai daytime moment
while e.is_night(NOON) or e.hour_of(NOON) > 9:
    NOON += 3600
LIVE, PREVIEW, OFF = (SimpleNamespace(gummy_life_mode=m, gummy_welcome_mode="off") for m in ("live", "preview", "off"))
R = e.RULES


def fresh(t: float = NOON, seed: int = 7) -> tuple[dict[str, Any], dict[str, Any], e.Rnd]:
    rnd = e.Rnd(seed)
    return e.new_state(t, rnd), {}, rnd


# --- the rules ----------------------------------------------------------------------------------------------------------------


def test_actions_change_stats_and_cooldowns_apply() -> None:
    s, ps, rnd = fresh()
    before = s["stats"]["food"]
    out = e.act(s, ps, "1", "Ann", "feed", NOON, rnd)
    assert out["ok"] and s["stats"]["food"] == min(100, before + 18) and "Ann" in out["toast"] and out["points"] == 1
    again = e.act(s, ps, "1", "Ann", "feed", NOON + 60, rnd)
    assert not again["ok"] and "again in 4 min" in again["toast"]
    assert e.act(s, ps, "2", "Bob", "feed", NOON + 60, rnd)["ok"]  # cooldowns are per person


def test_nothing_happens_at_night() -> None:
    s, ps, rnd = fresh()
    night = NOON
    while not e.is_night(night):
        night += 1800
    e.tick(s, night, rnd)
    stats = dict(s["stats"])
    e.tick(s, night + 5 * 3600, rnd)  # five hours of night
    assert s["stats"] == stats and not s["dead"]
    r = e.act(s, ps, "1", "Ann", "slap", night + 3600, rnd)
    assert not r["ok"] and r["toast"] in R["sleep_lines"] and e.condition(s, night + 3600) == "sleeping"


def test_neglect_kills_him_and_it_takes_three_people_to_revive() -> None:
    s, ps, rnd = fresh()
    t = NOON
    while not s["dead"]:
        t += 1800
        e.tick(s, t, rnd)
    assert s["deaths"] == 1 and e.condition(s, t) == "dead" and e.buttons(s)[0][0]["callback_data"] == "gg:revive"
    assert not e.act(s, ps, "1", "Ann", "feed", t, rnd)["ok"]
    while e.is_night(t):
        t += 1800
    assert "(1/3)" in e.act(s, ps, "1", "Ann", "revive", t, rnd)["toast"]
    assert "already doing CPR" in e.act(s, ps, "1", "Ann", "revive", t + 10, rnd)["toast"]
    e.act(s, ps, "2", "Bob", "revive", t + 20, rnd)
    r = e.act(s, ps, "3", "Cy", "revive", t + 30, rnd)
    assert not s["dead"] and s["revives"] == 1 and "Ann, Bob, Cy" in r["toast"] and s["stats"]["health"] == R["revive"]["health"]
    assert "cpr" in ps["3"]["achievements"]


def test_boss_fight_win_gives_evolution_xp_and_slayer_badges() -> None:
    s, ps, rnd = fresh()
    t = NOON
    while not s["boss"]:
        t += 600
        e.tick(s, t, rnd)
        if e.is_night(t):
            t += 7 * 3600
    hp = s["boss"]["hp"]
    xp0 = s["evo_xp"]
    uid = 0
    while s["boss"]:
        uid += 1
        e.act(s, ps, str(uid), f"P{uid}", "slap", t, rnd)
        t += 1
    assert uid == math.ceil(hp / R["actions"]["slap"]["boss_damage"])
    assert s["evo_xp"] >= xp0 + R["boss"]["win_xp"] and all(p["boss_wins"] == 1 for p in ps.values())
    assert any("defeated" in x for x in s["feed"]) and "slayer" in ps["1"]["achievements"]


def test_mission_completion_and_evolution() -> None:
    s, ps, rnd = fresh()
    e.tick(s, NOON, rnd)
    m = s["mission"]
    action = m["action"] if m["action"] != "*people" else "feed"
    for i in range(m["goal"]):
        e.act(s, ps, str(100 + i), f"C{i}", action, NOON + i, rnd)
    assert s["mission"]["done"] and any("Mission done" in x for x in s["feed"] + [""])
    s["evo_xp"] = 299
    e.act(s, ps, "999", "Zed", "educate", NOON + 500, rnd)
    assert s["stage"] == 1 and "Toddler" in e.caption(s, NOON + 500)


def test_daily_point_cap_and_leaderboards() -> None:
    s, ps, rnd = fresh()
    t = NOON
    for i in range(200):  # one keen caretaker all day
        e.act(s, ps, "1", "Ann", ["feed", "slap", "heal", "educate", "exercise"][i % 5], t, rnd)
        t += 61
    assert ps["1"]["day_points"] <= R["daily_point_cap"]
    e.act(s, ps, "2", "Bob", "feed", t, rnd)
    top = e.leaderboard(ps, t, "2")
    assert top.startswith("Today: 1.Ann") and "You: 1 today" in top and len(top) <= 200


def test_caption_fits_a_telegram_caption_in_every_situation() -> None:
    s, ps, rnd = fresh()
    s["boss"] = {"key": "bear", "hp": 300, "max": 320, "ends_at": NOON + 3600, "hits": {}}
    s["feed"] = ["x" * 120] * 3
    s["dead"], s["cause"] = True, R["death_causes"]["food"]
    assert len(e.caption(s, NOON)) < 1024


# --- the parity test: the preview plays the same game ---------------------------------------------------------------------------


def _script(seed: int = 11) -> dict[str, Any]:
    g = random.Random(seed)
    t, steps = NOON, []
    for _ in range(900):
        t += g.choice([5, 40, 300, 900, 2400, 7200])
        if g.random() < 0.15:
            steps.append({"kind": "tick", "t": t, "market": g.choice([None, "partying", "asleep", "awake"])})
        elif g.random() < 0.1:
            steps.append({"kind": "buy", "t": t, "usd": g.choice([3, 40, 120, 2500])})
        else:
            uid = str(g.randint(1, 25))
            steps.append({"kind": "act", "t": t, "uid": uid, "name": f"P{uid}",
                          "action": g.choice(["feed", "slap", "heal", "educate", "exercise", "revive", "revive", "nope"])})
    return {"seed": 4242, "start": NOON, "steps": steps}


def _python(script: dict[str, Any]) -> dict[str, Any]:
    rnd = e.Rnd(script["seed"])
    s = e.new_state(script["start"], rnd)
    ps: dict[str, Any] = {}
    out = []
    for st in script["steps"]:
        if st["kind"] == "tick":
            r = {"announce": e.tick(s, st["t"], rnd, st.get("market"))}
        elif st["kind"] == "buy":
            r = {"line": e.chain_buy(s, st["usd"], st["t"], rnd)}
        else:
            r = e.act(s, ps, st["uid"], st["name"], st["action"], st["t"], rnd)
        out.append({"r": r, "caption": e.caption(s, st["t"]), "buttons": e.buttons(s), "condition": e.condition(s, st["t"]),
                    "top": e.leaderboard(ps, st["t"], st.get("uid"))})
    return {"steps": out, "state": s, "players": ps}


@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed to run the preview's engine")
def test_the_preview_engine_plays_exactly_the_same_game(tmp_path: Path) -> None:
    script = _script()
    f = tmp_path / "script.json"
    f.write_text(json.dumps(script), encoding="utf-8")
    run = subprocess.run(["node", str(ROOT / "tools/gummy-life-preview/replay.mjs"), str(ROOT / "backend/app/gummy_game/rules.json"), str(f)],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    js, py = json.loads(run.stdout), json.loads(json.dumps(_python(script)))
    for i, (a, b) in enumerate(zip(py["steps"], js["steps"])):
        assert a == b, f"step {i}: {script['steps'][i]}"
    assert py["state"] == js["state"] and py["players"] == js["players"]
    kinds = " ".join(x for st in py["steps"] for x in st["r"].get("announce", []))
    assert "BOSS" in kinds and "died" in kinds or "DEAD" in " ".join(st["caption"] for st in py["steps"])  # the script covers deaths and bosses


# --- the art --------------------------------------------------------------------------------------------------------------------


def test_every_look_renders_and_differs() -> None:
    looks = {f"{s}:{c}": sprite.frame(s, c, 0) for s in sprite.STAGES for c in sprite.CONDITIONS}
    assert len({json.dumps(v) for v in looks.values()}) == len(looks)  # every stage and condition looks different
    gif = sprite.gif(2, "happy")
    assert gif[:6] == b"GIF89a"
    assert set(sprite.export()["looks"]) == set(looks)


# --- Telegram ---------------------------------------------------------------------------------------------------------------------


class Bot:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    async def send_animation(self, chat: Any, gif: bytes, caption: str, buttons: Any = None, html: bool = False, silent: bool = False) -> dict[str, Any]:
        assert gif[:6] == b"GIF89a"
        self.calls.append(("send_animation", chat, caption, buttons))
        return {"message_id": 77}

    async def edit_animation(self, chat: Any, mid: int, gif: bytes, caption: str, buttons: Any = None, html: bool = False) -> None:
        self.calls.append(("edit_animation", mid, caption))

    async def edit_caption(self, chat: Any, mid: int, caption: str, buttons: Any = None, html: bool = False) -> None:
        self.calls.append(("edit_caption", mid, caption))

    async def answer_callback(self, cid: Any, text: str, alert: bool = False) -> None:
        self.calls.append(("answer", text, alert))

    async def edit_message_text(self, chat: Any, mid: int, text: str, html: bool = False, buttons: Any = None) -> dict[str, Any]:
        self.calls.append(("ticker_edit", mid, text))
        return {}

    async def send_message(self, chat: Any, text: str, buttons: Any = None, html: bool = False, reply_to: Any = None, **_: Any) -> dict[str, Any]:
        self.calls.append(("send_message", chat, text, reply_to))
        return {"message_id": 5}


CHAT = -100555


@pytest.fixture
def community(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.community import reconnect

    monkeypatch.setattr(reconnect, "community_ids", lambda _db: (CHAT, {CHAT}))
    monkeypatch.setattr(svc.time, "time", lambda: NOON)


def press(db: Session, bot: Bot, uid: int, action: str, settings: Any = LIVE) -> None:
    cq = {"id": f"c{uid}{action}", "data": "gg:" + action, "from": {"id": uid, "first_name": f"P{uid}"}}
    asyncio.run(svc.handle_callback(db, bot, settings, cq))


def test_one_game_message_and_gummy_points_to_it(db: Session, community: None) -> None:
    bot = Bot()
    assert asyncio.run(svc.handle_command(db, bot, OFF, CHAT, 1, True, 3)) is False
    asyncio.run(svc.handle_command(db, bot, LIVE, CHAT, 1, True, 3))
    assert bot.calls[0][0] == "send_animation" and "GUMMY Life Support" in bot.calls[0][2]
    asyncio.run(svc.handle_command(db, bot, LIVE, CHAT, 2, True, 9))
    assert bot.calls[-1] == ("send_message", CHAT, "🍬 GUMMY is right here ↑ (tap the message above)", 77)
    assert sum(1 for c in bot.calls if c[0] == "send_animation") == 1


def test_presses_answer_instantly_and_edits_are_throttled(db: Session, community: None, monkeypatch: pytest.MonkeyPatch) -> None:
    bot = Bot()
    asyncio.run(svc.post(db, bot, CHAT))
    clock = [NOON + 10]
    monkeypatch.setattr(svc.time, "time", lambda: clock[0])
    press(db, bot, 1, "feed")
    kinds = [c[0] for c in bot.calls]
    answer = next(c for c in bot.calls if c[0] == "answer")
    assert "P1" in answer[1] and kinds.index("answer") < kinds.index("send_message")  # the pop-up first, then the chat ticker
    assert bot.calls[-1][0] in ("edit_caption", "edit_animation")  # and the game message
    edits = sum(1 for c in bot.calls if c[0].startswith("edit"))
    press(db, bot, 2, "slap")  # 0 s later: no edit, marked dirty
    assert sum(1 for c in bot.calls if c[0].startswith("edit")) == edits
    clock[0] += 5
    asyncio.run(svc.tick_job(db, bot, LIVE))  # the job flushes it
    assert sum(1 for c in bot.calls if c[0].startswith("edit")) == edits + 1
    row = db.scalar(select(GgPlayer).where(GgPlayer.tg_user_id == 1))
    assert row.points == 1 and row.data["counts"]["feed"] == 1


def test_top_and_help_are_popups_and_never_edit(db: Session, community: None) -> None:
    bot = Bot()
    asyncio.run(svc.post(db, bot, CHAT))
    press(db, bot, 1, "top")
    press(db, bot, 1, "help")
    assert [c[0] for c in bot.calls[1:]] == ["answer", "answer"] and bot.calls[-1][2] is True


def test_passport_members_see_their_caretaker_record(db: Session, community: None) -> None:
    from app.members import service

    m = service.create_member(db)
    service.link_identity(db, m, "telegram", "31", "ann", "Ann")
    db.commit()
    bot = Bot()
    asyncio.run(svc.post(db, bot, CHAT))
    press(db, bot, 31, "feed")
    v = svc.member_view(db, m.id)
    assert v["points"] == 1 and v["achievements"][0]["key"] == "first_feed" and v["title"] == "Snack Dealer"
    assert db.scalar(select(GgPlayer.member_id).where(GgPlayer.tg_user_id == 31)) == m.id


def test_earn_page_sees_the_same_gummy(db: Session, community: None) -> None:
    v = svc.life_view(db)
    _, state, _ = svc.load(db)
    assert v["stats"]["food"] == e.r0(state["game"]["stats"]["food"]) and v["look"] == svc.look(state["game"], NOON)
    assert v["stage_name"] == "Baby GUMMY" and v["condition"] in sprite.CONDITIONS


def test_launch_posts_once_in_the_gummy_group_and_price_chat_gets_a_link(db: Session, community: None) -> None:
    settings = SimpleNamespace(gummy_life_mode="live", gummy_welcome_mode="off", gummy_life_chat="@thegummyonsolana")
    bot = Bot()
    out = asyncio.run(svc.tick_job(db, bot, settings))
    assert out == {"posted": "@thegummyonsolana"} and bot.calls[0][:2] == ("send_animation", "@thegummyonsolana")
    asyncio.run(svc.tick_job(db, bot, settings))
    assert sum(1 for c in bot.calls if c[0] == "send_animation") == 1  # never a second game message
    asyncio.run(svc.handle_command(db, bot, settings, CHAT, 5, True, 9))  # /gummy in the Price Chat group
    assert bot.calls[-1] == ("send_message", CHAT, "🍬 GUMMY lives here: https://t.me/thegummyonsolana/77", 9)
    assert svc.life_view(db)["play_url"] == "https://t.me/thegummyonsolana/77"


# --- 2026-12-02 round 2: group hug, wake-up, head caretaker ---------------------------------------------------------------------


def test_five_people_in_ten_minutes_give_a_group_hug_once_an_hour() -> None:
    s, ps, rnd = fresh()
    s["stats"]["happy"] = 40
    for i in range(4):
        e.act(s, ps, str(i), f"P{i}", "feed", NOON + i * 60, rnd)
    assert not any("GROUP HUG" in x for x in s["feed"])
    out = e.act(s, ps, "4", "P4", "educate", NOON + 300, rnd)
    assert any("GROUP HUG! 5 caretakers" in x for x in out["announce"])
    for i in range(5, 10):  # five more people straight away: no second hug within the hour
        e.act(s, ps, str(i), f"P{i}", "exercise", NOON + 300 + i, rnd)
    assert sum("GROUP HUG" in x for x in s["feed"]) <= 1 and s.get("hug_at") == NOON + 300


def test_one_person_tapping_alone_never_hugs() -> None:
    s, ps, rnd = fresh()
    for i, a in enumerate(["feed", "slap", "heal", "educate", "exercise"]):
        e.act(s, ps, "1", "Ann", a, NOON + i * 60, rnd)
    assert s.get("hug_at") is None


def test_he_announces_waking_up_in_the_morning() -> None:
    s, ps, rnd = fresh()
    t = NOON
    while not e.is_night(t):
        t += 1800
    e.tick(s, t, rnd)
    morning = t
    while e.is_night(morning):
        morning += 1800
    said = e.tick(s, morning + 1800, rnd)
    assert sum(1 for x in said if x.startswith("☀️")) == 1


def test_yesterdays_head_caretaker_is_crowned_once() -> None:
    s, ps, rnd = fresh()
    e.act(s, ps, "1", "Ann", "feed", NOON, rnd)
    e.act(s, ps, "2", "Bob", "educate", NOON + 10, rnd)
    day = e.day_key(NOON)
    assert e.crown(s, ps, day) == R["crown_line"].format(name="Bob", points=2)
    assert e.crown(s, ps, day) is None
    assert e.crown(s, {}, day + 1) is None  # nobody played: nothing said


# --- on-chain purchases feed GUMMY (owner, 2026-12-02) ---------------------------------------------------------------------------


def test_a_buy_feeds_him_in_proportion_with_an_hourly_cap_and_no_points() -> None:
    s, ps, rnd = fresh()
    s["stats"]["food"] = 10
    line = e.chain_buy(s, 120.0, NOON, rnd)
    assert "$120" in line and s["stats"]["food"] == 10 + 12 and ps == {}
    e.chain_buy(s, 5000.0, NOON + 60, rnd)  # a whale: at most max_food
    assert s["chain_food"] == 12 + 15
    e.chain_buy(s, 5000.0, NOON + 120, rnd)  # 30 food an hour from buys: the cap
    assert s["chain_food"] == 30 and abs(s["stats"]["food"] - (10 + 30)) < 0.5  # (minus two minutes of normal hunger)
    assert "enough snacks" in e.chain_buy(s, 50.0, NOON + 180, rnd)
    assert e.chain_buy(s, 3.0, NOON + 3600, rnd) and s["chain_food"] == 2  # a new hour; tiny buys still get min_food


def test_a_buy_never_revives_and_he_sleeps_through_buys() -> None:
    s, ps, rnd = fresh()
    s["dead"] = True
    assert e.chain_buy(s, 500.0, NOON, rnd) is None and s["dead"]
    s2, _, rnd2 = fresh()
    night = NOON
    while not e.is_night(night):
        night += 1800
    assert e.chain_buy(s2, 500.0, night, rnd2) is None


def test_the_trade_feed_feeds_the_game(db: Session, community: None) -> None:
    from app.earn import gummy_trades
    from tests.test_gummy_trades_20261202 import Bot as TradeBot, Rpc

    settings = SimpleNamespace(gummy_trades_chat="@thegummyonsolana", gummy_trades_min_usd=10, gummy_life_mode="live")
    rpc = Rpc(["none"])
    asyncio.run(gummy_trades.run(db, TradeBot(), settings, rpc, {"price_usd": 0.000375}))
    rpc.sigs = ["trade1", "none"]
    _, v0, _ = svc.load(db)
    food0 = v0["game"]["stats"]["food"]
    asyncio.run(gummy_trades.run(db, TradeBot(), settings, rpc, {"price_usd": 0.000375}))
    _, v1, _ = svc.load(db)
    assert v1["game"]["stats"]["food"] > food0 or e.is_night(NOON)
    assert any(x.startswith("🛒") for x in v1["game"]["feed"])


# --- taps show up in the chat (owner, 2026-12-02) -------------------------------------------------------------------------------


def test_a_burst_of_taps_is_one_ticker_message_edited_and_a_new_burst_gets_a_new_one(db: Session, community: None, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.gummy_game import chat
    from app.models.tradingos import TsAutoDelete

    bot = Bot()
    asyncio.run(svc.post(db, bot, CHAT))
    clock = [NOON + 10]
    monkeypatch.setattr(svc.time, "time", lambda: clock[0])
    monkeypatch.setattr(chat.time, "time", lambda: clock[0])
    press(db, bot, 1, "feed")
    tickers = [c for c in bot.calls if c[0] == "send_message" and "GUMMY live" in c[2]]
    assert len(tickers) == 1 and "P1" in tickers[0][2]
    clock[0] += 5
    press(db, bot, 2, "slap")  # same burst: the ticker is edited, not re-posted
    assert sum(1 for c in bot.calls if c[0] == "send_message" and "GUMMY live" in c[2]) == 1
    edit = [c for c in bot.calls if c[0] == "ticker_edit"][-1]
    assert "P2" in edit[2] and "P1" in edit[2]
    clock[0] += chat.BURST_GAP + 60  # quiet for a while: the next tap posts a fresh ticker at the bottom
    press(db, bot, 3, "educate")
    assert sum(1 for c in bot.calls if c[0] == "send_message" and "GUMMY live" in c[2]) == 2
    assert db.scalar(select(TsAutoDelete)) is not None  # tickers tidy themselves away


def test_big_moments_get_their_own_message_capped_per_hour() -> None:
    from app.gummy_game import chat

    bot = Bot()
    v = {"msg": {"chat": CHAT, "id": 77, "link": "https://t.me/thegummyonsolana/77"}}
    n = asyncio.run(chat.announce(bot, v, ["📰 a small event", "💀 GUMMY died. Cause of death: vibes.", "🤗 GROUP HUG! 5 caretakers"], NOON))
    assert n == 2 and all(c[0] == "send_message" for c in bot.calls)
    for i in range(10):
        asyncio.run(chat.announce(bot, v, [f"✨ GUMMY evolved {i}"], NOON + i))
    assert sum(1 for c in bot.calls if c[0] == "send_message") == chat.BIG_PER_HOUR
    assert chat.is_big("👻 BOSS: FUD Phantom! ...") and not chat.is_big("📰 GUMMY melted")
