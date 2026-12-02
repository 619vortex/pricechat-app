"""The three advertisements' first screens (ads.py, ads_art.py). TEST FIXTURES: made-up people, a fake Telegram."""

from __future__ import annotations

import asyncio
import re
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


def test_save_gummy_still_offers_baked_and_revives_him_when_he_is_dead(db: Session) -> None:
    put(db)
    with characters.use("gummy"):
        row, v, rnd = svc.load(db)
        v["game"]["dead"] = True
        svc.save(db, row, v, rnd)
        db.commit()
    _, _, kb = ads.first_screen(db, "save", "gummy")
    assert kb[0][0]["callback_data"] == "tgad:act:gummy:revive" and kb[1][0]["callback_data"] == "tgad:pick:baked"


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


def test_goals_score_and_reward_in_plain_words(db: Session) -> None:
    from types import SimpleNamespace

    put(db)
    bot = Groups()
    asyncio.run(ads.start(db, bot, S, 9, 9, "ad_c_vs"))
    press(db, bot, bot.last("send_animation")[1][3][0][0]["callback_data"])
    live = SimpleNamespace(**{**vars(S), "gummy_goals_mode": "live", "baked_goals_mode": "prepare"})
    with characters.use("gummy"):
        text = ads.today_text(db, live, 9)
        assert "Your goals today" in text and "Reward: 1 GUMMY a day" in text and "Kiwi Passport" in text and "Claims open now:" in text and "Today: GUMMY" in text
    with characters.use("baked"):
        assert "no reward at the moment" in ads.today_text(db, live, 9)
    press(db, bot, "tgad:today:gummy")
    assert "The match" in bot.last("send_message")[1][1] and len(bot.last("send_message")[1][1]) < 1500


def test_the_choose_screen_is_taller_and_lights_both_names() -> None:
    frames = [ads_art._vs(f) for f in range(4)]
    assert all(len(g) == ads_art.SELECT_H for g in frames) and len({str(g) for g in frames}) == 4
    for s in ("GUMMY", "BAKED"):
        assert ads_art._width(s, 2) <= 48
