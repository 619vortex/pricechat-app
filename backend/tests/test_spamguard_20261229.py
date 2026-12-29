"""Owner 2026-12-29: moderate the GUMMY and BAKED groups only (Chinese-language spam and fishy ads, never real members), and remove
the GUMMY/BAKED games and Market Battles."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from app.config.settings import Settings
from app.telegram import moderation, spamguard as G

REAL = ["gm frens, chart looking good today", "who's holding GUMMY since launch?", "lol BAKED is cooking",
        "check dexscreener, volume is up", "@Kiwilegit when the next stream?", "I bought more at the dip https://dexscreener.com/solana/x"]
SPAM = [("加入我们的电报群，每天免费领取空投代币，名额有限", "chinese"),
        ("🚀 Huge AIRDROP live now, claim your free tokens at https://gummy-claim.xyz", "ad"),
        ("Best volume bot and trending service, DM me @cryptopromo_team", "ad"),
        ("join here t.me/+AbCdEfGh123", "ad"),
        ("Lost access? Recover your wallet funds fast, contact me @walletfixer", "ad")]


def test_the_rules_catch_spam_and_leave_ordinary_chat() -> None:
    for text, why in SPAM:
        assert G.verdict(text) == why, text
    for text in REAL:
        assert G.verdict(text) is None, text
    assert G.verdict("一点中文 but mostly an English message about the chart today") is None  # a few characters is not spam


class Client:
    def __init__(self, admins: set[int] | None = None, down: bool = False) -> None:
        self.admins, self.down, self.deleted = admins or set(), down, []

    async def get_chat_administrators(self, chat: int) -> list[dict[str, Any]]:
        if self.down:
            raise RuntimeError("telegram down")
        return [{"user": {"id": a}} for a in self.admins]

    async def delete_message(self, chat: int, mid: int) -> None:
        self.deleted.append(mid)


def run(db: Any, client: Client, items: list[tuple], m: str = "live") -> dict[str, int]:
    moderation._admins.clear()
    return asyncio.run(G.run(db, client, SimpleNamespace(spam_guard_mode=m), items))


def test_only_strangers_lose_spam_known_members_and_admins_never(db: Any) -> None:
    chat = -1001
    c = Client(admins={7})
    # a stranger's spam goes; an admin's identical message stays
    assert run(db, c, [(chat, 50, 1, SPAM[1][0], ()), (chat, 7, 2, SPAM[1][0], ())])["deleted"] == 1 and c.deleted == [1]
    # a member with three ordinary messages is known: even a spammy line from them stays
    run(db, c, [(chat, 60, 10 + i, REAL[i], ()) for i in range(3)])
    c2 = Client()
    assert run(db, c2, [(chat, 60, 20, SPAM[3][0], ())])["spared"] == 1 and c2.deleted == []
    log = G.load(db)["log"]
    assert log[0]["acted"] == "spared: known member" and any(e["acted"] == "deleted" for e in log)


def test_no_answer_from_telegram_means_the_message_stays(db: Any) -> None:
    c = Client(down=True)
    assert run(db, c, [(-1002, 99, 5, SPAM[0][0], ())])["deleted"] == 0 and c.deleted == []


def test_shadow_mode_deletes_nothing(db: Any) -> None:
    c = Client()
    assert run(db, c, [(-1003, 98, 6, SPAM[0][0], ())], m="shadow")["shadow"] == 1 and c.deleted == []


def test_only_the_named_groups_are_guarded() -> None:
    s = SimpleNamespace(spam_guard_mode="live", spam_guard_chats="@thegummyonsolana,@bakedonsol")
    grp = lambda u: SimpleNamespace(username=u, chat_type="supergroup")  # noqa: E731
    assert G.guarded(s, grp("TheGummyOnSolana")) and G.guarded(s, grp("bakedonsol"))
    assert not G.guarded(s, grp("thepricechat")) and not G.guarded(s, SimpleNamespace(username="bakedonsol", chat_type="private"))
    assert not G.guarded(SimpleNamespace(spam_guard_mode="off", spam_guard_chats="@bakedonsol"), grp("bakedonsol"))


def test_the_games_and_battles_read_off_while_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings.model_fields["games_removed"].default is True  # production: removed unless switched back on
    monkeypatch.setenv("GAMES_REMOVED", "true")
    monkeypatch.setenv("GUMMY_LIFE_MODE", "live")
    monkeypatch.setenv("BAKED_LIFE_MODE", "live")
    monkeypatch.setenv("PREDICTIONS_BATTLES", "live")
    monkeypatch.setenv("LEAGUE_MODE", "live")
    s = Settings()
    assert s.games_removed and s.gummy_life_mode == s.baked_life_mode == s.predictions_battles == s.league_mode == "off"
    monkeypatch.setenv("GAMES_REMOVED", "false")
    s = Settings()
    assert s.gummy_life_mode == "live" and s.predictions_battles == "live"  # switching the removal off restores what was set


def test_the_game_pages_and_menus_are_gone_while_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.main import create_app

    def paths(removed: bool) -> set[str]:
        monkeypatch.setenv("GAMES_REMOVED", "true" if removed else "false")
        from app.config.settings import get_settings
        get_settings.cache_clear()
        try:
            return set(create_app(Settings()).openapi()["paths"])
        finally:
            get_settings.cache_clear()

    on, off = paths(False), paths(True)
    game = {p for p in on if "gummy" in p or "baked" in p}
    assert game and not ({p for p in off if "gummy" in p or "baked" in p} & game)
