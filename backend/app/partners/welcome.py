"""The welcome for new members of the community group (owner, 2026-12-27): who we are, the free tools, and how to support us.

Sent after someone passes the captcha (app/community/captcha.py), or on join while the captcha is off or paused. One welcome per
gap_seconds at most (default 60): if several people join within that time, one message welcomes "our new members" and names none.
Every welcome is deleted again after delete_after_min (default 30) so the chat doesn't fill up with them. The text is editable in
Admin › Partners ({name} is replaced by the new member's first name, or "everyone" for a batch).

PARTNERS_WELCOME_MODE: off nothing; preview the owner's private chat (not deleted); live the group the member joined.
Called from the Telegram sync pass (queue() on each pass/join, flush() once per pass); never raises into it.
"""

from __future__ import annotations

import html
import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.partners import registry

log = logging.getLogger(__name__)
QUEUE = "partners.welcome_q"
MAX_QUEUE = 50

DEFAULT_TEXT = (
    "👋 <b>Welcome to Price Chat, {name}!</b>\n"
    "A free community for crypto prices, news and ideas. Try /price, /chart and /ta right here, play today's /predict, and follow "
    "our news channel. Your free Price Chat Passport is at pricechat.live.\n\n"
    "💚 We're independently funded and have never charged members. If you'd like to support us, use our partner links when you "
    "need them: {links}\n"
    "<i>Affiliate links: we earn a commission at no extra cost to you.</i>")


def _links(db: Session) -> str:
    from app.partners.promo import NAMES

    parts = []
    for key, (slug, label) in NAMES.items():
        o = registry.offer(db, slug)
        if o is not None and o.enabled and registry.target(db, o):
            icon = {"vpn": "🛡", "antiscam": "🔒", "hl": "📈"}[key]
            parts.append(f'{icon} <a href="{html.escape(registry.link(db, o, "welcome"), quote=True)}">{label}</a>')
    return " · ".join(parts)


def text(db: Session, name: str | None, template: str | None = None) -> str:
    """The welcome as sent ({name}: the member's first name; {links}: the partner links). template: a draft to preview instead."""
    cfg = registry.config(db, "partners.welcome")
    tpl = (template if template is not None else str(cfg.get("text") or "")).strip() or DEFAULT_TEXT
    who = html.escape(name) if name else "everyone"
    links = _links(db)
    out = tpl.replace("{name}", who).replace("{links}", links or "pricechat.live")
    if not name:
        out = out.replace(f"Welcome to Price Chat, {who}!", "Welcome to our new members!")
    return out


def queue(db: Session, chat_id: int, name: str, now: datetime | None = None) -> bool:
    """Remember a new member to welcome on the next flush. False (nothing kept) while the welcome is off."""
    if registry.welcome_mode() == "off" or not registry.config(db, "partners.welcome").get("enabled", True):
        return False
    row = registry.state(db, QUEUE)
    v = dict(row.value or {})
    q = list(v.get("q") or [])[-MAX_QUEUE:]
    q.append({"chat": int(chat_id), "name": str(name or "")[:40], "at": (now or utcnow()).isoformat()})
    v["q"] = q
    row.value, row.updated_at = v, now or utcnow()
    db.commit()
    return True


async def flush(db: Session, client: Any, now: datetime | None = None) -> str:
    """Delete welcomes whose time is up; send one welcome for everyone queued, at most one per gap_seconds."""
    from app.models.exchange import ExSetting

    now = now or utcnow()
    if db.get(ExSetting, QUEUE) is None:
        return "idle"  # nothing was ever queued (no write on every sync pass)
    cfg = registry.config(db, "partners.welcome")
    row = registry.state(db, QUEUE)
    v = dict(row.value or {})
    left = []
    for d in v.get("delete") or []:
        if datetime.fromisoformat(d["at"]) <= now:
            try:
                await client.delete_message(d["chat"], d["id"])
            except Exception as exc:  # noqa: BLE001 - already gone: dropped either way
                log.info("welcome not deleted (%s)", type(exc).__name__)
        else:
            left.append(d)
    changed = left != list(v.get("delete") or [])
    v["delete"] = left
    q = list(v.get("q") or [])
    mode = registry.welcome_mode()
    result = "idle"
    if q and mode == "off":
        v["q"], changed, result = [], True, "off"
    elif q:
        last = v.get("last_sent")
        gap = timedelta(seconds=int(cfg.get("gap_seconds", 60) or 60))
        if last and now - datetime.fromisoformat(last) < gap:
            result = "waiting (one welcome per gap)"
        else:
            by_chat: dict[int, list[str]] = {}
            for e in q:
                by_chat.setdefault(int(e["chat"]), []).append(e.get("name") or "")
            v["q"], v["last_sent"], changed = [], now.isoformat(), True
            row.value, row.updated_at = dict(v), now
            db.commit()  # the queue is cleared before sending: a failure never repeats a welcome
            sent_n = 0
            for chat_id, names in by_chat.items():
                body = text(db, names[0] if len(names) == 1 and names[0] else None)
                dest: Any = chat_id
                if mode == "preview":
                    from app import alerts

                    dest = alerts.owner_chat(db)
                    if not dest:
                        continue
                try:
                    sent = await client.send_message(dest, body, html=True, silent=True)
                except Exception as exc:  # noqa: BLE001
                    log.warning("welcome not sent (%s)", type(exc).__name__)
                    continue
                sent_n += 1
                mid = int((sent or {}).get("message_id") or 0)
                if mode == "live" and mid:
                    after = int(cfg.get("delete_after_min", 30) or 0)
                    if after > 0:
                        v["delete"] = [*v.get("delete", []), {"chat": chat_id, "id": mid,
                                                             "at": (now + timedelta(minutes=after)).isoformat()}]
            result = f"welcomed {sum(len(n) for n in by_chat.values())} in {sent_n} message(s) ({mode})"
    if changed:
        row = registry.state(db, QUEUE)
        row.value, row.updated_at = v, now
        db.commit()
    return result
