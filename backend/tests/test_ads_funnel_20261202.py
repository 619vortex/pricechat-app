"""The three advertisements' first screens (ads.py, ads_art.py). TEST FIXTURES: made-up people, a fake Telegram."""

from __future__ import annotations

import asyncio
import re
import time
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.gummy_game import ads, ads_art, characters
from app.gummy_game import service as svc
from app.models.gummy_life import TgAdUser
from tests.test_league_20261202 import S, Bot, put


def press(db: Session, bot: Bot, data: str) -> None:
    asyncio.run(ads.handle_callback(db, bot, S, {"id": "1", "data": data, "from": {"id": 9, "first_name": "Ann"}, "message": {"message_id": 3, "chat": {"id": 9, "type": "private"}}}))


def first_care(kb: Any) -> str:
    return next(b["callback_data"] for r in kb for b in r if ":act:" in b.get("callback_data", ""))


def test_every_ad_keeps_telegrams_rules() -> None:
    for c in ads.CONCEPTS.values():
        assert len(c["ad"]) <= ads.AD_LIMIT and "\n" not in c["ad"] and "?" not in c["ad"] and c["ad"].isascii()
        words = c["title"] + " " + c["ad"] + " " + c["screen"]
        assert not re.search(r"tamagotchi|token|price|\$|reward|prize|earn|win|free|dying|dead|http|@|buy|crypto", words, re.I)
        assert not re.search(r"\b(?!GUMMY|BAKED|VS)[A-Z]{3,}\b", words)


def test_each_ad_has_its_own_link_and_numbers(db: Session) -> None:
    put(db)
    codes = {c["code"]: c["link"] for c in ads.report(db, S)["campaigns"]}
    assert {k: v.rsplit("=", 1)[1] for k, v in codes.items()} == {"vs": "ad_c_vs", "save": "ad_g_save", "retro": "ad_c_retro"}
    ads.save_campaign(db, "save", "gummy", "Save GUMMY", 20.0)
    with pytest.raises(ValueError):
        ads.save_campaign(db, "vs", "baked", "x", 0)
    asyncio.run(ads.start(db, Bot(), S, 9, 9, "ad_g_save"))
    c = {c["code"]: c for c in ads.report(db, S)["campaigns"]}
    assert (c["save"]["starts"], c["vs"]["starts"], c["save"]["spend_usd"]) == (1, 0, 20.0)
    assert ads.concept("retro7") == "retro" and ads.concept("tg1") == "vs"


@pytest.mark.parametrize(("start", "who", "taps"), [("ad_c_vs", "baked", 1), ("ad_c_retro", "gummy", 1), ("ad_g_save", "gummy", 1), ("ad_g_save", "baked", 2)])
def test_the_tap_that_chooses_is_the_first_care_and_the_next_one_is_the_group(db: Session, start: str, who: str, taps: int) -> None:
    put(db)
    bot = Bot()
    asyncio.run(ads.start(db, bot, S, 9, 9, start))
    _, _, text, kb = bot.last("send_animation")[1]
    assert bot.last("send_animation")[1][1] == ads_art.first(ads.concept(start.split("_")[2])) and len(re.sub(r"<[^>]+>", "", text)) < 100
    assert sum(len(r) for r in kb) == 2
    if taps == 2:
        press(db, bot, f"tgad:pick:{who}")
        kb = bot.last("edit_animation")[1][4]
    press(db, bot, next(b["callback_data"] for r in kb for b in r if f":act:{who}:" in b.get("callback_data", "")))
    done = bot.last("edit_animation")[1]
    assert f"PLAY WITH TEAM {who.upper()}" in done[4][0][0]["text"] and done[4][0][0]["url"].startswith("https://t.me/") and done[4][1][0]["callback_data"] == f"tgad:today:{who}"
    assert not re.search(r"token|reward|claim|\$", done[3], re.I) and "Ann" in done[3].split("</b>")[0]
    with characters.use(who):
        assert sum(svc.players(db)[0]["9"]["counts"].values()) == 1
    u = db.query(TgAdUser).one()
    assert u.who == who and ads.report(db, S)["total"]["first_care_seconds"] is not None


def test_save_gummy_still_offers_baked_and_a_dead_bear_comes_back_critical(db: Session) -> None:
    put(db)
    with characters.use("gummy"):
        row, v, rnd = svc.load(db)
        v["game"]["dead"] = True
        svc.save(db, row, v, rnd)
        db.commit()
    _, _, kb = ads.first_screen(db, "save", "gummy")
    # G2 (owner, 2026-12-05: no permanent death): with the pet on, a bear saved dead loads alive and seriously ill, so the first screen offers
    # care (which nurses him), not Revive
    assert kb[0][0]["callback_data"].startswith("tgad:act:gummy:") and "revive" not in kb[0][0]["callback_data"]
    assert kb[1][0]["callback_data"] == "tgad:pick:baked"
    with characters.use("gummy"):
        g = svc.load(db)[1]["game"]
        assert not g["dead"] and g["pet"]["critical"]


def test_the_pictures_are_small_pixel_gifs() -> None:
    from io import BytesIO

    from PIL import Image

    for k in ads.CONCEPTS:
        b = ads_art.first(k)
        im = Image.open(BytesIO(b))
        assert im.size in ((672, 336), (672, 504)) and im.n_frames >= 2 and len(b) < 60_000


class Groups(Bot):
    """Telegram's answer about who is in which group."""

    def __init__(self, *inside: str) -> None:
        super().__init__()
        self.inside = set(inside)

    async def get_chat_member(self, chat: str, uid: int) -> dict[str, Any]:
        return {"status": "member" if chat.lstrip("@") in self.inside else "left"}


def group_of(who: str) -> str:
    return characters.get(who).links["telegram"].rsplit("/", 1)[-1]


def test_every_step_is_counted_once_for_the_right_campaign(db: Session) -> None:
    put(db)
    bot = Groups()
    asyncio.run(ads.start(db, bot, S, 9, 9, "ad_c_retro"))
    c = lambda code: next(x for x in ads.report(db, S)["campaigns"] if x["code"] == code)  # noqa: E731
    assert (c("retro")["starts"], c("retro")["first_action"], c("retro")["joined"]) == (1, 0, 0)
    kb = bot.last("send_animation")[1][3]
    press(db, bot, kb[1][0]["callback_data"])
    assert (c("retro")["picked"], c("retro")["first_action"], c("retro")["under_30s"]) == ({"gummy": 0, "baked": 1}, 1, 1)
    with characters.use("baked"):
        asyncio.run(ads.tick(db, bot, S))
        assert c("retro")["joined"] == 0  # not in the group yet
        bot.inside.add(group_of("baked"))
        u = db.query(TgAdUser).one()
        u.data = {**u.data, "checked": 0}
        db.commit()
        asyncio.run(ads.tick(db, bot, S))
    assert (c("retro")["joined"], c("retro")["group_action"]) == (1, 0)
    with characters.use("baked"):
        asyncio.run(svc.handle_callback(db, bot, S, {"id": "2", "data": "bk:cuddle", "from": {"id": 9, "first_name": "Ann"}, "message": {"message_id": 5, "chat": {"id": -200, "type": "supergroup"}}}))
    assert c("retro")["group_action"] == 1
    asyncio.run(ads.start(db, bot, S, 9, 9, "ad_g_save"))  # another ad later: the first one keeps them, and they're shown their own team
    assert (c("save")["starts"], c("retro")["starts"]) == (0, 1)
    _, _, text, kb = bot.last("send_animation")[1]
    assert "You're TEAM BAKED" in text and "PLAY WITH TEAM BAKED" in kb[0][0]["text"]


def test_somebody_already_in_the_group_is_not_counted_as_joined(db: Session) -> None:
    put(db)
    bot = Groups(group_of("gummy"))
    asyncio.run(ads.start(db, bot, S, 9, 9, "ad_g_save"))
    press(db, bot, bot.last("send_animation")[1][3][0][0]["callback_data"])
    with characters.use("gummy"):
        asyncio.run(ads.tick(db, bot, S))
        ads.on_action(db, S, 9, False)
    t = ads.report(db, S)["total"]
    assert (t["first_action"], t["joined"], t["in_group_before"], t["group_action"]) == (1, 0, 1, 1)


def test_goals_and_score_in_plain_words_and_never_a_reward(db: Session) -> None:
    put(db)
    bot = Groups()
    asyncio.run(ads.start(db, bot, S, 9, 9, "ad_c_vs"))
    press(db, bot, bot.last("send_animation")[1][3][0][0]["callback_data"])
    live = SimpleNamespace(**{**vars(S), "gummy_goals_mode": "live", "baked_goals_mode": "prepare"})
    with characters.use("gummy"):
        text = ads.today_text(db, live, 9)
        assert "Your goals today" in text and "Today: GUMMY" in text and not re.search(r"reward|claim|token|passport|\$|wallet", text, re.I)
    with characters.use("baked"):
        assert not re.search(r"reward|claim|token", ads.today_text(db, live, 9), re.I)
        ps, _ = svc.players(db)
        from app.gummy_game import goals

        p = ps.setdefault("9", svc.engine.new_player("Ann"))
        _, v, _ = svc.load(db)
        g = goals.ensure(v["game"], p, "9", time.time())
        g["done"], g["complete"] = dict(g["need"]), True
        assert "claim" not in goals.panel(db, live, v["game"], p, "9", time.time())[0].lower()  # nothing to claim while it isn't open
    press(db, bot, "tgad:today:gummy")
    assert "The match" in bot.last("send_message")[1][1] and len(bot.last("send_message")[1][1]) < 1500


def test_the_choose_screen_is_taller_and_lights_both_names() -> None:
    frames = [ads_art._vs(f) for f in range(4)]
    assert all(len(g) == ads_art.SELECT_H for g in frames) and len({str(g) for g in frames}) == 4
    for s in ("GUMMY", "BAKED"):
        assert ads_art._width(s, 2) <= 48


def preview() -> Any:
    return SimpleNamespace(**{**vars(S), "tg_ads_mode": "preview"})


def test_a_fresh_account_can_test_by_the_secret_link_and_is_in_no_number(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    put(db)
    monkeypatch.setattr("app.members.gummy_welcome.is_owner_tg", lambda db, uid: uid == 1)
    bot, pv = Groups(), preview()
    asyncio.run(ads.start(db, bot, pv, 9, 9, "ad_c_vs"))
    assert not bot.calls and db.query(TgAdUser).count() == 0  # owner-only
    ads.set_test(db, True)
    code = ads.report(db, pv)["test"]["link"].rsplit("_", 1)[1]
    asyncio.run(ads.start(db, bot, pv, 9, 9, "ad_c_test0000000000"))  # a guess
    assert not bot.calls
    asyncio.run(ads.start(db, bot, pv, 9, 9, f"ad_c_{code}"))
    act = bot.last("send_animation")[1][3][0][0]["callback_data"]
    asyncio.run(ads.handle_callback(db, bot, pv, {"id": "1", "data": act, "from": {"id": 9, "first_name": "Ann"}, "message": {"message_id": 3, "chat": {"id": 9, "type": "private"}}}))
    rep = ads.report(db, pv)
    assert rep["total"]["starts"] == 0 and all(c["starts"] == 0 for c in rep["campaigns"]) and not any(d["new"] or d["active"] for d in rep["days"])
    run = rep["test"]["runs"][0]
    assert run["fresh"] and run["cared"] and not run["passed"]
    with characters.use("gummy"):
        ads.on_action(db, pv, 9, False)
    assert ads.report(db, pv)["test"]["runs"][0]["passed"]
    for uid in range(20, 30):
        asyncio.run(ads.start(db, Groups(), pv, uid, uid, f"ad_c_{code}"))
    assert len(ads._testers(db)) == ads.MAX_TESTERS
    ads.set_test(db, False)
    assert ads.report(db, pv)["test"]["link"] is None and not ads.open_for(db, pv, 99, code)
    for bad in ("test1", "other"):
        with pytest.raises(ValueError):
            ads.save_campaign(db, bad, "both", "x", 0)


def test_people_an_ad_brought_are_offered_no_gift(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    put(db)
    monkeypatch.setattr("app.members.gummy_welcome.visible", lambda *a: True)
    ads.record_start(db, 9, "both", "vs")
    db.commit()
    with characters.use("gummy"):
        assert svc._nudge(db, S, 9, {}, time.time()) is None
        assert svc._nudge(db, S, 8, {}, time.time()) is not None


def test_daily_players_and_the_cost_of_one(db: Session) -> None:
    put(db)
    ads.save_campaign(db, "vs", "both", "GUMMY VS BAKED", 30.0)
    for uid in (9, 10, 11):
        asyncio.run(ads.start(db, Groups(), S, uid, uid, "ad_c_vs"))
    for uid, i in ((9, 0), (10, 1)):
        bot = Groups()
        kb = ads.first_screen(db, "vs", "both")[2]
        asyncio.run(ads.handle_callback(db, bot, S, {"id": "1", "data": kb[i][0]["callback_data"], "from": {"id": uid, "first_name": f"P{uid}"}, "message": {"message_id": 3, "chat": {"id": uid, "type": "private"}}}))
    r = ads.report(db, S)
    assert (r["total"]["new_starts"], r["total"]["active_today"], r["total"]["active_7d"], r["total"]["cost_per_active"]) == (3, 2, 2, 15.0)
    d = r["days"][0]
    assert len(r["days"]) == 14 and (d["new"], d["cared"], d["gummy"], d["baked"], d["active"], d["active_gummy"], d["active_baked"]) == (3, 2, 1, 1, 2, 1, 1)
    later = ads.report(db, S, time.time() + 8 * 86400)
    assert (later["total"]["active_7d"], later["total"]["cost_per_active"]) == (0, None)


def test_the_launch_checklist_reads_telegram_and_the_switches(db: Session) -> None:
    put(db)

    class T:
        async def get_short_description(self) -> str:
            return ""

        async def get_chat(self, chat: Any) -> dict[str, Any]:
            return {"id": -5, "description": "i am a stoner and i love gettin high" if "baked" in str(chat) else "A gummy bear"}

        async def get_me(self) -> dict[str, Any]:
            return {"id": 7}

        async def get_chat_member(self, chat: Any, uid: int) -> dict[str, Any]:
            return {"status": "administrator"}

    live = SimpleNamespace(**{**vars(S), "gummy_goals_mode": "live", "baked_goals_mode": "prepare", "gummy_life_chat": "@thegummyonsolana", "baked_life_chat": "@bakedonsol", "tg_ads_mode": "preview", "gummy_welcome_mode": "preview", "gummy_tips_mode": "live"})
    x = asyncio.run(ads.checklist(db, T(), live))
    st = {i["key"]: i["state"] for i in x["items"]}
    assert not x["ready"] and st["about"] == "fix" and st["baked_text"] == "fix" and st["gummy_text"] == "ok" and st["gummy_bot"] == "ok"
    assert st["gummy_claims"] == "risk" and st["baked_claims"] == "ok" and st["tips"] == "risk" and st["gift"] == "ok" and st["words"] == "ok" and st["fresh"] == "fix" and st["mode"] == "fix"
    ads.set_tick(db, "telegram_ok", True)
    assert {i["key"]: i["state"] for i in asyncio.run(ads.checklist(db, None, live))["items"]}["telegram_ok"] == "ok"
    assert {i["key"]: i["state"] for i in asyncio.run(ads.checklist(db, None, live))["items"]}["about"] == "unknown"
    with pytest.raises(ValueError):
        ads.set_tick(db, "mode", True)


def test_the_admin_routes(client: Any) -> None:
    x = client.get("/api/tg-ads/checklist")
    assert x.status_code == 200 and any(i["key"] == "fresh" for i in x.json()["items"])
    assert client.post("/api/tg-ads/tick", json={"key": "budget_ok", "on": True}).status_code == 200
    assert client.post("/api/tg-ads/tick", json={"key": "nope", "on": True}).status_code == 422
    assert "test" in client.post("/api/tg-ads/test-link", json={"on": True}).json()["test"]["link"]
    assert client.post("/api/tg-ads/campaign", json={"code": "test9", "who": "both"}).status_code == 422
