"""Growth Center in Telegram: the bot's few, capped messages, and a live check of the bot's permissions.

The bot never writes to anyone privately here. Its nudge and welcome are quiet replies in @thepricechat (no notification sound),
at most NUDGE_PER_HOUR an hour and NUDGE_PER_DAY a day for the whole group, once per person, ever, and each deletes itself after
NUDGE_DELETE_AFTER. Each switch has a dry mode that decides and logs who would get one, and sends nothing.
"""

from __future__ import annotations

import logging
from html import escape
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.growth_center import rules, service
from app.models.growth_center import GcDigest, GcNudge
from app.telegram import destinations

log = logging.getLogger(__name__)


def site(settings: Any) -> str:
    return (getattr(settings, "predictions_site_url", "") or "https://pricechat.live").rstrip("/")


def _name(c: dict[str, Any]) -> str:
    """The first name to greet, or "" when it has no letter or digit (some names are only symbols or invisible characters)."""
    n = (c.get("name") or "").strip()
    return escape(n) if any(ch.isalnum() for ch in n) else ""


def nudge_text(c: dict[str, Any]) -> str:
    name = _name(c)
    xp = int(c.get("pending_predictor_xp") or 0)
    extra = f" Your Predictions calls have also earned <b>{xp} Predictor XP</b>, waiting for your Passport." if xp else ""
    who = f"🥝 {name}, you've" if name else "🥝 You've"
    return (f"{who} been part of Price Chat on {c['active_days']} days in the last two weeks. A free Kiwi Passport turns your "
            f"messages here into XP from now on.{extra}")


def welcome_text(c: dict[str, Any]) -> str:
    name = _name(c)
    hello = f"Welcome to Price Chat, {name}!" if name else "Welcome to Price Chat!"
    return f"👋 {hello} Make today's Bitcoin call, and get a free Kiwi Passport for XP."


def _button(settings: Any, token: str, label: str) -> list[dict[str, str]]:
    return [{"text": label, "url": f"{site(settings)}/api/members/g/{token}"}]


async def admins(client: Any) -> set[int]:
    try:
        return {int((a.get("user") or {}).get("id")) for a in await client.get_chat_administrators(destinations.COMMUNITY)
                if (a.get("user") or {}).get("id")}
    except Exception:  # noqa: BLE001 - can't see the admin list: nobody is nudged this run rather than risk nudging an admin
        return set()


async def run(db: Session, client: Any, settings: Any) -> dict[str, int]:
    """One pass: delete replies that are due, then at most one welcome and one nudge, within the group's limits."""
    now = utcnow()
    out = {"deleted": await delete_due(db, client), "welcomed": 0, "nudged": 0, "dry": 0}
    nudge, welcome = service.sub(settings, "nudge"), service.sub(settings, "welcome")
    if nudge == "off" and welcome == "off":
        return out
    adm = await admins(client)
    if not adm:
        return out
    if welcome != "off":
        for c in service.welcome_candidates(db, now, adm):
            sent = await _send(db, client, settings, "welcome", c, welcome, now, welcome_text(c),
                               [{"text": "🎯 Today's call", "url": f"{site(settings)}/predictions?src=tg-welcome"},
                                _button(settings, "{token}", "🥝 Free Passport")[0]])
            out["welcomed"] += sent == "sent"
            out["dry"] += sent == "dry"
            if sent != "skipped":
                break  # one a run; "full" (the group's limit) stops too
    if nudge != "off":
        for c in service.candidates(db, now, adm):
            sent = await _send(db, client, settings, "passport", c, nudge, now, nudge_text(c), [_button(settings, "{token}", "🥝 Get my free Passport")[0]])
            out["nudged"] += sent == "sent"
            out["dry"] += sent == "dry"
            if sent != "skipped":
                break
    return out


async def _send(db: Session, client: Any, settings: Any, kind: str, c: dict[str, Any], mode: str, now: Any, text: str,
                buttons: list[dict[str, str]]) -> str:
    if mode == "live" and service.room(db, now) <= 0:
        return "full"
    if mode == "dry" and service.logged_dry(db, kind, c["tg_user_id"]):
        return "skipped"  # already in the dry log: not logged again every minute
    row = service.new_nudge(db, kind, c, "dry" if mode == "dry" else "sent", now)
    if mode == "dry":
        db.commit()
        return "dry"
    kb = [[b | {"url": b["url"].replace("{token}", row.token)} for b in buttons]]
    try:
        sent = await client.send_message(c["chat_id"], text, kb, html=True, reply_to=c.get("last_id"), silent=True)
        row.message_id = int(sent.get("message_id") or 0) or None
    except Exception as exc:  # noqa: BLE001 - recorded, never retried for this person (once means once)
        row.status, row.error = "failed", type(exc).__name__
        log.warning("growth center: %s reply not sent (%s)", kind, type(exc).__name__)
    db.commit()
    return row.status


async def delete_due(db: Session, client: Any) -> int:
    now = utcnow()
    n = 0
    for row in db.scalars(select(GcNudge).where(GcNudge.status == "sent", GcNudge.deleted_at.is_(None), GcNudge.message_id.is_not(None),
                                                GcNudge.sent_at <= now - rules.NUDGE_DELETE_AFTER)).all():
        try:
            await client.delete_message(row.chat_id, row.message_id)
        except Exception as exc:  # noqa: BLE001 - already gone, or older than Telegram allows: stop trying
            row.error = (row.error + f" delete: {type(exc).__name__}").strip()
        row.deleted_at = now
        n += 1
    db.commit()
    return n


async def post_digest(db: Session, client: Any, digest: GcDigest, actor: str) -> GcDigest:
    if digest.status == "sent":
        return digest
    from app.tradingos import autodelete  # the main-chat tidy-up must not delete the digest after 5 minutes

    try:
        with autodelete.keep():
            sent = await client.send_message(destinations.COMMUNITY, digest.text, html=True, silent=True)
        digest.message_id, digest.status, digest.sent_at, digest.sent_by = int(sent.get("message_id") or 0) or None, "sent", utcnow(), actor[:64]
    except Exception as exc:  # noqa: BLE001
        digest.status, digest.error = "failed", type(exc).__name__
    db.commit()
    return digest


async def permissions(client: Any) -> list[dict[str, Any]]:
    """What the bot can do in @thepricechat right now, against what the Growth Center needs (rules.PERMISSIONS)."""
    me: dict[str, Any] = {}
    member: dict[str, Any] = {}
    error = ""
    try:
        me = await client.get_me()
        member = await client.get_chat_member(destinations.COMMUNITY, int(me.get("id")))
    except Exception as exc:  # noqa: BLE001
        error = type(exc).__name__
    is_admin = member.get("status") in ("administrator", "creator")
    have = {
        "is_admin": is_admin,
        "can_invite_users": bool(member.get("can_invite_users")) or member.get("status") == "creator",
        "can_read_all_group_messages": bool(me.get("can_read_all_group_messages")) or is_admin,
        "can_delete_messages": bool(member.get("can_delete_messages")) or member.get("status") == "creator",
        "can_pin_messages": bool(member.get("can_pin_messages")) or member.get("status") == "creator",
    }
    return [{"key": k, "name": name, "why": why, "required": req, "granted": have.get(k, False) if not error else None, "error": error}
            for k, name, why, req in rules.PERMISSIONS]
