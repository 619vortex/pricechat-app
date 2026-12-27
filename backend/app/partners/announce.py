"""A thank-you in the community group when a partner sign-up is confirmed (owner, 2026-12-27).

When: a conversion reaches the trigger status (Admin › Partners: "approved" by default, or "pending" to thank as soon as it is
reported) after the first full read of that partner (the baseline: nothing from before the connection is announced), within the
last 48 hours. At most once per conversion and mode (pt_announcements, unique), at most max_per_day per day; several at once are
thanked in one message.

Who is named: nobody, unless exactly one conversion is announced, the partner reported our aff_sub2 token on it, that token belongs to
an active member, and that member turned on "thank me by name" on their Passport. Otherwise the message is anonymous.

PARTNERS_TELEGRAM_MODE: off nothing; preview the owner's private chat; live the community group. Never the news channel.
"""

from __future__ import annotations

import html
import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.members import Member
from app.models.partners import PtAnnouncement, PtConversion, PtOffer, PtPartner
from app.partners import registry

log = logging.getLogger(__name__)
WINDOW = timedelta(hours=48)

ANON = [
    "🎉 Someone just joined {offer} through our link. Thank you for supporting Price Chat! 💚",
    "💚 A new {offer} sign-up came in through Price Chat. Thank you, whoever you are: it helps keep our tools free.",
    "🙏 Another member picked up {offer} through our partner link. Thank you for backing Price Chat!",
]
NAMED = "🎉 {name} just joined {offer} through our link. Thank you for supporting Price Chat! 💚"
BATCH = "🎉 {n} new {offer} sign-ups came in through our links. Thank you all for supporting Price Chat! 💚"


def target_chat(db: Session, mode: str) -> str | None:
    """live: the community group; preview: the owner's chat. Refuses the news channel whatever the settings say."""
    from app import alerts
    from app.telegram import destinations
    from app.vpn import community

    chat = community.group() if mode == "live" else alerts.owner_chat(db) if mode == "preview" else None
    if not chat or str(chat).strip().lower() == destinations.NEWS.lower():
        return None
    return str(chat)


def _named(db: Session, c: PtConversion) -> str | None:
    if not c.token:
        return None
    m = db.scalar(select(Member).where(Member.partner_token == c.token))
    if m is None or not m.partner_thanks or m.status != "active":
        return None
    return (m.display_name or m.username or "").strip()[:40] or None


def _offer_name(db: Session, c: PtConversion) -> str:
    o = db.get(PtOffer, c.offer_id) if c.offer_id else None
    if o is not None:
        return o.name
    p = db.get(PtPartner, c.partner_id)
    return p.name if p is not None else "our partner"


def due(db: Session, now: datetime, mode: str) -> list[PtConversion]:
    cfg = registry.config(db, "partners.announce")
    statuses = ("approved",) if cfg.get("trigger", "approved") != "pending" else ("pending", "approved")
    sync = registry.state(db, "partners.sync").value or {}
    done = select(PtAnnouncement.conversion_id).where(PtAnnouncement.mode == mode)
    rows = db.scalars(select(PtConversion).where(PtConversion.status.in_(statuses), PtConversion.status_changed_at >= now - WINDOW,
                                                 PtConversion.id.not_in(done)).order_by(PtConversion.status_changed_at, PtConversion.id))
    out = []
    for c in rows:
        p = db.get(PtPartner, c.partner_id)
        first = (sync.get(p.slug) or {}).get("first_ok") if p else None
        if not first or c.status_changed_at <= datetime.fromisoformat(first):
            continue  # part of the baseline, or the partner was never fully read
        out.append(c)
    return out


def render(db: Session, items: list[PtConversion], n_before: int) -> tuple[str, bool]:
    names = {_offer_name(db, c) for c in items}
    offer = html.escape(names.pop() if len(names) == 1 else (db.get(PtPartner, items[0].partner_id).name  # type: ignore[union-attr]
                                                              if len({c.partner_id for c in items}) == 1 else "our partners"))
    if len(items) > 1:
        return BATCH.format(n=len(items), offer=offer), False
    name = _named(db, items[0])
    if name:
        return NAMED.format(name=html.escape(name), offer=offer), True
    return ANON[n_before % len(ANON)].format(offer=offer), False


async def run(db: Session, client: Any, now: datetime) -> str:
    mode = registry.telegram_mode()
    cfg = registry.config(db, "partners.announce")
    if mode == "off" or not cfg.get("enabled", True):
        return "off"
    items = due(db, now, mode)
    if not items:
        return "nothing new"
    sent_today = int(db.scalar(select(func.count(func.distinct(PtAnnouncement.at))).where(
        PtAnnouncement.mode == mode, PtAnnouncement.at >= now - timedelta(days=1))) or 0)
    if sent_today >= int(cfg.get("max_per_day", 5) or 0):
        return "daily limit reached"
    chat = target_chat(db, mode)
    if not chat or client is None:
        return "no chat"
    n_before = int(db.scalar(select(func.count(PtAnnouncement.id)).where(PtAnnouncement.mode == mode)) or 0)
    text, named = render(db, items, n_before)
    rows = [PtAnnouncement(conversion_id=c.id, at=now, mode=mode, named=named) for c in items]
    db.add_all(rows)
    db.commit()  # saved before sending: a crash after the send can never thank twice
    try:
        sent = await client.send_message(chat, text, html=True, silent=True)
    except Exception:
        for r in rows:
            db.delete(r)
        db.commit()
        raise
    mid = int((sent or {}).get("message_id") or 0) or None
    for r in rows:
        r.message_id = mid
    db.commit()
    return f"thanked {len(items)} ({mode})"
