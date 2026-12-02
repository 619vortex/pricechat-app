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


@pytest.mark.parametrize(("start", "who", "taps"), [("ad_c_vs", "baked", 2), ("ad_c_retro", "gummy", 2), ("ad_g_save", "gummy", 1)])
def test_choose_care_and_the_group_in_at_most_three_taps(db: Session, start: str, who: str, taps: int) -> None:
    put(db)
    bot = Bot()
    asyncio.run(ads.start(db, bot, S, 9, 9, start))
    _, _, text, kb = bot.last("send_animation")[1]
    assert bot.last("send_animation")[1][1] == ads_art.first(ads.concept(start.split("_")[2])) and len(re.sub(r"<[^>]+>", "", text)) < 80
    assert sum(len(r) for r in kb) == 2
    if taps == 2:
        press(db, bot, f"tgad:pick:{who}")
        kb = bot.last("edit_animation")[1][4]
    press(db, bot, first_care(kb))
    done = bot.last("edit_animation")[1]
    assert f"PLAY WITH TEAM {who.upper()}" in done[4][0][0]["text"] and done[4][0][0]["url"].startswith("https://t.me/") and len(done[4]) == 1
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
        assert im.size == (672, 336) and im.n_frames >= 2 and len(b) < 60_000
