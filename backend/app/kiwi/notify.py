"""Notify me (job kiwi.notify): when a service becomes available, exactly one message to each person who asked, then never again.

Each row is marked sent BEFORE the message goes out, so a crash can't send twice. A send Telegram refuses for good (the person
blocked the bot, the chat is gone) stays marked; any other failure clears the mark and the run stops, to retry next time.
At most BATCH messages a run, PAUSE seconds apart (Telegram's limits). In preview only the owner's own rows are sent; everyone
else waits for live. Every send is recorded (kiwi_notify.notified_at and a "notify_sent" event).
"""

import asyncio
from datetime import datetime
from html import escape
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.kiwi import ledger, registry
from app.models.kiwi import KiwiNotify

BATCH = 25
PAUSE = 0.05
GONE = ("forbidden", "blocked", "chat not found", "user is deactivated")


def message(key: str) -> tuple[str, list[list[dict[str, str]]]]:
    s = registry.BY_KEY[key]
    return (f"{s.emoji} <b>{escape(s.name)}</b> is open now.\nYou asked me to tell you, so this is the one message. Tap below to try it.",
            [[{"text": f"{s.emoji} Open {s.name}", "callback_data": f"svc:o:{key}"}]])


async def run(db: Session, client: Any, now: datetime | None = None, pause: float = PAUSE) -> str:
    from app.vpn import tg as vpn_tg

    m = registry.mode()
    if m == "off":
        return "off"
    open_keys = [k for k in registry.TOOLS if registry.available(db, k)]
    rows = list(db.scalars(select(KiwiNotify).where(KiwiNotify.notified_at.is_(None), KiwiNotify.service.in_(open_keys))
                           .order_by(KiwiNotify.id)))
    if m == "preview":
        rows = [r for r in rows if vpn_tg.is_owner(db, r.tg_user_id)]
    sent = 0
    for row in rows[:BATCH]:
        now_ = now or utcnow()
        row.notified_at = now_
        db.commit()
        text, kb = message(row.service)
        try:
            await client.send_message(row.tg_user_id, text, kb, html=True)
        except Exception as e:  # noqa: BLE001
            if any(w in str(e).lower() for w in GONE):
                ledger.event(db, "notify_sent", row.tg_user_id, service=row.service, src="undeliverable", now=now_)
                db.commit()
                continue
            row.notified_at = None
            db.commit()
            return f"sent {sent}; stopped on a send error ({type(e).__name__}), retried next run"
        ledger.event(db, "notify_sent", row.tg_user_id, service=row.service, src=m, now=now_)
        db.commit()
        sent += 1
        if pause:
            await asyncio.sleep(pause)
    return f"sent {sent}" + (f" ({len(rows) - BATCH} wait for the next run)" if len(rows) > BATCH else "")
