"""Group bot QA fixes, 2026-12-08 (menus, /start, /help, /rules, trading hidden, group trade results). From the QA's reproducing
tests (qa_core_menu.py, qa_trade_member.py) with the assertions flipped to the fixed behaviour. Owner decisions (2026-12-08):
"Hide trading promotion and trading commands from the main menus, while preserving access to existing positions, withdrawals
and safety controls" and "Simplify menus separately for Price Chat, GUMMY and BAKED". Fake Telegram, fake markets; no network."""

import asyncio
import re
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.community import ai_consent, reconnect
from app.db.base import utcnow
from app.models.exchange import ExSetting
from app.models.trading import TrPosition
from app.predictions import telegram as predictions
from app.telegram import moderation
from app.tradingbot.hyperliquid import InfoClient
from app.tradingos import bot, tgtrade
from app.tradingos import exchange as xch

from tests.test_tg_trading import TG, FakeReader, banter, gsay, last_token, md, say  # noqa: F401
from tests.test_trading_os import FakeMD, kiwi

ROUTED_BOT = bot.PUBLIC | bot.PRIVATE | {"/long", "/short", "/buy", "/sell"}
ROUTED_BEFORE = ({"/gummy", "/baked", "/league", "/tweet", "/pulse"} | ai_consent.WITHDRAW_COMMANDS | reconnect.COMMANDS
                 | predictions.COMMANDS | set(moderation.COMMANDS))
ROUTED = ROUTED_BOT | ROUTED_BEFORE
TRADING = (bot.PRIVATE - bot.alerts.COMMANDS - {"/vpn"}) | tgtrade.COMMANDS - {"/market"} | {"/long", "/short", "/buy", "/sell"}
ALL_MENUS = {"private": bot.MENU_PRIVATE, "group": bot.MENU_GROUP, **bot.MENU_GAME}
COMMUNITY, GUMMY_GROUP, BAKED_GROUP = -100, -300, -200
S = SimpleNamespace(gummy_life_chat="@thegummyonsolana", baked_life_chat="@bakedonsol", kiwi_reconnect_mode="off")


@pytest.fixture(autouse=True)
def _no_hyperliquid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tgtrade, "recheck_referral", lambda db, m: None)
    monkeypatch.setattr(xch, "ReadOnlyExecutor", FakeReader)
    monkeypatch.setattr(xch, "user_fees", lambda mode, a, transport=None: {"taker": 0.00045, "maker": 0.00015, "referral_discount": 0.04})
    monkeypatch.setattr(xch, "agent_record", lambda mode, master, agent, transport=None: {"address": agent, "validUntil": None})
    monkeypatch.setattr(xch, "balances", lambda mode, a, transport=None: {"perps": 1234.56, "spot_usdc": 0.0, "unified": False, "trading": 1234.56})
    monkeypatch.setattr(InfoClient, "portfolio", lambda self, a: {})
    bot._HELP_SHOWN.clear()


@pytest.fixture
def groups(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """GUMMY's game message lives in his own group, BAKED's in his; the community is @thepricechat (-100)."""
    for key, chat in (("gummy_life", GUMMY_GROUP), ("baked_life", BAKED_GROUP)):
        db.merge(ExSetting(key=key, value={"msg": {"chat": chat, "id": 5}}, updated_at=utcnow()))
    db.commit()
    monkeypatch.setattr("app.config.settings.get_settings", lambda: S)
    monkeypatch.setattr("app.community.reconnect.community_ids", lambda db: (COMMUNITY, {COMMUNITY}))


def _help_commands(text: str) -> set[str]:
    return set(re.findall(r"(?<![\w/<])/[a-z_]+", text))


# ---------------------------------------------------------------- menus
def test_every_menu_entry_is_routed_short_and_free_of_trading() -> None:
    for where, menu in ALL_MENUS.items():
        cmds = {"/" + c for c, _ in menu}
        assert cmds <= ROUTED, (where, cmds - ROUTED)
        assert not cmds & TRADING, (where, cmds & TRADING)  # owner: no trading commands in any menu
        assert 3 <= len(menu) <= 12 and all(len(d) <= 256 for _, d in menu), where
        assert "/help" in cmds, where


def test_each_place_gets_its_own_menu() -> None:
    group = {c for c, _ in bot.MENU_GROUP}
    assert {"price", "chart", "signal", "alert", "predict", "stats", "leaderboard", "rules", "help"} <= group  # market tools + Battles
    assert not {"gummy", "baked", "league"} & group
    assert [c for c, _ in bot.MENU_GAME["gummy"]] == ["gummy", "league", "rules", "help"]
    assert [c for c, _ in bot.MENU_GAME["baked"]] == ["baked", "league", "rules", "help"]
    private = {c for c, _ in bot.MENU_PRIVATE}
    assert {"price", "chart", "predict", "stats", "passport", "aiwithdraw", "help"} <= private


class MenuClient:
    def __init__(self, refuse: Any = None) -> None:
        self.calls: list[tuple[Any, list[str]]] = []
        self.refuse = refuse

    async def set_commands(self, commands: list[tuple[str, str]], scope: Any = "default") -> None:
        if isinstance(scope, dict) and scope.get("chat_id") == self.refuse:
            raise RuntimeError("Bad Request: chat not found")
        self.calls.append((scope, [c for c, _ in commands]))


def test_ensure_menu_sets_one_menu_per_group(db: Session, groups: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bot, "_menu_set", False)
    c = MenuClient()
    asyncio.run(bot.ensure_menu(c, db))
    scopes = {str(s): cmds for s, cmds in c.calls}
    assert scopes["default"] == scopes["all_private_chats"] == [x for x, _ in bot.MENU_PRIVATE]
    assert scopes["all_group_chats"] == [x for x, _ in bot.MENU_GROUP]
    assert c.calls[3:] == [({"type": "chat", "chat_id": COMMUNITY}, [x for x, _ in bot.MENU_GROUP]),
                           ({"type": "chat", "chat_id": GUMMY_GROUP}, ["gummy", "league", "rules", "help"]),
                           ({"type": "chat", "chat_id": BAKED_GROUP}, ["baked", "league", "rules", "help"])]
    assert bot._menu_set


def test_ensure_menu_survives_a_group_it_cannot_reach(db: Session, groups: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bot, "_menu_set", False)
    c = MenuClient(refuse=BAKED_GROUP)
    asyncio.run(bot.ensure_menu(c, db))
    assert len(c.calls) == 5 and bot._menu_set  # BAKED's group skipped (logged), every other menu set


def test_ensure_menu_uses_the_configured_username_before_a_game_message_exists(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.config.settings.get_settings", lambda: S)
    monkeypatch.setattr("app.community.reconnect.community_ids", lambda db: (COMMUNITY, {COMMUNITY}))
    chats = [chat for _, chat in bot.menu_chats(db)]
    assert chats == [COMMUNITY, "@thegummyonsolana", "@bakedonsol"]
    monkeypatch.setattr("app.config.settings.get_settings", lambda: SimpleNamespace(gummy_life_chat="", baked_life_chat="@bakedonsol"))
    assert [chat for _, chat in bot.menu_chats(db)] == [COMMUNITY, "@bakedonsol"]  # GUMMY in the community: Price Chat's menu


def test_client_sends_a_chat_scope() -> None:
    from app.telegram.client import TelegramBotClient

    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "result": True})

    async def go() -> None:
        c = TelegramBotClient("1:x", "https://api.telegram.test", transport=httpx.MockTransport(handler))
        await c.set_commands([("help", "All commands")], {"type": "chat", "chat_id": -200})
        await c.set_commands([("help", "All commands")], "all_group_chats")
        await c.aclose()

    asyncio.run(go())
    assert seen[0]["scope"] == {"type": "chat", "chat_id": -200} and seen[1]["scope"] == {"type": "all_group_chats"}


# ---------------------------------------------------------------- /start and /help: no trading pitch
def test_help_has_battles_and_aiwithdraw_and_no_trading_section(db: Session, md: FakeMD) -> None:
    text = say(db, TG(), 3006, "/help")
    assert "/help trading" not in text and "Trading bot" not in text and "/mainnet" not in text and "/open" not in text
    assert "4% off" not in text and "hyperliquid" not in text.lower()
    assert "<b>Market Battles</b>" in text and "/predict" in text and "/stats" in text and "/leaderboard" in text
    assert "/aiwithdraw" in text
    assert "/positions" in text and "/close" in text and "/pause" in text  # one line for existing traders
    assert _help_commands(bot.HELP) <= ROUTED
    for game in bot.HELP_GAME.values():
        assert _help_commands(game) <= ROUTED


def test_trading_commands_still_answer_when_typed(db: Session, md: FakeMD) -> None:
    banter(db, "3010")
    tg = TG()
    for c in ("/positions", "/close", "/closeall", "/pause", "/resume", "/orders", "/balance"):
        out = say(db, tg, 3010, c)
        assert "I don't know" not in out, (c, out)
    assert "/closeall" in say(db, tg, 3010, "/help trading")  # still answered, just not advertised


def test_private_start_has_no_trading_pitch(db: Session, md: FakeMD) -> None:
    from app.tradingbot.service import settings as earn_settings

    earn_settings(db).referral_url = "https://app.hyperliquid.xyz/join/KIWI"
    db.commit()
    tg = TG()
    unlinked = say(db, tg, 3011, "/start")
    for gone in ("4% off", "Hyperliquid", "tap ENTER", "How it works", "trading bot"):
        assert gone not in unlinked, gone
    assert "/price" in unlinked and "/predict" in unlinked and "link this Telegram" in unlinked and "private key" in unlinked
    assert tg.buttons[-1] == [[{"text": "Link my Price Chat Passport", "url": f"{bot.SITE}/passport"}]]
    kiwi(db, 4, "3012")
    member = say(db, tg, 3012, "/start")
    assert "Hi " in member and "Your trades" not in member and "ENTER" not in member and "4% off" not in member


def test_private_start_keeps_an_existing_traders_positions_in_reach(db: Session, md: FakeMD) -> None:
    banter(db, "3013")
    tg = TG()
    say(db, tg, 3013, "/open BTC long 50 3x")
    asyncio.run(bot.handle_callback(db, tg, {"id": "q", "data": f"mo:{last_token(db)}", "from": {"id": 3013}}))
    assert db.scalar(select(TrPosition)).status == "OPEN"
    out = say(db, tg, 3013, "/start")
    assert "<b>Your trades</b>  1 open position" in out and "/positions · /close · /pause" in out


# ---------------------------------------------------------------- per-group /help and /rules, flood limit
def test_game_groups_get_their_own_help_and_rules(db: Session, md: FakeMD, groups: None) -> None:
    tg = TG()
    asyncio.run(bot.handle_command(db, tg, GUMMY_GROUP, 1, "/help", group=True, reply_to=3, chat_username="thegummyonsolana"))
    assert tg.sent[-1][2] == bot.HELP_GAME["gummy"]  # no Price Chat footer, no trading link
    asyncio.run(bot.handle_command(db, tg, BAKED_GROUP, 1, "/help", group=True, reply_to=3))
    assert tg.sent[-1][2] == bot.HELP_GAME["baked"] and "/baked" in tg.sent[-1][2]
    asyncio.run(bot.handle_command(db, tg, BAKED_GROUP, 1, "/rules", group=True, reply_to=3))
    assert tg.sent[-1][2].startswith("📜 <b>Group rules</b>") and "@botpricechat" not in tg.sent[-1][2]
    asyncio.run(bot.handle_command(db, tg, COMMUNITY, 1, "/help", group=True, reply_to=3))
    assert tg.sent[-1][2].startswith(bot.HELP) and "Market Battles" in tg.sent[-1][2]


def test_help_and_rules_answer_once_a_minute_per_group(db: Session, md: FakeMD) -> None:
    tg = TG()
    for _ in range(16):
        asyncio.run(bot.handle_command(db, tg, COMMUNITY, 1, "/help", group=True, reply_to=3, throttle=True))
        asyncio.run(bot.handle_command(db, tg, COMMUNITY, 1, "/rules", group=True, reply_to=3, throttle=True))
    assert len(tg.sent) == 2  # one /help and one /rules, not 32 long replies
    asyncio.run(bot.handle_command(db, tg, -555, 1, "/help", group=True, reply_to=3, throttle=True))
    assert len(tg.sent) == 3  # another group has its own minute
    for _ in range(3):
        asyncio.run(bot.handle_command(db, tg, 77, 77, "/help", throttle=True))
    assert len(tg.sent) == 6  # private chats are never limited
    assert bot._repeat_in_chat(COMMUNITY, "/help", now=10**9) is False  # a minute later it answers again


# ---------------------------------------------------------------- a group trade's result is never lost
class DMBlocked(TG):
    """TEST FIXTURE: Telegram refuses private messages to people who never pressed Start (403)."""

    async def send_message(self, chat_id: Any, text: str, buttons: Any = None, html: bool = False, reply_to: Any = None) -> dict[str, Any]:
        if isinstance(chat_id, int) and chat_id > 0:
            raise RuntimeError("Forbidden: bot can't initiate conversation with a user")
        return await super().send_message(chat_id, text, buttons, html, reply_to)


def test_member_group_confirm_result_is_posted_in_the_group_when_dm_fails(db: Session, md: FakeMD) -> None:
    banter(db, "3004")
    tg = DMBlocked()
    gsay(db, tg, 3004, "/open BTC long 50 3x", msg_id=20)
    token = last_token(db)
    msg = {"message_id": 21, "chat": {"id": -100, "type": "supergroup"}, "reply_to_message": {"from": {"id": 3004}}}
    asyncio.run(bot.handle_callback(db, tg, {"id": "q", "data": f"mo:{token}", "from": {"id": 3004}, "message": msg}))
    pos = db.scalar(select(TrPosition))
    assert pos is not None and pos.status == "OPEN"
    kind, chat, text = tg.sent[-1][:3]
    assert chat == -100 and "filled" in text and f"#{pos.id}" in text and "press start" in text.lower()
    assert tg.replies[-1] == 21


def test_group_close_button_posts_no_pnl_in_the_group(db: Session, md: FakeMD) -> None:
    banter(db, "3014")
    tg = TG()
    say(db, tg, 3014, "/open BTC long 50 3x")
    asyncio.run(bot.handle_callback(db, tg, {"id": "q", "data": f"mo:{last_token(db)}", "from": {"id": 3014}}))
    pos = db.scalar(select(TrPosition))
    blocked = DMBlocked()
    msg = {"message_id": 30, "chat": {"id": -100, "type": "supergroup"}, "reply_to_message": {"from": {"id": 3014}}}
    asyncio.run(bot.handle_callback(db, blocked, {"id": "q2", "data": f"cl:{pos.id}", "from": {"id": 3014}, "message": msg}))
    text = blocked.sent[-1][2]
    assert blocked.sent[-1][1] == -100 and text.startswith(f"Closed #{pos.id} BTC.") and "$" not in text


def test_a_private_dm_failure_still_raises(db: Session, md: FakeMD) -> None:
    """Nothing changes in a private chat: there is no group to fall back to."""
    banter(db, "3015")
    tg = TG()
    say(db, tg, 3015, "/open BTC long 50 3x")
    with pytest.raises(RuntimeError):
        asyncio.run(bot.handle_callback(db, DMBlocked(), {"id": "q", "data": f"mo:{last_token(db)}", "from": {"id": 3015}}))


# ---------------------------------------------------------------- minor wording
@pytest.mark.parametrize("data", ["zz:1", "sig:x", "sig:1:2:3", "", "pd-old"])
def test_unknown_or_stale_buttons_are_answered(db: Session, data: str) -> None:
    tg = TG()
    asyncio.run(bot.handle_callback(db, tg, {"id": "cb", "data": data, "from": {"id": 9}}))
    assert tg.sent == [("answer", "cb", "This button has expired.")]


def test_reconnect_on_says_what_is_true_and_names_the_bot(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    class Bot:
        def __init__(self) -> None:
            self.sent: list[str] = []

        async def send_message(self, chat_id: Any, text: str, **kw: Any) -> None:
            self.sent.append(text)

    b = Bot()
    monkeypatch.setattr("app.config.settings.get_settings", lambda: SimpleNamespace(kiwi_reconnect_mode="off"))
    asyncio.run(reconnect.handle_command(db, b, 1, 1, "/reconnect_on", False, None, "Alice"))
    assert "Kiwi" not in b.sent[-1] and "may tag you now" not in b.sent[-1] and "Price Chat bot" in b.sent[-1]
    monkeypatch.setattr("app.config.settings.get_settings", lambda: SimpleNamespace(kiwi_reconnect_mode="live"))
    asyncio.run(reconnect.handle_command(db, b, 1, 1, "/reconnect_on", False, None, "Alice"))
    assert b.sent[-1].startswith("Done: the Price Chat bot may tag you now and then")
    asyncio.run(reconnect.handle_command(db, b, 1, 1, "/reconnect_off", False, None, "Alice"))
    assert "Kiwi" not in b.sent[-1] and "won't tag you" in b.sent[-1]


# ---------------------------------------------------------------- through the real listener: BAKED's group answers its menu
async def test_bakeds_group_answers_help_and_rules_through_the_listener(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tgtrade, "_bip39", lambda: frozenset({"abandon"}))  # the seed-phrase word list (a blocked DLL on some dev PCs)
    from app.telegram.client import TelegramBotClient
    from app.telegram.ingestion import TelegramIngestor
    from app.telegram.state import TelegramRuntime
    from tests.fakes import TOKEN, FakeTelegram

    class Fake(FakeTelegram):
        def _handle(self, request: httpx.Request) -> httpx.Response:
            resp = super()._handle(request)
            if resp.status_code == 404:  # any other write: ok
                method = request.url.path.rsplit("/", 1)[-1]
                return httpx.Response(200, json={"ok": True, "result": {"message_id": 1, "chat": {"id": 0}} if method.startswith("send") else True})
            return resp

    db.merge(ExSetting(key="baked_life", value={"msg": {"chat": BAKED_GROUP, "id": 5}}, updated_at=utcnow()))
    db.commit()
    tg = Fake()
    tg.add_chat(BAKED_GROUP, "BAKED")  # not on the allow-list: only BAKED's own commands are read there
    for text in ("/help", "/help", "/rules", "/price BTC"):
        tg.message(BAKED_GROUP, text, user_id=777)
    await TelegramIngestor(db, TelegramBotClient(TOKEN, "https://api.telegram.test", transport=tg.transport), TelegramRuntime(configured=True)).sync()
    said = [str(b.get("text")) for m, b in tg.calls if m == "sendMessage" and b.get("chat_id") == BAKED_GROUP]
    assert said[0].startswith("💚 <b>BAKED</b>") and said[1].startswith("📜 <b>Group rules</b>") and len(said) == 2  # repeat ignored, /price not read


async def test_gummys_group_answers_his_menu_through_the_listener(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """GUMMY's own group answers /gummy, /help and /rules even when it isn't on the allow-list (2026-12-08); nothing else is read."""
    monkeypatch.setattr(tgtrade, "_bip39", lambda: frozenset({"abandon"}))
    from app.telegram.client import TelegramBotClient
    from app.telegram.ingestion import TelegramIngestor
    from app.telegram.state import TelegramRuntime
    from tests.fakes import TOKEN, FakeTelegram

    class Fake(FakeTelegram):
        def _handle(self, request: httpx.Request) -> httpx.Response:
            resp = super()._handle(request)
            if resp.status_code == 404:
                method = request.url.path.rsplit("/", 1)[-1]
                return httpx.Response(200, json={"ok": True, "result": {"message_id": 1, "chat": {"id": 0}} if method.startswith("send") else True})
            return resp

    gummy_group = -1009998887
    from app.config.settings import get_settings as _gs

    real = _gs()
    monkeypatch.setattr("app.config.settings.get_settings", lambda: real.model_copy(update={"gummy_life_chat": "@thegummyonsolana"}))
    db.merge(ExSetting(key="gummy_life", value={"msg": {"chat": gummy_group, "id": 5}}, updated_at=utcnow()))
    db.commit()
    tg = Fake()
    tg.add_chat(gummy_group, "GUMMY")
    for text in ("/help", "/rules", "/price BTC"):
        tg.message(gummy_group, text, user_id=778)
    await TelegramIngestor(db, TelegramBotClient(TOKEN, "https://api.telegram.test", transport=tg.transport), TelegramRuntime(configured=True)).sync()
    said = [str(b.get("text")) for m, b in tg.calls if m == "sendMessage" and b.get("chat_id") == gummy_group]
    assert len(said) == 2 and "Group rules" in said[1]  # /help and /rules answered, /price not read


def test_market_reply_has_no_trading_call_to_action(db: Session, md: FakeMD) -> None:
    out = gsay(db, TG(), 3016, "/market BTC", msg_id=30)
    assert "BTC" in out and "/open" not in out and "Trade it" not in out
