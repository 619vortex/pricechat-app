"""Community AI consent and the one gate every AI feature on group messages goes through (2026-12-03).

Telegram's terms (read 2026-12-03):
- telegram.org/tos/content-licensing: no use of Telegram data for AI, except where "all relevant users individually provide explicit,
  informed, affirmative and continued consent that is strictly limited to the specific content and chat [...] consent obtained in one
  context is non-transferable".
- core.telegram.org/api/terms 1.5 (no AI development or deployment on Telegram data) and telegram.org/tos/bot-developers 4.3 (process
  nothing beyond what the service needs).

So, for OTHER people's group messages (classification, embeddings, topics, summaries, search answers, the agent's community context):
- consent is per person AND per chat, recorded with the exact wording and its version (tg_ai_consents + the append-only
  tg_ai_consent_events). Nobody has consented by default.
- only messages sent AFTER the person agreed, in THAT chat, under the CURRENT wording version, are eligible (`clause()` / `allowed()`).
  A new wording version needs a new "yes"; a withdrawal stops it at once and deletes the embeddings already made of that person's
  messages in that chat (`withdraw()`).
- messages with no identifiable person (anonymous admins, channel posts, bots) are never eligible: nobody could have consented.

Asking members is the owner's decision: COMMUNITY_AI_CONSENT=on turns on /aiconsent (it shows the wording and an Allow button only the
sender can tap). /aiwithdraw always works, whatever the setting, so a "no" never depends on a switch. Nothing here posts by itself.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import and_, delete, exists, select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.ai_consent import TgAiConsent, TgAiConsentEvent
from app.models.telegram import TelegramMessage, TelegramMessageVector

logger = logging.getLogger(__name__)

VERSION = "v1"
WORDING = (
    "Allow Price Chat AI to read my messages in this group for summaries and replies.\n\n"
    "What this means: from now on, the messages you send in this group (and only this group) may be read by AI models that "
    "Price Chat runs or uses (its own computers or an AI provider) to label them, group them into topics, write summaries of the discussion for the Price Chat team and answer "
    "questions about it. They are never used to train or fine-tune AI models, never shared with other chats, and your earlier "
    "messages stay excluded. You can withdraw at any time with /aiwithdraw: your messages are excluded at once and their AI "
    "data is deleted."
)
BUTTON_ALLOW = "✅ Allow Price Chat AI to read my messages in this group"
BUTTON_NO = "No thanks"
PREFIX = "aic:"
GRANT_COMMANDS = {"/aiconsent"}
WITHDRAW_COMMANDS = {"/aiwithdraw"}
GRANTED, WITHDRAWN = "granted", "withdrawn"


def mode(settings: Any) -> str:
    return str(getattr(settings, "community_ai_consent", "off") or "off")


def reuse_on(settings: Any = None) -> bool:
    """COMMUNITY_AI_REUSE: may chat-derived AI data (topics, questions, summaries, memories) be used outside its chat? Off by default:
    the consent wording (VERSION v1) covers summaries and replies about that group only."""
    if settings is None:
        from app.config.settings import get_settings

        settings = get_settings()
    return str(getattr(settings, "community_ai_reuse", "off") or "off") == "on"


GATE_KEY = "consent_gate"  # CommunitySummary.data[GATE_KEY] = VERSION: written from consented messages only


def gated_summary(summary: Any) -> bool:
    """Only summaries written through the consent gate may be shown to a model again (older ones were made without it)."""
    return isinstance(getattr(summary, "data", None), dict) and summary.data.get(GATE_KEY) == VERSION


def _aware(value: datetime | None) -> datetime | None:
    return value if value is None or value.tzinfo else value.replace(tzinfo=timezone.utc)


# --- the gate ---------------------------------------------------------------------------------------------------------


def clause(M: Any = TelegramMessage) -> Any:
    """SQL condition for a query over telegram_messages (or an alias of it): only messages whose author consented, in that chat, under
    the current wording, before sending the message. Use it in every select that feeds an AI model, an embedding or AI-derived data."""
    return exists().where(
        TgAiConsent.chat_id == M.chat_id,
        TgAiConsent.user_id == M.author_id,
        TgAiConsent.status == GRANTED,
        TgAiConsent.version == VERSION,
        TgAiConsent.granted_at.is_not(None),
        TgAiConsent.granted_at <= M.sent_at,
    )


def _active(db: Session, pairs: set[tuple[int, int]]) -> dict[tuple[int, int], datetime]:
    if not pairs:
        return {}
    out: dict[tuple[int, int], datetime] = {}
    users = sorted({u for _, u in pairs})
    for i in range(0, len(users), 500):
        for c in db.scalars(select(TgAiConsent).where(TgAiConsent.user_id.in_(users[i:i + 500]), TgAiConsent.status == GRANTED,
                                                      TgAiConsent.version == VERSION)):
            if (c.chat_id, c.user_id) in pairs and c.granted_at is not None:
                out[(c.chat_id, c.user_id)] = _aware(c.granted_at)  # type: ignore[assignment]
    return out


def allowed(db: Session, messages: Iterable[TelegramMessage]) -> list[TelegramMessage]:
    """The same rule as `clause()`, for messages already loaded: keep only those an AI may read. Order is kept."""
    msgs = list(messages)
    pairs = {(int(m.chat_id), int(m.author_id)) for m in msgs if m.author_id is not None}
    active = _active(db, pairs)
    keep = []
    for m in msgs:
        if m.author_id is None:
            continue
        since = active.get((int(m.chat_id), int(m.author_id)))
        sent = _aware(m.sent_at)
        if since is not None and sent is not None and since <= sent:
            keep.append(m)
    return keep


def has_consent(db: Session, chat_id: int, user_id: int) -> bool:
    return (int(chat_id), int(user_id)) in _active(db, {(int(chat_id), int(user_id))})


# --- recording --------------------------------------------------------------------------------------------------------


def _event(db: Session, chat_id: int, user_id: int, action: str, via: str, wording: str, now: datetime) -> None:
    db.add(TgAiConsentEvent(chat_id=int(chat_id), user_id=int(user_id), action=action, version=VERSION, wording=wording, via=via, at=now))


def grant(db: Session, chat_id: int, user_id: int, user_name: str | None, via: str, now: datetime | None = None) -> TgAiConsent:
    """Record a "yes" for this chat only, with the wording shown. Covers messages sent from `now` on."""
    now = now or utcnow()
    row = db.scalar(select(TgAiConsent).where(TgAiConsent.chat_id == int(chat_id), TgAiConsent.user_id == int(user_id)))
    if row is None:
        row = TgAiConsent(chat_id=int(chat_id), user_id=int(user_id))
        db.add(row)
    if not (row.status == GRANTED and row.version == VERSION):  # a repeated tap keeps the original moment
        row.granted_at = now
    row.status, row.version, row.via, row.withdrawn_at = GRANTED, VERSION, via, None
    row.user_name = (user_name or row.user_name or "")[:128] or None
    _event(db, chat_id, user_id, GRANTED, via, WORDING, now)
    db.flush()
    return row


def withdraw(db: Session, chat_id: int | None, user_id: int, via: str, now: datetime | None = None) -> int:
    """Record a "no" (chat_id None = every chat) and delete the embeddings already made of that person's messages there.
    Returns how many consents were withdrawn. The AI gate excludes the person's messages from this moment on."""
    now = now or utcnow()
    q = select(TgAiConsent).where(TgAiConsent.user_id == int(user_id), TgAiConsent.status == GRANTED)
    if chat_id is not None:
        q = q.where(TgAiConsent.chat_id == int(chat_id))
    rows = list(db.scalars(q))
    for row in rows:
        row.status, row.withdrawn_at, row.via = WITHDRAWN, now, via
    _event(db, 0 if chat_id is None else chat_id, user_id, WITHDRAWN, via, "/aiwithdraw" if via == "command" else via, now)
    db.flush()
    forget_ai_data(db, user_id, chat_id)
    return len(rows)


def forget_ai_data(db: Session, user_id: int, chat_id: int | None = None) -> int:
    """Delete the stored embeddings of a person's messages (in one chat, or everywhere) and take them out of topics and question groups."""
    cond = [TelegramMessage.author_id == int(user_id)]
    if chat_id is not None:
        cond.append(TelegramMessage.chat_id == int(chat_id))
    ids = select(TelegramMessage.id).where(and_(*cond))
    n = db.execute(delete(TelegramMessageVector).where(TelegramMessageVector.message_id.in_(ids)),
                   execution_options={"synchronize_session": False}).rowcount or 0
    from sqlalchemy import update

    db.execute(update(TelegramMessage).where(and_(*cond)).values(topic_id=None, question_id=None),
               execution_options={"synchronize_session": False})
    return int(n)


# --- Telegram: /aiconsent, /aiwithdraw and the Allow button --------------------------------------------------------------


def is_ours(text: str, settings: Any) -> bool:
    """/aiwithdraw is always ours (a "no" never depends on a setting); /aiconsent only while COMMUNITY_AI_CONSENT=on."""
    words = (text or "").strip().split()
    if not words:
        return False
    word = words[0].split("@")[0].lower()
    return word in WITHDRAW_COMMANDS or (word in GRANT_COMMANDS and mode(settings) == "on")


def buttons(user_id: int) -> list[list[dict[str, str]]]:
    return [[{"text": BUTTON_ALLOW, "callback_data": f"{PREFIX}y:{int(user_id)}"}],
            [{"text": BUTTON_NO, "callback_data": f"{PREFIX}n:{int(user_id)}"}]]


def prompt_text() -> str:
    return f"{WORDING}\n\n(Consent text {VERSION}. Only the person who asked can tap the button.)"


async def handle_command(db: Session, client: Any, settings: Any, chat_id: int, user_id: int, text: str, group: bool,
                         reply_to: int | None, author: str | None) -> None:
    word = text.strip().split()[0].split("@")[0].lower()
    if word in WITHDRAW_COMMANDS:
        n = withdraw(db, chat_id if group else None, user_id, "command")
        db.commit()
        where = "this group" if group else "every group"
        msg = (f"Done: Price Chat AI no longer reads your messages in {where}, and the AI data made from them was deleted."
               if n else f"Price Chat AI does not read your messages in {where}: there was nothing to withdraw.")
        await client.send_message(chat_id, msg, reply_to=reply_to if group else None, silent=True)
        return
    if not group:
        await client.send_message(chat_id, "Consent is given per group: send /aiconsent in the group where you want to allow it.")
        return
    await client.send_message(chat_id, prompt_text(), buttons=buttons(user_id), reply_to=reply_to, silent=True)


async def handle_callback(db: Session, client: Any, settings: Any, cq: dict[str, Any]) -> None:
    data = str(cq.get("data") or "")
    who = int(((cq.get("from") or {}).get("id")) or 0)
    chat_id = int((((cq.get("message") or {}).get("chat")) or {}).get("id") or 0)
    try:
        choice, target = data[len(PREFIX):].split(":")[:2]
        target_id = int(target)
    except ValueError:
        await client.answer_callback(cq.get("id", ""), "This button has expired.")
        return
    if who != target_id:
        await client.answer_callback(cq.get("id", ""), "Only the person who asked can use this button. Send /aiconsent yourself.", alert=True)
        return
    if choice != "y":
        await client.answer_callback(cq.get("id", ""), "OK: nothing changes. Price Chat AI does not read your messages in this group.")
        return
    if mode(settings) != "on" or not chat_id:
        await client.answer_callback(cq.get("id", ""), "This isn't available right now: nothing was recorded.", alert=True)
        return
    name = " ".join(x for x in ((cq.get("from") or {}).get("first_name"), (cq.get("from") or {}).get("last_name")) if x)
    grant(db, chat_id, who, name, "button")
    db.commit()
    await client.answer_callback(cq.get("id", ""), "Thanks: recorded for this group only. /aiwithdraw undoes it at any time.", alert=True)


def stats(db: Session) -> dict[str, Any]:
    from sqlalchemy import func

    rows = db.execute(select(TgAiConsent.chat_id, TgAiConsent.status, func.count()).group_by(TgAiConsent.chat_id, TgAiConsent.status)).all()
    chats: dict[int, dict[str, int]] = {}
    for chat_id, status, n in rows:
        chats.setdefault(int(chat_id), {})[str(status)] = int(n)
    return {"version": VERSION, "wording": WORDING, "chats": chats}
