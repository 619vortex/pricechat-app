"""Banned words in the Price Chat Telegram groups (owner, 2026-12-01: "make the telegram bot automatically delete/censor the word brather").
Telegram bots can't edit other people's messages: the message is deleted, never stored, and a warning recorded; never a mute (2026-11-10)."""

import asyncio
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.telegram import TgStrike
from app.telegram import moderation as mod
from tests.test_tg_rules import ADMIN, CHAT, MEMBER, FakeClient


@pytest.fixture(autouse=True)
def _fresh() -> None:
    mod._admins.clear()
    mod._no_rights_logged.clear()


@pytest.mark.parametrize("text", ["brather", "Brather!", "gm BRATHER", "yo brathers", "b r a t h e r", "br@th3r", "b.r.a.t.h.e.r", "brrrather",
                                  "b-r-a-t-h-e-r lol", "brath3rz"])
def test_the_word_is_found_however_it_is_spelled(text: str) -> None:
    assert mod.banned_in(text)


@pytest.mark.parametrize("text", ["brother", "gm brothers", "bra the rally", "rather", "abrather", "brathering", "my brat here", "", None])
def test_ordinary_words_are_left_alone(text: Any) -> None:
    assert mod.banned_in(text) is None


def test_a_member_s_message_is_deleted_with_a_warning_and_no_mute(db: Session) -> None:
    c = FakeClient()
    text = asyncio.run(mod.check_words(db, c, CHAT, MEMBER, "Spammy", 71, "ok brather"))
    assert c.deleted == [71] and c.restricted == []
    assert text and "removed" in text and "muted" not in text.lower()
    s = db.scalar(select(TgStrike))
    assert s.reason == "banned word: brather" and s.by == "auto" and s.muted_until is None and not s.permanent


def test_admins_and_clean_messages_are_never_touched(db: Session) -> None:
    c = FakeClient()
    assert asyncio.run(mod.check_words(db, c, CHAT, ADMIN, "Boss", 72, "brather")) is None
    assert asyncio.run(mod.check_words(db, c, CHAT, MEMBER, "Spammy", 73, "my brother says gm")) is None
    assert c.deleted == [] and db.scalar(select(TgStrike)) is None


def test_when_telegram_doesnt_answer_nothing_happens(db: Session) -> None:
    c = FakeClient(admins_fail=True)
    assert asyncio.run(mod.check_words(db, c, CHAT, MEMBER, "Spammy", 74, "brather")) is None
    assert c.deleted == []


@pytest.mark.asyncio
async def test_end_to_end_the_message_is_deleted_and_never_stored(db: Session, fake_telegram: Any) -> None:
    from app.models.telegram import TelegramMessage
    from app.telegram.ingestion import TelegramIngestor
    from app.telegram.state import TelegramRuntime

    from tests.test_telegram import _client, _source

    _source(db, -100111)
    fake_telegram.members[(-100111, 500)] = "administrator"
    fake_telegram.message(-100111, "gm everyone", user_id=7)
    bad = fake_telegram.message(-100111, "wassup BRATHER", user_id=8, name="Member")
    fake_telegram.message(-100222, "brather in someone else's group", user_id=9)  # not allow-listed: never touched
    await TelegramIngestor(db, _client(fake_telegram), TelegramRuntime(configured=True)).sync()
    texts = set(db.scalars(select(TelegramMessage.text)))
    assert "gm everyone" in texts and not any("brather" in t.lower() for t in texts)
    calls = fake_telegram.calls
    assert ("deleteMessage", {"chat_id": -100111, "message_id": bad}) in calls
    assert not any(m == "restrictChatMember" for m, b in calls)
    assert any(m == "sendMessage" and "was removed" in b.get("text", "") for m, b in calls)
    assert not any(m == "deleteMessage" and b.get("chat_id") == -100222 for m, b in calls)
