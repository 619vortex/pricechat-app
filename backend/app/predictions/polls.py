"""Native Telegram polls for Predictions (2026-11-29, owner: "replace custom buttons with native Telegram polls"). Behind
PREDICTIONS_TG_POLLS: off (buttons, as before) | preview (polls go to PREDICTIONS_PREVIEW_CHAT only; the group keeps its buttons) |
live (the group gets one native poll per call: Bitcoin daily, Bitcoin weekly, and each featured market when multi-asset is live).

Bot API 10.5 (checked 2026-11-29): sendPoll with is_anonymous=false (the bot receives each vote as a poll_answer update with the user,
including a retraction as empty option_ids), hide_results_until_closes=true (nobody sees results before the poll closes), close_date at
the call's lock (up to 30 days ahead), allows_revoting=true, media = the asset card (InputPollMedia photo), description (up to 1024
characters). Polls can't be edited after sending, so the live player list lives in the entry announcements and /players.

Privacy (owner's decision, 2026-11-29): after the poll closes, Telegram shows each player's choice to the group (non-anonymous voter
lists). The poll's description says so before anyone votes. There is no anonymous option in poll mode.

Votes: each poll answer goes through service.vote (one row per person and call, a change updates it, a retraction marks it
"withdrawn" and a new answer brings it back), so Telegram, the website and a linked Passport share one vote: no duplicates.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.predictions import PredQuestion
from app.predictions import markets, rules, service

log = logging.getLogger(__name__)


def mode(settings: Any) -> str:
    return str(getattr(settings, "predictions_tg_polls", "off") or "off")


def chat(settings: Any) -> str | None:
    """Where polls go: the group when live, the preview chat in preview, nowhere when off."""
    from app.predictions import telegram as tg

    m = mode(settings)
    if m == "live":
        return tg.group_chat(settings)
    if m == "preview":
        return str(getattr(settings, "predictions_preview_chat", "") or "").strip() or None
    return None


def question_text(q: PredQuestion) -> str:
    from app.predictions import telegram as tg

    name = service.name(q.asset)
    if q.kind == "daily":
        return f"🎯 {name}: higher or lower than {tg.px(q, q.ref_price or 0)} at the close?"[:300]
    return f"🎯 {name}: where does it close Sunday? (from {tg.px(q, q.ref_price or 0)})"[:300]


def option_texts(q: PredQuestion) -> list[str]:
    out = []
    for o in q.options:
        arrow = "▲ " if o["key"] == "up" else "▼ " if o["key"] == "down" else ""
        out.append((arrow + str(o["label"]))[:100])
    return out


def description(q: PredQuestion) -> str:
    from app.predictions import telegram as tg

    return (f"🔒 Locks {tg.lock_label(q)} · results stay hidden until then.\n"
            "After the lock, everyone's call is visible in this poll.\n"
            f"Settles on the {tg.settle_label(q)}. Free XP game, not financial advice.")[:1024]


def state(q: PredQuestion) -> dict[str, Any]:
    return dict((q.evidence or {}).get("poll") or {})


async def post(db: Session, client: Any, settings: Any, q: PredQuestion, now: datetime) -> bool:
    """Send this call's poll to the poll chat, once. Live: it becomes the call's group post (tg_chat / tg_message_id), so pinning,
    announcements and results follow it. Preview: recorded on the call only."""
    from app.predictions import telegram as tg
    from app.tradingos import autodelete

    where = chat(settings)
    if not where or q.status != "open" or state(q).get("message_id"):
        return False
    lock = service._aware(q.locks_at)
    if lock is None or (lock - now).total_seconds() < 60:
        return False
    with autodelete.keep():  # the main chat's tidy-up must never delete a poll
        sent = await client.send_poll(where, question_text(q), option_texts(q), description=description(q), media_png=tg.card_png(q),
                                      close_date=int(lock.timestamp()), buttons=tg.info_buttons(poll=True))
    poll = (sent or {}).get("poll") or {}
    st = {"id": str(poll.get("id") or ""), "chat": str(where), "message_id": int(sent.get("message_id") or 0),
          "keys": [str(o["key"]) for o in q.options], "posted_at": now.isoformat()}
    q.evidence = {**(q.evidence or {}), "poll": st}
    if mode(settings) == "live":
        q.tg_chat, q.tg_message_id, q.tg_shown, q.tg_edited_at = str(where), st["message_id"] or None, 0, now
    db.commit()
    log.info("predictions: poll for %s sent to %s as message %s (poll %s)", q.slot, where, st["message_id"], st["id"])
    return True


async def close(db: Session, client: Any, q: PredQuestion, now: datetime) -> bool:
    """At the lock: stop the poll if Telegram hasn't closed it yet (close_date normally has). Once."""
    st = state(q)
    if not st.get("message_id") or st.get("closed_at"):
        return False
    try:
        await client.stop_poll(st["chat"], int(st["message_id"]))
    except Exception as exc:  # noqa: BLE001 - "poll has already been closed" is the usual answer: close_date did it
        if "already" not in str(exc).lower():
            log.info("predictions: stopPoll for %s: %s", q.slot, str(exc)[:160])
    st["closed_at"] = now.isoformat()
    q.evidence = {**(q.evidence or {}), "poll": st}
    db.commit()
    return True


def question_for_poll(db: Session, poll_id: str) -> PredQuestion | None:
    """The call whose poll this is (recent calls only: a poll lives until its lock)."""
    if not poll_id:
        return None
    for q in db.scalars(select(PredQuestion).where(PredQuestion.status.in_(("open", "locked")))):
        if state(q).get("id") == str(poll_id):
            return q
    return None


async def handle_answer(db: Session, client: Any, settings: Any, pa: dict[str, Any], now: datetime | None = None) -> str:
    """One poll_answer update: "vote" | "changed" | "withdrawn" | "ignored:<why>". The same checks as the buttons: not a bot, a member
    of the group when live (a forwarded poll can be answered elsewhere), an active Passport if linked."""
    from app.db.base import utcnow
    from app.predictions import telegram as tg

    now = now or utcnow()
    if tg.mode(settings) == "off":
        return "ignored:off"
    user = pa.get("user") or {}
    uid = int(user.get("id") or 0)
    if not uid or user.get("is_bot"):
        return "ignored:no user"
    q = question_for_poll(db, str(pa.get("poll_id") or ""))
    if q is None:
        return "ignored:unknown poll"
    st = state(q)
    if not tg.preview_allows(db, settings, st.get("chat"), uid):
        return "ignored:preview"
    tu = tg.touch_user(db, user, private=False)
    db.commit()
    if tg.mode(settings) == "live" and mode(settings) == "live" and not await tg._in_group(db, client, settings, tu, now):
        return "ignored:not in group"
    member = service.member_for_tg(db, uid)
    if member is not None and member.status != "active":
        return "ignored:inactive"
    voter = service.Voter(member=member, tg_user_id=uid)
    ids = list(pa.get("option_ids") or [])
    try:
        if not ids:
            return "withdrawn" if service.withdraw(db, q, voter, now) else "ignored:nothing to withdraw"
        keys = st.get("keys") or [str(o["key"]) for o in q.options]
        if not (0 <= int(ids[0]) < len(keys)):
            return "ignored:option"
        res = service.vote(db, q, voter, keys[int(ids[0])], "telegram", now)
    except service.PredictionError as err:
        log.info("predictions: poll answer refused for %s: %s", q.slot, err)
        return "ignored:refused"
    return "changed" if res["changed"] else "vote"


def featured_due(db: Session, settings: Any, now: datetime) -> list[PredQuestion]:
    """Live polls + live multi-asset: today's featured markets (the same rotation as the consolidated post), chosen once and kept on
    the Bitcoin call, after DIGEST_WAIT so every market's call exists."""
    from app.predictions import telegram as tg

    if mode(settings) == "off" or markets.mode(settings) == "off":
        return []
    day = now.date()
    anchor = tg._anchor(db, day)
    if anchor is None or anchor.status != "open" or now < markets.opens_at(day) + tg.DIGEST_WAIT:
        return []
    ev = dict(anchor.evidence or {})
    ids = ev.get("poll_featured")
    if ids is None:
        ids = [q.id for q in tg.featured_for(db, day, tg.allowed_for_chat(settings))]
        anchor.evidence = {**ev, "poll_featured": ids}
        db.commit()
    return [q for q in (db.get(PredQuestion, i) for i in ids) if q is not None and q.status == "open"]


__all__ = ["mode", "chat", "post", "close", "handle_answer", "featured_due", "question_for_poll", "rules"]
