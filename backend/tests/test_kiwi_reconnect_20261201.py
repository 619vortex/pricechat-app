"""Kiwi Reconnect (owner, 2026-12-01). TEST FIXTURES: made-up members and messages. Time-independent: every function gets `now` from the
test (a fixed date), except the API tests, which build their history relative to the real clock."""

from __future__ import annotations

import asyncio
import random
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.community import reconnect as kr
from app.db.base import utcnow
from app.models.reconnect import KrMemberStatus, KrOptOut, KrTag
from app.models.telegram import TelegramMessage, TelegramSource, TgStrike

NOW = datetime(2026, 6, 10, 8, 30, tzinfo=timezone.utc)  # 12:30 in Dubai: inside the first window (11:00-14:00)
CHAT = -100111
SHADOW = SimpleNamespace(kiwi_reconnect_mode="shadow")
LIVE = SimpleNamespace(kiwi_reconnect_mode="live")


class Bot:
    """A stand-in Telegram client: records every call, sends nothing anywhere."""

    def __init__(self, members: dict[int, str] | None = None) -> None:
        self.members = members or {}
        self.sent: list[dict[str, Any]] = []
        self.answers: list[tuple[str, str, bool]] = []
        self.checked: list[int] = []

    async def get_chat_member(self, chat_id: int, user_id: int) -> dict[str, Any]:
        self.checked.append(user_id)
        return {"status": self.members.get(user_id, "member"), "user": {"id": user_id}}

    async def send_message(self, chat_id: Any, text: str, buttons: Any = None, html: bool = False, reply_to: Any = None, silent: bool = False) -> dict[str, Any]:
        self.sent.append({"chat_id": chat_id, "text": text, "buttons": buttons, "html": html, "reply_to": reply_to})
        return {"message_id": 900 + len(self.sent)}

    async def answer_callback(self, cid: str, text: str, alert: bool = False) -> None:
        self.answers.append((cid, text, alert))


_mid = iter(range(1, 10_000_000))


def _group(db: Session) -> TelegramSource:
    src = TelegramSource(chat_id=CHAT, display_name="Price Chat", username="thepricechat", chat_type="supergroup")
    db.add(src)
    db.flush()
    return src


def _say(db: Session, src: TelegramSource, uid: int, at: datetime, text: str = "gm", name: str = "Member", bot: bool = False,
         reply_to: int | None = None) -> None:
    db.add(TelegramMessage(source_id=src.id, chat_id=CHAT, message_id=next(_mid), author_id=uid, author_name=name, author_is_bot=bot,
                           sent_at=at, text=text, reply_to_message_id=reply_to))


def _history(db: Session, src: TelegramSource, uid: int, n: int, last: datetime, text: str = "gm", name: str = "Member", bot: bool = False) -> None:
    for i in range(n):
        _say(db, src, uid, last - timedelta(days=i), text, name, bot)


def _world(db: Session, now: datetime = NOW) -> TelegramSource:
    src = _group(db)
    _history(db, src, 1, 5, now - timedelta(days=20), "solana looks strong, SOL to 300", "Alice Smith")  # eligible
    _history(db, src, 2, 2, now - timedelta(days=20))  # too few earlier messages
    _history(db, src, 3, 9, now - timedelta(days=3))  # still active
    _history(db, src, 4, 5, now - timedelta(days=30))  # opted out
    _history(db, src, 5, 5, now - timedelta(days=30))  # tagged 30 days ago
    _history(db, src, 6, 5, now - timedelta(days=30))  # left the group
    _history(db, src, 7, 5, now - timedelta(days=30))  # uncleared rule strike
    _history(db, src, 8, 5, now - timedelta(days=30), bot=True)  # a bot
    _history(db, src, 9, 5, now - timedelta(days=200))  # quiet too long: probably gone
    _history(db, src, 10, 5, now - timedelta(days=30))  # an admin
    _history(db, src, -1001, 5, now - timedelta(days=30))  # the group posting as itself
    db.add(KrOptOut(user_id=4, via="command"))
    db.add(KrTag(chat_id=CHAT, user_id=5, slot="x#1", mode="live", status="posted", picked_at=now - timedelta(days=30), detail={}))
    db.add(KrMemberStatus(chat_id=CHAT, user_id=6, status="left", seen_at=now))
    db.add(TgStrike(chat_id=CHAT, user_id=7, reason="rule 5", by="auto"))
    db.add(KrMemberStatus(chat_id=CHAT, user_id=10, status="administrator", seen_at=now))
    db.commit()
    return src


def test_only_quiet_members_who_took_part_and_may_be_tagged_are_eligible(db: Session) -> None:
    _world(db)
    s = kr.settings_row(db)
    assert [c["user_id"] for c in kr.candidates(db, s, NOW, {CHAT})] == [1]
    # a shadow draft is not a real tag: it never blocks a member for 60 days
    db.add(KrTag(chat_id=CHAT, user_id=1, slot="y#1", mode="shadow", status="drafted", picked_at=NOW - timedelta(days=1), detail={}))
    db.commit()
    assert [c["user_id"] for c in kr.candidates(db, s, NOW, {CHAT})] == [1]
    # the cooldown ends after 60 days
    assert 5 in [c["user_id"] for c in kr.candidates(db, s, NOW + timedelta(days=31), {CHAT})]


def test_the_question_follows_their_own_public_messages_and_never_mentions_being_quiet(db: Session) -> None:
    assert kr.interests(["SOL is my bag", "solana season"]) == ("coin", "SOL")
    assert kr.interests(["staking yields are down", "I stake everything"]) == ("topic", "staking")
    assert kr.interests(["gm", "nice"]) == ("general", "")
    src = _world(db)
    q = kr.compose(db, 1, "Alice Smith", {CHAT}, random.Random(1))
    assert q["topic"] == "SOL" and q["kind"] == "coin"
    assert '<a href="tg://user?id=1">Alice</a>' in q["text"] and "/reconnect_off" in q["text"]
    assert "solana looks strong" not in q["text"]  # never quotes them
    _history(db, src, 50, 4, NOW - timedelta(days=20), "<b>hi</b>", "<script>")
    assert "&lt;script&gt;" in kr.compose(db, 50, "<script>", {CHAT}, random.Random(1))["text"]
    bad = re.compile(r"miss(ed)? you|haven'?t (seen|heard)|quiet|inactive|been a while|where (have|did) you|come back|disappear", re.I)
    for kind, items in kr.TEMPLATES.items():
        for key, words in items:
            line = words.format(name="Alice", topic="SOL")
            assert not bad.search(line), key
            assert line.endswith("?") or "?" in line, key
            assert len(line) <= 160, key


def test_the_tag_shows_a_real_first_name_or_the_whole_display_name() -> None:
    assert kr.display_name("Alice Smith") == "Alice"
    assert kr.display_name("SIDDHARTH") == "Siddharth" and kr.display_name("TOM") == "TOM"
    assert kr.display_name("Crypto King") == "Crypto King" and kr.display_name("Ex Trader") == "Ex Trader"
    assert kr.display_name("🅷🅴🅻") == "🅷🅴🅻"  # fancy letters: shown as written
    assert kr.display_name("£&€$") == "£&€$"
    assert kr.display_name("Rex💣") == "Rex💣" and kr.display_name("  ") == "there"
    assert all("better than most" not in w for items in kr.TEMPLATES.values() for _, w in items)  # no flattery a 3-message member can't earn


def test_wording_rotates_over_several_days_and_never_asks_btc_or_btc(db: Session) -> None:
    src = _world(db)
    _history(db, src, 60, 6, NOW - timedelta(days=20), "btc and bitcoin all day", "Bob")
    seen = []
    for i in range(6):
        q = kr.compose(db, 60, "Bob", {CHAT}, random.Random(i))
        assert "BTC or BTC" not in q["text"]
        seen.append(q["template"])
        db.add(KrTag(chat_id=CHAT, user_id=60, slot=f"d{i}#1", mode="shadow", status="drafted", picked_at=NOW, template=q["template"], detail={}))
        db.commit()
    assert len(set(seen)) == 6  # six drafts in a row, six different wordings
    assert sum(len(v) for v in kr.TEMPLATES.values()) >= 24


def test_two_random_slots_a_day_inside_the_windows_kept_for_the_day(db: Session) -> None:
    s = kr.settings_row(db)
    st = kr.plan(db, s, NOW, random.Random(3))
    zone = kr.tz(s)
    local = [datetime.fromisoformat(x).astimezone(zone) for x in st["slots"]]
    assert len(local) == 2 and 11 <= local[0].hour < 14 and 18 <= local[1].hour < 22
    assert kr.plan(db, s, NOW + timedelta(hours=1))["slots"] == st["slots"]  # the same day: the same times
    assert kr.plan(db, s, NOW + timedelta(days=1))["day"] != st["day"]
    with pytest.raises(ValueError):
        kr.parse_windows("14:00-11:00")
    with pytest.raises(ValueError):
        kr.parse_windows("1:00-2:00,3:00-4:00,5:00-6:00")


def _at_slot(db: Session, which: int = 0, after: timedelta = timedelta(minutes=1)) -> datetime:
    s = kr.settings_row(db)
    st = kr.plan(db, s, NOW, random.Random(5))
    db.commit()
    return datetime.fromisoformat(st["slots"][which]) + after


def test_shadow_drafts_one_tag_per_slot_and_posts_nothing(db: Session) -> None:
    _world(db)
    bot = Bot()
    t = _at_slot(db)
    out = asyncio.run(kr.tick(db, SHADOW, bot, t, random.Random(1)))
    assert out["slots"][0]["result"] == "drafted" and out["slots"][0]["user_id"] == 1
    assert bot.sent == []
    asyncio.run(kr.tick(db, SHADOW, bot, t + timedelta(minutes=5), random.Random(1)))  # same slot: nothing new
    tags = list(db.scalars(select(KrTag).where(KrTag.mode == "shadow")))
    assert len(tags) == 1 and tags[0].message_id is None and tags[0].detail["eligible"] == 1


def test_live_posts_one_tag_with_the_opt_out_button_and_skips_who_left(db: Session) -> None:
    src = _world(db)
    _history(db, src, 11, 5, NOW - timedelta(days=25), "eth", "Bob")
    db.commit()
    bot = Bot({11: "left"})  # Bob left without us seeing it: the live check catches it
    t = _at_slot(db)
    out = asyncio.run(kr.tick(db, LIVE, bot, t, random.Random(2)))
    assert out["slots"][0]["result"] == "posted"
    assert len(bot.sent) == 1
    sent = bot.sent[0]
    assert sent["chat_id"] == CHAT and sent["html"] and sent["buttons"] == [[{"text": kr.BUTTON, "callback_data": "kr:off:1"}]]
    tag = db.scalar(select(KrTag).where(KrTag.mode == "live", KrTag.user_id == 1))
    assert tag is not None and tag.message_id == 901
    if 11 in bot.checked:
        assert db.scalar(select(KrMemberStatus.status).where(KrMemberStatus.user_id == 11)) == "left"
    # the second slot: Alice is now in her 60 days, Bob has left: nobody is eligible, nothing posted
    t2 = _at_slot(db, 1)
    bot2 = Bot({11: "left"})
    out2 = asyncio.run(kr.tick(db, LIVE, bot2, t2, random.Random(2)))
    assert out2["slots"][0]["result"] == "none eligible" and bot2.sent == []
    assert db.scalar(select(KrMemberStatus.status).where(KrMemberStatus.user_id == 11)) == "left"


def test_a_missed_slot_is_skipped_never_posted_late_and_pause_stops_it(db: Session) -> None:
    _world(db)
    bot = Bot()
    out = asyncio.run(kr.tick(db, LIVE, bot, _at_slot(db, 0, timedelta(hours=3)), random.Random(1)))
    assert out["slots"] == [] and bot.sent == []
    assert "missed" in kr.settings_row(db).state["done"].values()
    s = kr.settings_row(db)
    s.paused = True
    db.commit()
    assert asyncio.run(kr.tick(db, LIVE, bot, _at_slot(db, 1), random.Random(1)))["paused"] is True and bot.sent == []
    assert asyncio.run(kr.tick(db, SimpleNamespace(kiwi_reconnect_mode="off"), bot, NOW)) == {"mode": "off"}


def test_replies_and_returns_are_tracked_for_seven_days(db: Session) -> None:
    src = _world(db)
    bot = Bot()
    t = _at_slot(db)
    asyncio.run(kr.tick(db, LIVE, bot, t, random.Random(1)))
    tag = db.scalar(select(KrTag).where(KrTag.mode == "live", KrTag.user_id == 1))
    _say(db, src, 1, t + timedelta(minutes=30), "still holding SOL", reply_to=tag.message_id)
    db.commit()
    kr.evaluate(db, kr.settings_row(db), t + timedelta(hours=1))
    assert tag.replied_to_tag and tag.messages_7d == 1 and not tag.returned and tag.settled_at is None
    _say(db, src, 1, t + timedelta(days=2), "gm")
    _say(db, src, 1, t + timedelta(days=3), "gm")
    _say(db, src, 1, t + timedelta(days=9), "gm")  # after the 7 days: not counted
    db.commit()
    kr.evaluate(db, kr.settings_row(db), t + timedelta(days=8))
    assert tag.messages_7d == 3 and tag.returned and tag.settled_at is not None
    st = kr.stats(db, t + timedelta(days=8))
    # the fixture's older tag of member 5 got no answer: 1 of 2
    assert st["live"]["returned"] == 1 and st["live"]["reply_rate"] == 50.0 and st["live"]["replied_to_tag"] == 1 and st["live"]["settled"] == 2


def test_opting_out_by_button_only_for_the_person_tagged_and_by_command(db: Session) -> None:
    _world(db)
    bot = Bot()
    asyncio.run(kr.handle_callback(db, bot, {"id": "c1", "data": "kr:off:1", "from": {"id": 99, "first_name": "Eve"}}))
    assert bot.answers[-1][2] is True and db.scalar(select(KrOptOut).where(KrOptOut.user_id == 1)) is None
    asyncio.run(kr.handle_callback(db, bot, {"id": "c2", "data": "kr:off:1", "from": {"id": 1, "first_name": "Alice"}}))
    assert db.scalar(select(KrOptOut.active).where(KrOptOut.user_id == 1)) is True
    assert kr.candidates(db, kr.settings_row(db), NOW, {CHAT}) == []
    assert kr.is_ours("/reconnect_on@CryptoPriceChatBot") and not kr.is_ours("/price btc")
    asyncio.run(kr.handle_command(db, bot, CHAT, 1, "/reconnect_on", True, 55, "Alice"))
    assert db.scalar(select(KrOptOut.active).where(KrOptOut.user_id == 1)) is False and bot.sent[-1]["reply_to"] == 55
    asyncio.run(kr.handle_command(db, bot, 1, 1, "/reconnect_off", False, 56, "Alice"))
    assert db.scalar(select(KrOptOut.active).where(KrOptOut.user_id == 1)) is True and bot.sent[-1]["reply_to"] is None


def test_membership_updates_remember_who_left(db: Session) -> None:
    upd = {"chat_member": {"chat": {"id": CHAT}, "new_chat_member": {"status": "kicked", "user": {"id": 42}}}}
    assert kr.on_member_update(db, upd, {CHAT}, NOW)
    assert not kr.on_member_update(db, {"chat_member": {"chat": {"id": -5}, "new_chat_member": {"status": "left", "user": {"id": 43}}}}, {CHAT}, NOW)
    db.commit()
    assert db.scalar(select(KrMemberStatus.status).where(KrMemberStatus.user_id == 42)) == "kicked"


def test_admin_api_settings_optout_and_preview(client: TestClient, db: Session) -> None:
    _world(db, utcnow())
    body = client.get("/api/reconnect").json()
    assert body["mode"] == "off" and body["settings"]["cooldown_days"] == 60 and "live" in body["stats"]
    assert client.put("/api/reconnect/settings", json={"cooldown_days": 30}).status_code == 422  # never below 60
    assert client.put("/api/reconnect/settings", json={"windows": "nonsense"}).status_code == 422
    r = client.put("/api/reconnect/settings", json={"windows": "10:00-12:00", "paused": True})
    assert r.status_code == 200 and r.json()["settings"]["paused"] is True
    p = client.get("/api/reconnect/preview").json()
    assert p["eligible"] == 1 and p["sample"][0]["user_id"] == 1 and "tg://user?id=1" in p["sample"][0]["text"]
    assert client.post("/api/reconnect/optout", json={"user_id": 1}).status_code == 200
    assert client.get("/api/reconnect/preview").json()["eligible"] == 0
    assert client.get("/api/reconnect").json()["optouts"][0]["via"] == "admin"


@pytest.mark.asyncio
async def test_through_the_bot_loop_command_button_and_leaving_are_handled(db: Session, fake_telegram: Any) -> None:
    from app.telegram.ingestion import TelegramIngestor
    from app.telegram.state import TelegramRuntime

    from tests.test_telegram import _client

    src = TelegramSource(chat_id=CHAT, display_name="Price Chat", username="thepricechat", chat_type="supergroup")
    db.add(src)
    db.commit()
    fake_telegram.message(CHAT, "/reconnect_off", user_id=21, name="Dan")
    fake_telegram.raw({"callback_query": {"id": "cb1", "data": "kr:off:22", "from": {"id": 22, "first_name": "Eva"},
                                          "message": {"message_id": 5, "chat": {"id": CHAT, "type": "supergroup"}}}})
    fake_telegram.raw({"chat_member": {"chat": {"id": CHAT, "type": "supergroup"}, "from": {"id": 23}, "date": 1_790_000_000,
                                       "old_chat_member": {"status": "member", "user": {"id": 23}},
                                       "new_chat_member": {"status": "left", "user": {"id": 23}}}})
    await TelegramIngestor(db, _client(fake_telegram), TelegramRuntime(configured=True)).sync()
    assert set(db.scalars(select(KrOptOut.user_id).where(KrOptOut.active.is_(True)))) == {21, 22}
    assert db.scalar(select(KrMemberStatus.status).where(KrMemberStatus.user_id == 23)) == "left"
    assert any(m == "sendMessage" and "won't tag you" in b.get("text", "") for m, b in fake_telegram.calls)
    assert any(m == "answerCallbackQuery" and b["callback_query_id"] == "cb1" for m, b in fake_telegram.calls)
    assert db.scalar(select(TelegramMessage).where(TelegramMessage.text == "/reconnect_off")) is None  # a command is never stored
