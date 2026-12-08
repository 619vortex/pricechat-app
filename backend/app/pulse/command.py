"""/pulse in the owner's private chat with the bot (owner-only; app/telegram/ingestion routes it here).

`/pulse <headline>` or `/pulse <link>`: investigated at once (app/pulse/investigate) and answered in the same chat.
`/pulse` alone: the bot asks for it, and the owner's NEXT private message (within AWAIT minutes) is taken as the headline or link.
Anyone else's /pulse falls through to the bot's usual "I don't know that command". Groups: never.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

AWAIT = timedelta(minutes=10)


def is_ours(text: str) -> bool:
    parts = (text or "").strip().split()
    return bool(parts) and parts[0].split("@")[0].lower() == "/pulse"


def is_owner(db: Session, user_id: int) -> bool:
    from app import alerts

    chat = alerts.owner_chat(db)
    return bool(chat) and chat == str(int(user_id))


def awaiting(db: Session, user_id: int, now: datetime) -> bool:
    """The owner sent a bare /pulse a moment ago: their next private message is the submission."""
    from app.models.pulse import PlState

    row = db.get(PlState, 1)  # read only: an ordinary private message never writes here
    at = (((row.state or {}) if row is not None else {}).get("awaiting") or {}).get(str(int(user_id)))
    return bool(at) and datetime.fromisoformat(at) >= now - AWAIT


def _set_awaiting(db: Session, user_id: int, now: datetime | None) -> None:
    from app.pulse.metrics import set_state, state_row

    a = dict((state_row(db).state or {}).get("awaiting") or {})
    if now is None:
        a.pop(str(int(user_id)), None)
    else:
        a[str(int(user_id))] = now.isoformat()
    set_state(db, awaiting=a)
    db.commit()


async def handle(db: Session, client: Any, settings: Any, chat_id: int, user_id: int, text: str, group: bool, now: datetime,
                 transport: Any = None) -> bool:
    """True when answered here. `text` is "/pulse ..." (or the owner's follow-up message, passed as "/pulse <message>")."""
    from app.pulse import investigate, modes

    if group or not is_owner(db, user_id):
        return False
    if modes.mode(settings) == "off":
        await client.send_message(chat_id, "Telegram Pulse is off (PULSE_MODE=off). Nothing was taken.")
        return True
    rest = (text or "").strip()[len((text or "").strip().split()[0]):].strip()
    if not rest:
        _set_awaiting(db, user_id, now)
        await client.send_message(chat_id, "📡 Send the headline or the link (your next message, within 10 minutes).")
        return True
    _set_awaiting(db, user_id, None)
    await client.send_message(chat_id, "📡 Looking into it…")
    try:
        report = await investigate.investigate(db, settings, rest, now, via="telegram", transport=transport)
    except ValueError as e:
        report = {"ok": False, "message": str(e)}
    except Exception as e:  # noqa: BLE001
        db.rollback()
        logger.warning("pulse: /pulse investigation failed (%s)", type(e).__name__)
        report = {"ok": False, "message": f"Couldn't investigate it ({type(e).__name__}). Try again or use Admin › Telegram Pulse."}
    await client.send_message(chat_id, report.get("message") or investigate.message(report))
    return True
