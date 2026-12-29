"""Group captcha (owner, 2026-12-26): "a simple group captcha, you simply click it to join; if not it kicks you, but automatically
removes you from being banned so you can rejoin".

  1. Someone joins the community group (a chat_member update, or Telegram's join message): the bot mutes them and posts one
     message with a single button, "I'm human".
  2. They tap it in time: the mute is lifted and the message is deleted.
  3. They don't: they are removed (ban, then unban at once: a removal, not a ban) and can join again whenever they like.

Bots, admins and people already in the group are never asked. Only the person named on the button can press it.
"""

from __future__ import annotations

import html
import re
import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.captcha import GroupCaptcha, GroupCaptchaOff, GroupLock

log = logging.getLogger(__name__)
PREFIX = "cap:"
OUT = ("left", "kicked")


def enabled(settings: Any) -> bool:
    return str(getattr(settings, "community_captcha", "off") or "off").lower() == "on"


def group_username(settings: Any) -> str:
    from app.telegram import destinations

    return str(getattr(settings, "predictions_group", "") or destinations.COMMUNITY).lstrip("@").lower()


def joiners(update: object, group: str) -> list[tuple[int, int, str, int | None]]:
    """(chat id, user id, first name, join message id) of each person (not a bot) who just joined `group`."""
    if not group or not isinstance(update, dict):
        return []
    cm = update.get("chat_member")
    if isinstance(cm, dict):
        chat = cm.get("chat") or {}
        new, old = cm.get("new_chat_member") or {}, cm.get("old_chat_member") or {}
        u = new.get("user") or {}
        if ((chat.get("username") or "").lower() == group and new.get("status") == "member" and old.get("status") in OUT
                and u.get("id") and not u.get("is_bot")):
            return [(int(chat["id"]), int(u["id"]), str(u.get("first_name") or u.get("username") or "there")[:40], None)]
        return []
    msg = update.get("message") or {}
    chat = msg.get("chat") or {}
    if (chat.get("username") or "").lower() != group or not msg.get("new_chat_members"):
        return []
    return [(int(chat["id"]), int(u["id"]), str(u.get("first_name") or u.get("username") or "there")[:40], msg.get("message_id"))
            for u in msg["new_chat_members"] if u.get("id") and not u.get("is_bot")]


def text(name: str, seconds: int) -> str:
    mins = max(1, round(seconds / 60))
    return (f"👋 Welcome, {html.escape(name)}!\n\nTap the button below within {mins} minute{'s' if mins != 1 else ''} to show you're "
            f"human and start chatting.")


def locked(db: Session, chat_id: int) -> bool:
    return db.get(GroupLock, chat_id) is not None


def paused(db: Session, chat_id: int) -> bool:
    return db.get(GroupCaptchaOff, chat_id) is not None


async def toggle_captcha(db: Session, client: Any, chat_id: int, by_user: int | None) -> str:
    """/captcha: off -> new joiners are not asked (anyone still on the captcha is let in); again -> on."""
    row = db.get(GroupCaptchaOff, chat_id)
    if row is not None:
        db.delete(row)
        db.commit()
        return "✅ Captcha ON. New members must tap \"I'm human\" to stay."
    db.add(GroupCaptchaOff(chat_id=chat_id, by_user=by_user, since=utcnow()))
    db.commit()
    for p in list(db.scalars(select(GroupCaptcha).where(GroupCaptcha.chat_id == chat_id))):
        await _release(db, client, p)
    return "⏸ Captcha OFF. New members join without the check. Send /captcha again to turn it on."


async def toggle_lock(db: Session, client: Any, chat_id: int, by_user: int | None) -> str:
    """/underattack: on -> every new joiner is removed at once (and anyone still on the captcha now); again -> open as before."""
    row = db.get(GroupLock, chat_id)
    if row is not None:
        db.delete(row)
        db.commit()
        return "✅ Under attack mode OFF. New members can join again (they still get the captcha)."
    db.add(GroupLock(chat_id=chat_id, by_user=by_user, since=utcnow()))
    db.commit()
    for p in list(db.scalars(select(GroupCaptcha).where(GroupCaptcha.chat_id == chat_id))):
        p.deadline = utcnow()  # whoever joined and hasn't tapped yet is removed now
    db.commit()
    await expire(db, client, limit=500)
    return "🚨 Under attack mode ON. Nobody can join: new members are removed at once. Send /underattack again to open the group."


CYRILLIC = re.compile(r"[\u0400-\u04FF\u0500-\u052F]")


async def kick_cyrillic(db: Session, client: Any, chat_id: int, hours: float, everyone: bool = False) -> str:
    """/kickcyrillic [hours] (owner, 2026-12-26, during a raid): everyone who joined this group in the last `hours` (default 12)
    with Cyrillic letters in their name or username is removed (ban + unban: they can join again). Admins and bots never."""
    from app.models.workers import WkJoin
    from app.telegram import moderation

    since = utcnow() - timedelta(hours=hours)
    rows = db.scalars(select(WkJoin).where(WkJoin.chat_id == chat_id, WkJoin.joined_at >= since, WkJoin.is_bot.is_(False)))
    rows = list(rows)
    seen = {r.tg_user_id for r in rows}
    users = seen if everyone else {r.tg_user_id for r in rows if CYRILLIC.search(f"{r.first_name or ''} {r.username or ''}")}
    removed = 0
    for uid in sorted(users):
        try:
            if await moderation.is_admin(client, chat_id, uid):
                continue
            await client.remove_member(chat_id, uid)
            removed += 1
        except Exception as exc:  # noqa: BLE001 - already gone, or Telegram refused: the rest still go
            log.info("kickcyrillic: %s not removed (%s)", uid, type(exc).__name__)
    which = "" if everyone else " with Cyrillic names"
    return (f"Removed {removed} account{'s' if removed != 1 else ''}{which}. {len(seen)} joined in the last {hours:g} hours"
            f" (as the bot saw them). They can join again; /underattack keeps new ones out.")


async def on_joins(db: Session, client: Any, settings: Any, items: list[tuple[int, int, str, int | None]]) -> int:
    """Mute each new person and post their button. A person seen twice (join message + chat_member) is asked once.
    Under attack (/underattack): they are removed at once instead, and their join line deleted."""
    seconds, asked = int(getattr(settings, "community_captcha_seconds", 180) or 180), 0
    for chat_id, user_id, name, join_msg in items:
        if locked(db, chat_id):
            try:
                await client.remove_member(chat_id, user_id)
            except Exception as exc:  # noqa: BLE001
                log.warning("captcha: under attack, not removed (%s)", type(exc).__name__)
            await _delete(client, chat_id, join_msg)
            continue
        if paused(db, chat_id):
            _welcome(db, chat_id, name)  # no captcha right now: welcomed on join
            continue
        row = db.scalar(select(GroupCaptcha).where(GroupCaptcha.chat_id == chat_id, GroupCaptcha.user_id == user_id))
        if row is not None:
            if join_msg and not row.join_message_id:
                row.join_message_id = join_msg
                db.commit()
            continue
        try:
            await client.restrict_member(chat_id, user_id, 0, False)
        except Exception as exc:  # noqa: BLE001 - e.g. an admin, or the bot lacks the right: they are not asked
            log.info("captcha: not muted (%s)", type(exc).__name__)
            continue
        row = GroupCaptcha(chat_id=chat_id, user_id=user_id, name=name[:64], join_message_id=join_msg,
                           deadline=utcnow() + timedelta(seconds=seconds))
        db.add(row)
        db.commit()
        try:
            sent = await client.send_message(chat_id, text(name, seconds), [[{"text": "✅ I'm human", "callback_data": f"{PREFIX}{user_id}"}]],
                                             html=True, silent=True)
            row.message_id = int((sent or {}).get("message_id") or 0) or None
            db.commit()
        except Exception as exc:  # noqa: BLE001 - no button means nobody can pass: let them in rather than kick them
            db.rollback()
            log.warning("captcha: button not posted (%s); letting them in", type(exc).__name__)
            await _release(db, client, row)
            continue
        asked += 1
    return asked


async def _delete(client: Any, chat_id: int, message_id: int | None) -> None:
    if message_id:
        try:
            await client.delete_message(chat_id, message_id)
        except Exception:  # noqa: BLE001 - already gone, or too old
            pass


def _welcome(db: Session, chat_id: int, name: str) -> None:
    """The partners welcome (app/partners/welcome.py, PARTNERS_WELCOME_MODE): queued here, sent batched by the sync pass."""
    try:
        from app.partners import welcome

        welcome.queue(db, chat_id, name)
    except Exception as exc:  # noqa: BLE001 - a welcome never gets in the way of the captcha
        db.rollback()
        log.info("captcha: welcome not queued (%s)", type(exc).__name__)


async def _release(db: Session, client: Any, row: GroupCaptcha) -> bool:
    try:
        await client.restrict_member(row.chat_id, row.user_id, 0, True)
    except Exception as exc:  # noqa: BLE001
        log.warning("captcha: mute not lifted (%s)", type(exc).__name__)
        return False
    await _delete(client, row.chat_id, row.message_id)
    db.delete(row)
    db.commit()
    return True


async def handle_callback(db: Session, client: Any, cq: dict) -> None:
    data, presser = str(cq.get("data") or ""), int((cq.get("from") or {}).get("id") or 0)
    try:
        user_id = int(data[len(PREFIX):])
    except ValueError:
        await client.answer_callback(cq["id"], "")
        return
    if presser != user_id:
        await client.answer_callback(cq["id"], "This button is for the new member.")
        return
    chat_id = int(((cq.get("message") or {}).get("chat") or {}).get("id") or 0)
    row = db.scalar(select(GroupCaptcha).where(GroupCaptcha.chat_id == chat_id, GroupCaptcha.user_id == user_id))
    if row is None:  # already through (a double tap), or the row is gone: just make sure they can talk
        try:
            await client.restrict_member(chat_id, user_id, 0, True)
        except Exception:  # noqa: BLE001
            pass
        await client.answer_callback(cq["id"], "You're in. Welcome!")
        return
    chat, name = row.chat_id, row.name
    if await _release(db, client, row):
        _welcome(db, chat, name)  # passed the captcha: welcomed
    await client.answer_callback(cq["id"], "You're in. Welcome!")


async def expire(db: Session, client: Any, limit: int = 20) -> int:
    """Everyone whose time ran out: removed from the group (ban + immediate unban, so they can rejoin)."""
    rows = list(db.scalars(select(GroupCaptcha).where(GroupCaptcha.deadline <= utcnow()).order_by(GroupCaptcha.deadline).limit(limit)))
    for row in rows:
        try:
            await client.remove_member(row.chat_id, row.user_id)
        except Exception as exc:  # noqa: BLE001 - tried again on the next pass; after an hour the row is dropped
            log.warning("captcha: not removed (%s)", type(exc).__name__)
            if utcnow() - row.deadline < timedelta(hours=1):
                continue
        await _delete(client, row.chat_id, row.message_id)
        await _delete(client, row.chat_id, row.join_message_id)
        db.delete(row)
        db.commit()
    return len(rows)
