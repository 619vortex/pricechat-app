"""The private menu, coloured buttons and smoother pictures (menu.py, pet.py, art.py). TEST FIXTURES: made-up people, a fake Telegram."""

from __future__ import annotations

import asyncio
import re
import time
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.gummy_game import ads, art, characters, engine as e, league, menu, pet, teams
from app.gummy_game import pet_words as W
from app.gummy_game import service as svc

S = SimpleNamespace(gummy_life_mode="live", baked_life_mode="live", gummy_goals_mode="live", baked_goals_mode="prepare", gummy_pet_mode="live", baked_pet_mode="live",
                    tg_ads_mode="off", versus_mode="off", league_mode="live", gummy_welcome_mode="off", gummy_passport_mode="off", baked_passport_mode="off",
                    baked_life_chat="", gummy_life_chat="", comedy_mode="off")


class Bot:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def __getattr__(self, k: str) -> Any:
        async def f(*a: Any, **kw: Any) -> dict[str, Any]:
            self.calls.append((k, a, kw))
            return {"message_id": 5, "chat": {"id": 1}}
        return f

    def of(self, k: str) -> list[tuple[str, tuple[Any, ...], dict[str, Any]]]:
        return [c for c in self.calls if c[0] == k]


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(svc, "_gif", lambda lk: lk.encode())


def start(db: Session, **pet_kw: Any) -> None:
    teams.choose(db, S, 9, "gummy", time.time())  # G1: a team is joined with one tap before care counts (never silently)
    row, v, rnd = svc.load(db)
    pet.ensure(v["game"], True, time.time())
    v["game"]["pet"].update(pet_kw)
    svc.save(db, row, v, rnd)
    db.commit()


def press(db: Session, bot: Bot, data: str, chat: str = "private") -> None:
    cq = {"id": "1", "data": characters.current().prefix + data, "from": {"id": 9, "first_name": "Sam"},
          "message": {"message_id": 3, "animation": {"file_id": "x"}, "chat": {"id": 9 if chat == "private" else -100, "type": chat}}}
    asyncio.run(svc.handle_callback(db, bot, S, cq))


def check(text: str, kb: list[list[dict[str, str]]]) -> None:
    assert len(re.sub(r"<[^>]+>", "", text)) <= 1024
    for tag in ("b", "code", "i"):
        assert text.count(f"<{tag}>") == text.count(f"</{tag}>")
    assert kb and all(kb) and all(len(b["callback_data"].encode()) <= 64 for r in kb for b in r)
    assert all(b.get("style", "primary") in ("primary", "success", "danger") for r in kb for b in r)


@pytest.mark.parametrize("who", ["gummy", "baked"])
def test_every_page_opens_for_a_new_person_and_one_with_everything(db: Session, who: str) -> None:
    with characters.use(who):
        start(db, wardrobe=list(W.OUTFITS), worn="scarf", known={k: {"feel": "love", "by": "<b>Al & co"} for k in W.FOODS},
              hall=[{"gen": 1, "name": "X", "branch": "foodie", "days": 14, "personality": []}])
        _, v, _ = svc.load(db)
        for ps in ({}, {"9": {**e.new_player("Sam"), "bond": {"n": 500, "day": 1, "today": 0, "last": 1}, "counts": {"feed": 4}}}):
            for name in menu.PAGES:
                check(*menu.page(db, S, name, v["game"], ps, "9", time.time()))
        assert "<b>Al" not in menu.page(db, S, "food", v["game"], {}, "9", time.time())[0]
        v["game"]["dead"], v["game"]["cause"] = True, "x"
        text, kb = menu.page(db, S, "care", v["game"], {}, "9", time.time())
        assert kb[0][0]["callback_data"].endswith("m:do:revive")
        check(*menu.page(db, S, "home", v["game"], {}, "9", time.time()))


def test_the_group_button_opens_the_private_menu_and_the_group_itself_gets_nothing(db: Session) -> None:
    start(db)
    bot = Bot()
    press(db, bot, "menu", "supergroup")
    assert bot.of("answer_callback")[0][2]["url"].endswith("?start=ggmenu") and len(bot.calls) == 1
    press(db, bot, "m:care", "supergroup")
    press(db, bot, "m:do:feed", "supergroup")
    assert {c[0] for c in bot.calls} == {"answer_callback"}
    ps, _ = svc.players(db)
    assert "9" not in ps  # nothing was done
    press(db, bot, "menu")
    assert len(bot.of("send_animation")) == 1


def test_care_from_the_menu_is_the_same_care_and_the_menu_shows_it(db: Session) -> None:
    start(db)
    bot = Bot()
    press(db, bot, "m:do:wash")
    ps, _ = svc.players(db)
    assert ps["9"]["counts"]["wash"] == 1 and len(bot.of("answer_callback")) == 1
    edits = bot.of("edit_animation") + bot.of("edit_caption")
    assert len(edits) == 1 and not bot.of("edit_message_text")
    press(db, bot, "m:do:nonsense")
    press(db, bot, "m:nope")
    assert len(bot.of("answer_callback")) == 3


def test_an_outfit_is_chosen_from_what_is_unlocked_with_the_same_gap(db: Session) -> None:
    start(db, wardrobe=["scarf", "cape"])
    bot = Bot()
    press(db, bot, "m:wear:crown")
    assert "isn't unlocked" in bot.of("answer_callback")[-1][1][1]
    press(db, bot, "m:wear:cape")
    assert svc.load(db)[1]["game"]["pet"]["worn"] == "cape"
    press(db, bot, "m:wear:scarf")
    assert "changed" in bot.of("answer_callback")[-1][1][1] and svc.load(db)[1]["game"]["pet"]["worn"] == "cape"


def test_the_game_message_has_four_care_buttons_the_wanted_one_green_and_one_quiet_row(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """G1 (owner, 2026-12-04): Feed · Play · Wash (· Tidy with the room on), then only what's needed, then ❓ How to play · ☰ More. Goals and
    the League moved into ☰ More (the menu's home page still has both)."""
    start(db)
    monkeypatch.setattr(league, "mode", lambda s=None: "live")
    _, v, _ = svc.load(db)
    g = v["game"]
    g["stats"].update(hygiene=12, food=90, energy=90, happy=90, health=90, affection=90)
    rows = svc._buttons(g, time.time())
    assert [b["callback_data"] for b in rows[0]] == ["gg:feed", "gg:slap", "gg:wash"] and len(rows) == 2
    assert [b["text"].split(" ", 1)[1] for b in rows[0]] == ["Feed", "Play", "Wash"]
    assert [b["callback_data"] for b in rows[0] if b.get("style") == "success"] == ["gg:wash"]
    assert [b["callback_data"] for b in rows[-1]] == ["gg:help", "gg:menu"] and "style" not in rows[-1][-1]
    assert not any(b["callback_data"] in ("gg:league", "gg:goals") for r in rows for b in r)
    home_kb = menu.page(db, S, "home", g, {}, "9", time.time())[1]
    assert {"gg:goalsnew", "gg:m:league"} <= {b["callback_data"] for r in home_kb for b in r}  # still reachable
    assert "❗" in pet.bars(g["stats"]) and "⚡" not in pet.bars(g["stats"])  # four needs; energy is never shown
    cap = pet.caption(g, time.time())
    assert len(cap.split("\n")) <= 3 and "IQ" not in cap and "▰" not in cap
    assert {r[0]["style"] for r in ads._kb_pick(db)} == {"danger", "success"}


def test_pictures_move_smoothly_loop_and_show_what_he_eats() -> None:
    assert set(art.FOODS) == set(W.FOODS)
    for food in art.FOODS:
        art.frame("baked", 1, "ok", 1.33, react="eat-" + food)
    for who in ("gummy", "baked"):
        for cond in art.FACE:
            for react in ("", *art.REACT):
                for marks in ("", "w", "h"):
                    a, b = art._motion(who, cond, react, marks, 0.0), art._motion(who, cond, react, marks, 7.999)
                    assert max(abs(x - y) for x, y in zip(a, b)) < 0.3  # the last picture leads back into the first
        for marks in ("m", "e", "r"):
            art.frame(who, 4, "ok", 2.67, branch="foodie", marks=marks)
    assert art.frame("gummy", 1, "ok", 2, marks="m").tobytes() != art.frame("gummy", 1, "ok", 2, marks="e").tobytes()


def test_start_words_reach_the_menu(db: Session) -> None:
    with characters.use("baked"):
        start(db)
        assert menu.open_url(db).endswith("=bkmenu")
        bot = Bot()
        asyncio.run(menu.open_menu(db, bot, S, 9, 9))
        assert len(bot.of("send_animation")) == 1
