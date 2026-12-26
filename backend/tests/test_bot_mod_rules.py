"""Group bot moderation fixes (QA 2026-12-08): the link rule on every message (commands, edits, hidden links), private keys
deleted in groups too (EVM hex, Solana base58 and byte array), warnings kept across a restart, honest /unmute wording.
Drives the real TelegramIngestor with the in-memory FakeTelegram (no network). The bot never mutes or bans anyone."""

import json
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.telegram import TelegramSource, TgStrike
from app.telegram import moderation
from app.telegram.client import TelegramBotClient
from app.telegram.ingestion import TelegramIngestor
from app.telegram.parser import parse_update
from app.telegram.state import TelegramRuntime
from app.tradingos.tgtrade import looks_secret
from tests.fakes import TOKEN, FakeTelegram

GROUP = -100111
ADMIN, MEMBER = 501, 777


@pytest.fixture(autouse=True)
def _link_check_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """The owner allowed links and forwards on 2026-12-22 (moderation.LINKS_ALLOWED). These tests keep the link check, switched back
    on, working for the day it's wanted again; tests/test_tg_rules.py checks that members' links and forwards now stay."""
    monkeypatch.setattr(moderation, "LINKS_ALLOWED", False)


class QaTelegram(FakeTelegram):
    """FakeTelegram that answers every write with ok, and records sent texts."""

    def _handle(self, request: httpx.Request) -> httpx.Response:
        resp = super()._handle(request)
        if resp.status_code == 404:
            method = request.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 1, "chat": {"id": 0}} if method.startswith("send") else True})
        return resp

    def sent(self, chat_id: int | None = None) -> list[str]:
        return [str(b.get("text") or b.get("caption") or "") for m, b in self.calls
                if m in ("sendMessage", "sendPhoto", "sendDocument") and (chat_id is None or b.get("chat_id") == chat_id)]

    def methods(self) -> list[str]:
        return [m for m, _ in self.calls]

    def deleted(self, chat_id: int, mid: int) -> bool:
        return ("deleteMessage", {"chat_id": chat_id, "message_id": mid}) in self.calls


@pytest.fixture()
def tg() -> QaTelegram:
    t = QaTelegram()
    t.add_chat(GROUP, "Price Chat Community")
    t.members[(GROUP, ADMIN)] = "administrator"
    return t


@pytest.fixture(autouse=True)
def _fresh() -> None:
    moderation._admins.clear()
    TelegramIngestor._mutes_lifted = True


def _source(db: Session, chat_id: int = GROUP) -> None:
    if db.scalar(select(TelegramSource).where(TelegramSource.chat_id == chat_id)) is None:
        db.add(TelegramSource(chat_id=chat_id, display_name="Community", enabled=True, ingestion_enabled=True))
        db.commit()


def private(tg: FakeTelegram, text: str, user_id: int = MEMBER, **kw: Any) -> int:
    tg.chats[user_id] = {"id": user_id, "type": "private", "first_name": "Mem"}
    return tg.message(user_id, text, user_id=user_id, name="Mem", **kw)


async def sync(db: Session, tg: FakeTelegram) -> None:
    await TelegramIngestor(db, TelegramBotClient(TOKEN, "https://api.telegram.test", transport=tg.transport), TelegramRuntime(configured=True)).sync()


def assert_never_muted(tg: QaTelegram) -> None:
    assert "restrictChatMember" not in tg.methods() and "banChatMember" not in tg.methods()


# ---------------------------------------------------------------- 1. the link rule runs before command handling
async def test_slash_message_with_a_link_is_deleted(db: Session, tg: QaTelegram) -> None:
    _source(db)
    mid = tg.message(GROUP, "/airdrop claim at https://scam.example.com", user_id=MEMBER)
    await sync(db, tg)
    assert tg.deleted(GROUP, mid)
    assert any("was removed for breaking rule 5" in t for t in tg.sent(GROUP))
    assert db.scalar(select(TgStrike.reason).where(TgStrike.user_id == MEMBER)).startswith("link: https://scam.example.com")
    assert_never_muted(tg)


async def test_known_command_with_a_link_is_deleted_and_not_answered(db: Session, tg: QaTelegram) -> None:
    _source(db)
    mid = tg.message(GROUP, "/rules https://scam.example.com", user_id=MEMBER)
    await sync(db, tg)
    assert tg.deleted(GROUP, mid)
    assert not any("Price Chat group rules" in t for t in tg.sent(GROUP))


async def test_slash_message_edited_into_a_link_is_deleted(db: Session, tg: QaTelegram) -> None:
    _source(db)
    mid = tg.message(GROUP, "/gm", user_id=MEMBER)
    tg.message(GROUP, "/gm https://scam.example.com", user_id=MEMBER, edited_of=mid)
    await sync(db, tg)
    assert tg.deleted(GROUP, mid)
    assert_never_muted(tg)


async def test_slash_message_with_a_banned_word_is_deleted(db: Session, tg: QaTelegram) -> None:
    _source(db)
    mid = tg.message(GROUP, "/gm brather", user_id=MEMBER)
    await sync(db, tg)
    assert tg.deleted(GROUP, mid)


async def test_admin_command_with_a_link_still_runs_and_stays(db: Session, tg: QaTelegram) -> None:
    _source(db)
    mid = tg.message(GROUP, "/rules see https://coindesk.com/x", user_id=ADMIN)
    await sync(db, tg)
    assert not tg.deleted(GROUP, mid)
    assert any("Price Chat group rules" in t for t in tg.sent(GROUP))


async def test_admin_warn_with_a_link_in_its_reason_still_warns(db: Session, tg: QaTelegram) -> None:
    _source(db)
    target = tg.message(GROUP, "buy my course", user_id=MEMBER)
    tg.message(GROUP, "/warn 1 spam from https://scam.example.com", user_id=ADMIN,
               extra={"reply_to_message": {"message_id": target, "date": 1, "chat": tg.chats[GROUP], "from": {"id": MEMBER, "is_bot": False, "first_name": "Bob"}}})
    await sync(db, tg)
    assert tg.deleted(GROUP, target)
    assert any("rule 1 (advertising" in t for t in tg.sent(GROUP))
    assert_never_muted(tg)


async def test_command_with_an_allowed_link_is_answered(db: Session, tg: QaTelegram) -> None:
    _source(db)
    mid = tg.message(GROUP, "/rules https://pricechat.live/earn", user_id=MEMBER)
    await sync(db, tg)
    assert not tg.deleted(GROUP, mid)
    assert any("Price Chat group rules" in t for t in tg.sent(GROUP))


async def test_plain_commands_still_answered_and_edited_commands_not_rerun(db: Session, tg: QaTelegram) -> None:
    _source(db)
    mid = tg.message(GROUP, "/rules", user_id=MEMBER)
    await sync(db, tg)
    tg.message(GROUP, "/rules please", user_id=MEMBER, edited_of=mid)
    await sync(db, tg)
    assert len([t for t in tg.sent(GROUP) if "Price Chat group rules" in t]) == 1
    assert "deleteMessage" not in tg.methods()


# ---------------------------------------------------------------- 2. hidden links (text_link entities)
async def test_hidden_text_link_is_deleted(db: Session, tg: QaTelegram) -> None:
    _source(db)
    mid = tg.message(GROUP, "free airdrop, click here", user_id=MEMBER,
                     extra={"entities": [{"type": "text_link", "offset": 14, "length": 10, "url": "https://scam.example.com"}]})
    await sync(db, tg)
    assert tg.deleted(GROUP, mid)
    assert_never_muted(tg)


async def test_hidden_link_in_a_caption_is_deleted(db: Session, tg: QaTelegram) -> None:
    _source(db)
    mid = tg.message(GROUP, "", user_id=MEMBER,
                     extra={"photo": [{"file_id": "x"}], "caption": "look here",
                            "caption_entities": [{"type": "text_link", "offset": 5, "length": 4, "url": "http://scam.example.net/x"}]})
    await sync(db, tg)
    assert tg.deleted(GROUP, mid)


async def test_hidden_link_to_our_own_site_is_allowed(db: Session, tg: QaTelegram) -> None:
    _source(db)
    mid = tg.message(GROUP, "join the battle here", user_id=MEMBER,
                     extra={"entities": [{"type": "text_link", "offset": 16, "length": 4, "url": "https://pricechat.live/predictions"},
                                         {"type": "text_link", "offset": 0, "length": 4, "url": "https://t.me/pricechatupdates"}]})
    await sync(db, tg)
    assert not tg.deleted(GROUP, mid)


async def test_hidden_link_by_an_admin_is_kept(db: Session, tg: QaTelegram) -> None:
    _source(db)
    mid = tg.message(GROUP, "read this", user_id=ADMIN,
                     extra={"entities": [{"type": "text_link", "offset": 0, "length": 4, "url": "https://coindesk.com/x"}]})
    await sync(db, tg)
    assert not tg.deleted(GROUP, mid)


def test_parser_reads_text_link_urls_only() -> None:
    p = parse_update({"update_id": 1, "message": {"message_id": 2, "date": 1_790_000_000, "chat": {"id": GROUP, "type": "supergroup"},
                                                  "from": {"id": MEMBER, "first_name": "M"}, "text": "a b @x",
                                                  "entities": [{"type": "text_link", "offset": 0, "length": 1, "url": "https://x.example.com"},
                                                               {"type": "mention", "offset": 4, "length": 2},
                                                               {"type": "url", "offset": 2, "length": 1}]}})
    assert p.link_urls == ("https://x.example.com",)


# ---------------------------------------------------------------- 3. private keys
HEX = "ab" * 32
SOL_KEY = "4wBqpZM9xaSheZzJSMawUKKwhdpChKbZ5eu5ky4Vigw9NdLhqEoYBf4X9gD8N9kCZRWYQx1Nn6HZCXa8ktGbJQjm"  # 88 base58 chars (made up)
SOL_ADDR = "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU"


async def test_hex_key_in_group_deleted_with_private_warning(db: Session, tg: QaTelegram) -> None:
    _source(db)
    mid = tg.message(GROUP, "here is my private key 0x" + HEX, user_id=MEMBER)
    await sync(db, tg)
    assert tg.deleted(GROUP, mid)
    assert any("looked like a private key" in t for t in tg.sent(MEMBER))
    assert_never_muted(tg)


async def test_hex_key_edited_into_a_group_message_deleted(db: Session, tg: QaTelegram) -> None:
    _source(db)
    mid = tg.message(GROUP, "hello", user_id=MEMBER)
    tg.message(GROUP, "hello " + HEX, user_id=MEMBER, edited_of=mid)
    await sync(db, tg)
    assert tg.deleted(GROUP, mid)


async def test_solana_key_in_private_deleted(db: Session, tg: QaTelegram) -> None:
    mid = private(tg, SOL_KEY)
    await sync(db, tg)
    assert tg.deleted(MEMBER, mid)
    assert any("looked like a private key" in t for t in tg.sent(MEMBER))


async def test_solana_key_in_group_deleted(db: Session, tg: QaTelegram) -> None:
    _source(db)
    mid = tg.message(GROUP, "is this right? " + SOL_KEY, user_id=MEMBER)
    await sync(db, tg)
    assert tg.deleted(GROUP, mid)


async def test_solana_byte_array_key_deleted(db: Session, tg: QaTelegram) -> None:
    _source(db)
    mid = tg.message(GROUP, json.dumps(list(range(10, 74))), user_id=MEMBER)
    await sync(db, tg)
    assert tg.deleted(GROUP, mid)


async def test_explorer_tx_link_by_an_admin_is_kept(db: Session, tg: QaTelegram) -> None:
    _source(db)
    mid = tg.message(GROUP, "done: https://solscan.io/tx/" + SOL_KEY, user_id=ADMIN)
    await sync(db, tg)
    assert not tg.deleted(GROUP, mid)


@pytest.mark.parametrize("text", [
    "0x" + HEX,  # a bare 0x blob: no transaction context
    HEX,  # a bare blob, how wallets export a key
    "my private key 0x" + HEX,
    "tx hash? no, my secret key 0x" + HEX,  # calls itself a key
    SOL_KEY,
    "signature " + SOL_KEY,  # a bare 87-88 base58 string without an explorer link
    SOL_KEY[:87],
    "my phantom key " + SOL_KEY + " is it safe?",
    json.dumps(list(range(10, 74))),
    "[" + ", ".join(["255"] * 64) + "]",
])
def test_keys_are_secret_in_groups(text: str) -> None:
    assert len(SOL_KEY) == 88
    assert looks_secret(text, private=False)


@pytest.mark.parametrize("text", [
    "tx hash 0x" + HEX,
    "transaction 0x" + HEX + " landed",
    "https://etherscan.io/tx/0x" + HEX,
    "https://app.hyperliquid.xyz/explorer/tx/0x" + HEX,
    "https://mempool.space/tx/" + HEX,
    "https://solscan.io/tx/" + SOL_KEY,
    "https://explorer.solana.com/tx/" + SOL_KEY + "?cluster=mainnet",
    "send to " + SOL_ADDR,  # a Solana address is 32-44 base58
    "[" + ", ".join(["256"] * 64) + "]",  # not bytes
    "[1, 2, 3]",
    "gm, BTC to 100k this week",
])
def test_transactions_and_addresses_are_not_secret_in_groups(text: str) -> None:
    assert not looks_secret(text, private=False)


def test_private_chat_hex_is_always_a_key_but_explorer_signatures_are_not() -> None:
    assert looks_secret("tx hash 0x" + HEX, private=True)
    assert not looks_secret("https://solscan.io/tx/" + SOL_KEY, private=True)


# ---------------------------------------------------------------- 4. warnings survive a restart
async def test_warnings_survive_a_restart(db: Session, tg: QaTelegram) -> None:
    _source(db)
    db.add(TgStrike(chat_id=GROUP, user_id=MEMBER, user_name="x", rule=5, reason="link", by="auto", muted_until=None, permanent=False))
    db.commit()
    TelegramIngestor._mutes_lifted = False  # a deploy / restart
    tg.message(GROUP, "hi", user_id=MEMBER)
    await sync(db, tg)
    assert moderation.strikes(db, GROUP, MEMBER) == 1
    assert "restrictChatMember" not in tg.methods()  # nothing active to lift


async def test_an_old_active_mute_is_lifted_but_its_warning_kept(db: Session, tg: QaTelegram) -> None:
    _source(db)
    db.add(TgStrike(chat_id=GROUP, user_id=MEMBER, user_name="x", rule=5, reason="old", by="auto", muted_until=utcnow() + timedelta(hours=5),
                    permanent=False))
    db.commit()
    TelegramIngestor._mutes_lifted = False
    tg.message(GROUP, "hi", user_id=MEMBER)
    await sync(db, tg)
    restr = [b for m, b in tg.calls if m == "restrictChatMember"]
    assert len(restr) == 1 and restr[0]["permissions"]["can_send_messages"] is True  # lifting, never restricting
    assert moderation.strikes(db, GROUP, MEMBER) == 1
    tg.message(GROUP, "hi again", user_id=MEMBER)
    TelegramIngestor._mutes_lifted = False  # another restart: nothing active left, nothing lifted twice
    await sync(db, tg)
    assert len([m for m in tg.methods() if m == "restrictChatMember"]) == 1
    assert moderation.strikes(db, GROUP, MEMBER) == 1


# ---------------------------------------------------------------- 5. honest wording
async def test_unmute_says_the_bot_never_mutes(db: Session, tg: QaTelegram) -> None:
    _source(db)
    db.add(TgStrike(chat_id=GROUP, user_id=MEMBER, user_name="Bob", rule=5, reason="link", by="auto", muted_until=None, permanent=False))
    db.commit()
    reply = {"reply_to_message": {"message_id": 1, "date": 1, "chat": tg.chats[GROUP], "from": {"id": MEMBER, "is_bot": False, "first_name": "Bob"}}}
    tg.message(GROUP, "/unmute", user_id=ADMIN, extra=reply)
    await sync(db, tg)
    texts = tg.sent(GROUP)
    assert not any("can write again" in t for t in texts), texts
    assert any("nothing to lift, the bot never mutes. 1 warning(s) on record" in t for t in texts), texts
    assert moderation.strikes(db, GROUP, MEMBER) == 1
    tg.message(GROUP, "/unmute reset", user_id=ADMIN, extra=reply)
    await sync(db, tg)
    assert any("1 warning(s) cleared" in t for t in tg.sent(GROUP))
    assert moderation.strikes(db, GROUP, MEMBER) == 0
    assert_never_muted(tg)


def test_rights_request_asks_only_for_delete_messages() -> None:
    assert "Delete messages" in moderation.NEEDS_RIGHTS and "Ban" not in moderation.NEEDS_RIGHTS
    assert "Ban users" not in (moderation.__doc__ or "")
