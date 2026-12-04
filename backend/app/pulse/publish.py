"""Approval mode only: the owner's explicit approval is the ONLY way a Pulse draft reaches the channel (owner, 2026-12-03).

approve() refuses unless PULSE_MODE=approval and the candidate is waiting for approval (or held, with the owner's own edited words that
then pass every gate). At that moment it checks again: the adaptive limit (app/pulse/limits, logged), the Telegram lane's own caps
(app/newsdesk/telegram.over_limit) and, inside the lane's send, the owner's emergency stop. The photo's licence is read live from Commons
again; if it no longer holds, the words go alone (the owner approved this post). It goes out through the existing Telegram lane send
path (app/newsdesk/telegram.send: one claim per post, Telegram's message id as the only proof of delivery). Shadow mode has no path here.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models.pulse import PlCandidate

logger = logging.getLogger(__name__)


async def approve(db: Session, cid: int, now: datetime, settings: Any, client: Any, *, text: str | None = None) -> dict[str, Any]:
    from app.members.telegram_missions import channel_handle
    from app.newsdesk import telegram as tgl
    from app.pulse import draft, engine, limits, modes

    c = db.get(PlCandidate, cid)
    if c is None:
        return {"ok": False, "why": "no such candidate"}
    if modes.mode(settings) != "approval":
        return {"ok": False, "why": f"PULSE_MODE is {modes.mode(settings)}: approving sends only in approval mode"}
    if c.status not in ("awaiting_approval", "held") or (c.status == "held" and not text):
        return {"ok": False, "why": f"not waiting for approval ({c.status})"}
    if not c.verified or not c.scope_ok:
        return {"ok": False, "why": "not verified or not in scope"}
    if text is not None:
        d = await draft.make(settings, c, text=text.strip())
        engine.log(db, c, "draft", bool(d["ok"]), d["reason"] or "the owner's words pass every gate", now, writer="owner")
        if not d["ok"]:
            db.commit()
            return {"ok": False, "why": f"your words fail a gate: {d['reason']}"}
        c.draft = {**(c.draft or {}), **{k: d[k] for k in ("text", "html", "writer", "ok", "reason", "checks")}}
    dec = limits.decide(float(c.score), engine.load(db, now, "approval"), None)
    engine.log(db, c, "limit", bool(dec["ok"]), f"at approval: {dec['reason']}", now, **dec["inputs"])
    if not dec["ok"]:
        db.commit()
        return {"ok": False, "why": f"not now: {dec['reason']}"}
    s = tgl.settings_row(db)
    if (why := tgl.over_limit(db, s, now, slot="breaking")):
        engine.log(db, c, "send", False, f"the Telegram lane's own cap: {why}", now)
        db.commit()
        return {"ok": False, "why": f"the Telegram lane's own cap: {why}"}
    handle = channel_handle(db)
    if not handle or client is None:
        return {"ok": False, "why": "no announcement channel or no Telegram bot"}
    rights, problem = await tgl.bot_rights(client, handle)
    if rights is None:
        return {"ok": False, "why": problem}
    meta = (c.draft or {}).get("image") or {}
    card = c.image_png if c.image_png and await draft.still_licensed(meta) else None
    if card is None:  # owner, 2026-12-04: no image, no publication. The picture again, fresh: a chart redrawn, a licence re-read, a preview re-checked
        card, meta = await draft.fetch_picture((c.draft or {}).get("text") or "", c, now=now)
        if card is None and not meta.get("preview"):
            engine.log(db, c, "send", False, f"no picture: {meta.get('why') or 'nothing passed'} (no image, no publication)", now)
            db.commit()
            return {"ok": False, "why": f"no picture: {meta.get('why') or 'no chart, photograph or article preview passed'} (owner, 2026-12-04: no image, no publication)"}
        c.image_png, c.draft = card, {**(c.draft or {}), "image": meta}
    htm = (c.draft or {}).get("html") or ""
    plain = (c.draft or {}).get("text") or ""
    if card is not None and meta.get("credit"):
        htm += f"\n<i>{'Chart' if meta.get('kind') == 'chart' else 'Photo'}: {draft._html.escape(str(meta['credit']))}</i>"
    lead = draft.lead_source(c) or {}
    message = {"link": f"pulse:{c.id}", "title": c.title, "headline": plain.split("\n")[0][:200], "plain": plain, "html": htm,
               "source": str(lead.get("name") or "Price Chat")[:60], "sources": [{"name": x.get("name"), "url": x.get("url")} for x in (c.sources or [])
                                                                                if engine.pv.kind_of(x) in ("outlet", "primary")][:6],
               "fingerprint": f"pulse:{c.key}"[:64], "writer": "pulse", "card": card}
    if card is None:  # the source article's own large preview is the picture (checked by fetch_picture just now or at queue time)
        message["preview"] = str(meta.get("preview") or "")
    c.approved_at = now
    post = await tgl.send(db, s, client, message, handle, rights, now)
    if post is None:
        engine.log(db, c, "send", False, (s.state or {}).get("problem") or "not delivered", now)
        db.commit()
        return {"ok": False, "why": (s.state or {}).get("problem") or "Telegram did not confirm the send"}
    c.status, c.published_at, c.tg_post_id, c.message_id = "published", now, post.id, post.message_id
    c.lead_minutes = round((now - engine._aware(c.first_seen)).total_seconds() / 60, 1)  # type: ignore[operator]
    engine.log(db, c, "send", True, f"approved by the owner and delivered (message {post.message_id})", now)
    db.commit()
    logger.info("pulse PUBLISHED candidate %s after the owner's approval (message %s)", c.id, post.message_id)
    return {"ok": True, "message_id": post.message_id}


def reject(db: Session, cid: int, now: datetime, note: str = "") -> dict[str, Any]:
    from app.pulse import engine

    c = db.get(PlCandidate, cid)
    if c is None:
        return {"ok": False, "why": "no such candidate"}
    if c.status == "published":
        return {"ok": False, "why": "already published"}
    c.status, c.hold_reason = "rejected", ("rejected by the owner" + (f": {note}" if note else ""))[:500]
    c.coverage, c.coverage_reason = "skipped", "rejected by the owner"
    engine.log(db, c, "reject", True, c.hold_reason, now)
    db.commit()
    return {"ok": True}
