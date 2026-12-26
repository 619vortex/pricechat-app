"""Group captcha (owner, 2026-12-26): tap to stay; no tap in time and you're removed, never banned, so you can rejoin."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.community import captcha
from app.db.base import utcnow
from app.models.captcha import GroupCaptcha

CHAT, USER, OTHER = -100500, 4242, 9999
ON = SimpleNamespace(community_captcha="on", community_captcha_seconds=180, predictions_group="@thepricechat")


class Client:
    def __init__(self, updates: list[list[dict]] | None = None) -> None:
        self.calls: list[tuple] = []
        self.batches = list(updates or [])

    async def restrict_member(self, chat_id: Any, user_id: int, until: int, can_send: bool) -> None:
        self.calls.append(("restrict", user_id, can_send))

    async def send_message(self, chat_id: Any, text: str, buttons: Any = None, **kw: Any) -> dict:
        self.calls.append(("send", text, buttons))
        return {"message_id": 700}

    async def delete_message(self, chat_id: Any, message_id: int) -> None:
        self.calls.append(("delete", message_id))

    async def remove_member(self, chat_id: Any, user_id: int) -> None:
        self.calls.append(("remove", user_id))  # the client bans, then unbans at once

    async def answer_callback(self, cid: str, text: str, alert: bool = False, url: str | None = None) -> None:
        self.calls.append(("answer", text))

    async def get_updates(self, offset: Any, timeout: int = 0, limit: int = 100) -> list[dict]:
        return self.batches.pop(0) if self.batches else []

    def __getattr__(self, name: str) -> Any:  # every other bot call in the sync pass: a harmless no-op
        async def noop(*a: Any, **k: Any) -> Any:
            return {} if name.startswith("send") else []
        return noop


def join_update(uid: int = 1, status_old: str = "left", is_bot: bool = False) -> dict:
    return {"update_id": uid, "chat_member": {"chat": {"id": CHAT, "username": "thepricechat", "type": "supergroup"},
            "from": {"id": USER}, "date": 0, "old_chat_member": {"status": status_old, "user": {"id": USER, "is_bot": is_bot, "first_name": "Ann"}},
            "new_chat_member": {"status": "member", "user": {"id": USER, "is_bot": is_bot, "first_name": "Ann"}}}}


def tap(presser: int, uid: int = 2) -> dict:
    return {"update_id": uid, "callback_query": {"id": "cb1", "from": {"id": presser}, "data": f"cap:{USER}",
                                                 "message": {"message_id": 700, "chat": {"id": CHAT}}}}


def test_only_real_joiners_of_the_community_are_asked() -> None:
    assert captcha.joiners(join_update(), "thepricechat") == [(CHAT, USER, "Ann", None)]
    assert captcha.joiners(join_update(is_bot=True), "thepricechat") == []
    assert captcha.joiners(join_update(status_old="restricted"), "thepricechat") == []  # already inside (e.g. unmuted)
    assert captcha.joiners(join_update(), "othergroup") == []
    msg = {"message": {"message_id": 55, "chat": {"id": CHAT, "username": "ThePriceChat"},
                       "new_chat_members": [{"id": USER, "first_name": "Ann"}, {"id": 7, "is_bot": True}]}}
    assert captcha.joiners(msg, "thepricechat") == [(CHAT, USER, "Ann", 55)]


def test_a_joiner_is_muted_asked_once_and_tapping_lets_them_in(db: Session) -> None:
    c = Client()
    asyncio.run(captcha.on_joins(db, c, ON, [(CHAT, USER, "Ann", None), (CHAT, USER, "Ann", 55)]))  # seen twice: asked once
    assert c.calls[0] == ("restrict", USER, False)
    sends = [x for x in c.calls if x[0] == "send"]
    assert len(sends) == 1 and "Tap the button" in sends[0][1] and sends[0][2][0][0]["callback_data"] == f"cap:{USER}"
    row = db.scalar(select(GroupCaptcha))
    assert row.message_id == 700 and row.join_message_id == 55

    c.calls.clear()
    asyncio.run(captcha.handle_callback(db, c, tap(OTHER)["callback_query"]))  # someone else can't pass for them
    assert c.calls == [("answer", "This button is for the new member.")] and db.scalar(select(GroupCaptcha)) is not None
    asyncio.run(captcha.handle_callback(db, c, tap(USER)["callback_query"]))
    assert ("restrict", USER, True) in c.calls and ("delete", 700) in c.calls
    assert db.scalar(select(GroupCaptcha)) is None
    asyncio.run(captcha.expire(db, c))
    assert not [x for x in c.calls if x[0] == "remove"]


def test_no_tap_in_time_removes_them_without_a_ban(db: Session) -> None:
    c = Client()
    asyncio.run(captcha.on_joins(db, c, ON, [(CHAT, USER, "Ann", 55)]))
    asyncio.run(captcha.expire(db, c))
    assert not [x for x in c.calls if x[0] == "remove"]  # still has time
    row = db.scalar(select(GroupCaptcha))
    row.deadline = utcnow() - timedelta(seconds=1)
    db.commit()
    asyncio.run(captcha.expire(db, c))
    assert ("remove", USER) in c.calls and ("delete", 700) in c.calls and ("delete", 55) in c.calls
    assert db.scalar(select(GroupCaptcha)) is None
    # they come back: asked again from the start
    asyncio.run(captcha.on_joins(db, c, ON, [(CHAT, USER, "Ann", None)]))
    assert db.scalar(select(GroupCaptcha)) is not None


def test_remove_member_bans_and_unbans_at_once() -> None:
    from app.telegram.client import TelegramBotClient

    seen: list[tuple] = []

    async def call(self: Any, method: str, params: dict | None = None, **k: Any) -> Any:
        seen.append((method, params))
        return True

    orig = TelegramBotClient._call
    TelegramBotClient._call = call  # type: ignore[method-assign]
    try:
        asyncio.run(TelegramBotClient.remove_member(SimpleNamespace(_call=lambda m, p=None, **k: call(None, m, p)), CHAT, USER))  # type: ignore[arg-type]
    finally:
        TelegramBotClient._call = orig  # type: ignore[method-assign]
    assert [m for m, _ in seen] == ["banChatMember", "unbanChatMember"] and seen[1][1]["only_if_banned"] is True


def test_the_bot_loop_mutes_a_joiner_and_a_tap_lets_them_in(db: Session, monkeypatch: Any) -> None:
    """End to end through the sync pass (the call site), not just the module."""
    from app.config import settings as S
    from app.models.telegram import TelegramBotState
    from app.telegram.ingestion import TelegramIngestor
    from app.telegram.state import TelegramRuntime

    real = S.get_settings()
    monkeypatch.setattr(S, "get_settings", lambda: real.model_copy(update={"community_captcha": "on", "predictions_group": "@thepricechat"}))
    db.add(TelegramBotState(id=1, bot_id=1, bot_username="cryptopricechatbot"))
    db.commit()
    c = Client([[join_update(10)]])
    asyncio.run(TelegramIngestor(db, c, TelegramRuntime()).sync())  # type: ignore[arg-type]
    assert ("restrict", USER, False) in c.calls and db.scalar(select(GroupCaptcha)) is not None
    c = Client([[tap(USER, 11)]])
    asyncio.run(TelegramIngestor(db, c, TelegramRuntime()).sync())  # type: ignore[arg-type]
    assert ("restrict", USER, True) in c.calls and db.scalar(select(GroupCaptcha)) is None


def test_off_leaves_joins_alone(db: Session) -> None:
    assert captcha.enabled(ON) and not captcha.enabled(SimpleNamespace(community_captcha="off"))


def test_underattack_removes_every_joiner_until_sent_again(db: Session) -> None:
    c = Client()
    asyncio.run(captcha.on_joins(db, c, ON, [(CHAT, USER, "Ann", None)]))  # joined just before the attack, hasn't tapped
    msg = asyncio.run(captcha.toggle_lock(db, c, CHAT, 1))
    assert "ON" in msg and ("remove", USER) in c.calls and db.scalar(select(GroupCaptcha)) is None
    c.calls.clear()
    asyncio.run(captcha.on_joins(db, c, ON, [(CHAT, OTHER, "Bot", 56)]))
    assert c.calls == [("remove", OTHER), ("delete", 56)] and db.scalar(select(GroupCaptcha)) is None
    assert "OFF" in asyncio.run(captcha.toggle_lock(db, c, CHAT, 1))
    c.calls.clear()
    asyncio.run(captcha.on_joins(db, c, ON, [(CHAT, OTHER, "Bob", None)]))
    assert ("restrict", OTHER, False) in c.calls  # open again: back to the captcha


def test_only_admins_can_send_underattack(db: Session) -> None:
    from app.telegram import moderation as mod

    class Admins(Client):
        async def get_chat_administrators(self, chat_id: Any) -> list[dict]:
            return [{"user": {"id": 1}}]

    mod._admins.clear()
    c = Admins()
    assert \
        "Only group admins" in asyncio.run(mod.command(db, c, CHAT, 5, False, "/underattack", [], None, None, None, 9))
    assert not captcha.locked(db, CHAT)
    assert "ON" in asyncio.run(mod.command(db, c, CHAT, 1, False, "/underattack", [], None, None, None, 9))
    assert captcha.locked(db, CHAT)


def test_kickcyrillic_removes_recent_cyrillic_joiners_only(db: Session) -> None:
    from app.models.workers import WkJoin
    from app.telegram import moderation as mod

    class Admins(Client):
        async def get_chat_administrators(self, chat_id: Any) -> list[dict]:
            return [{"user": {"id": 1}}, {"user": {"id": 103}}]

    now = utcnow()
    for i, (uid, name, uname, ago, bot) in enumerate([(101, "Дмитрий", None, 1, False), (102, "Ann", "иван_spam", 2, False),
                                                       (103, "Админ", None, 1, False), (104, "John", "john", 1, False),
                                                       (105, "Сергей", None, 30, False), (106, "Бот", None, 1, True)]):
        db.add(WkJoin(event_key=f"k{i}", chat_id=CHAT, tg_user_id=uid, first_name=name, username=uname, is_bot=bot,
                      joined_at=now - timedelta(hours=ago)))
    db.commit()
    mod._admins.clear()
    c = Admins()
    reply = asyncio.run(mod.command(db, c, CHAT, 1, False, "/kickcyrillic", [], None, None, None, 9))
    assert sorted(x[1] for x in c.calls if x[0] == "remove") == [101, 102] and "Removed 2" in reply
    assert "Only group admins" in asyncio.run(mod.command(db, c, CHAT, 5, False, "/kickcyrillic", [], None, None, None, 9))


def test_kickjoined_removes_every_recent_joiner_but_admins_and_bots(db: Session) -> None:
    from app.models.workers import WkJoin
    from app.telegram import moderation as mod

    class Admins(Client):
        async def get_chat_administrators(self, chat_id: Any) -> list[dict]:
            return [{"user": {"id": 1}}, {"user": {"id": 103}}]

    now = utcnow()
    for i, (uid, ago, bot) in enumerate([(101, 1, False), (102, 2, False), (103, 1, False), (105, 30, False), (106, 1, True)]):
        db.add(WkJoin(event_key=f"j{i}", chat_id=CHAT, tg_user_id=uid, first_name="John", is_bot=bot, joined_at=now - timedelta(hours=ago)))
    db.commit()
    mod._admins.clear()
    c = Admins()
    reply = asyncio.run(mod.command(db, c, CHAT, 1, False, "/kickjoined", ["6"], None, None, None, 9))
    assert sorted(x[1] for x in c.calls if x[0] == "remove") == [101, 102] and reply.startswith("Removed 2 accounts.")


def test_captcha_command_turns_the_check_off_and_on(db: Session) -> None:
    """Owner, 2026-12-26: "make that /captcha turns it on/off". Off: joiners aren't asked and anyone waiting is let in."""
    from app.telegram import moderation as mod

    class Admins(Client):
        async def get_chat_administrators(self, chat_id: Any) -> list[dict]:
            return [{"user": {"id": 1}}]

    mod._admins.clear()
    c = Admins()
    asyncio.run(captcha.on_joins(db, c, ON, [(CHAT, USER, "Ann", None)]))  # waiting on the button
    assert "Only group admins" in asyncio.run(mod.command(db, c, CHAT, 5, False, "/captcha", [], None, None, None, 9))
    assert not captcha.paused(db, CHAT)
    c.calls.clear()
    assert "OFF" in asyncio.run(mod.command(db, c, CHAT, 1, False, "/captcha", [], None, None, None, 9))
    assert ("restrict", USER, True) in c.calls and ("delete", 700) in c.calls and db.scalar(select(GroupCaptcha)) is None
    c.calls.clear()
    asyncio.run(captcha.on_joins(db, c, ON, [(CHAT, OTHER, "Bob", None)]))
    assert c.calls == []  # not muted, not asked
    asyncio.run(captcha.toggle_lock(db, c, CHAT, 1))
    asyncio.run(captcha.on_joins(db, c, ON, [(CHAT, OTHER, "Bot", 56)]))
    assert ("remove", OTHER) in c.calls  # /underattack still keeps everyone out with the captcha off
    asyncio.run(captcha.toggle_lock(db, c, CHAT, 1))
    assert "ON" in asyncio.run(mod.command(db, c, CHAT, 1, False, "/captcha", [], None, None, None, 9))
    c.calls.clear()
    asyncio.run(captcha.on_joins(db, c, ON, [(CHAT, OTHER, "Bob", None)]))
    assert ("restrict", OTHER, False) in c.calls
