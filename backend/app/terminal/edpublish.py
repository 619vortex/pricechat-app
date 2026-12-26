"""The AI editor's publishing pipeline (owner, 2026-11-30: "Build the publishing pipeline behind a disabled switch ... Keep shadow mode
active for seven days. No autonomous publishing until approved. Keep X untouched.").

Every story the editor would publish (the floor released it) goes through prepare() at once, in shadow too: the exact Telegram post it
would send (words, credited source, link preview), the claim check (app/newsdesk/checks.claim_problems: no figure, person, accusation or
quotation the sources don't give), the source-licence check (a news outlet is credited only if its terms permit commercial reuse:
app/newsdesk/sources.FEED_LICENCE; our own market data and the primary sources' own announcements always may be), and the duplicate check
against what Telegram already carried. The result is stored on the decision (facts.pipeline) and shown in the Terminal, so the owner sees
exactly what would have gone out and why anything would have been held.

Sending (send()) happens only when ALL of these hold, and is otherwise impossible:
1. settings.terminal_editor_publish == "telegram" (TERMINAL_EDITOR_PUBLISH; default "off"),
2. the editor has been in shadow at least SHADOW_DAYS (from its own start record; the switch is refused before that),
3. the owner's emergency stop is off (checked again by app/newsdesk/telegram.send at the moment of sending),
4. prepare() found nothing to hold.
X: this module has no X path at all. The AI editor never posts to X, in shadow or after; X publishing stays with the News Desk and Trending
exactly as before.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.benchmark import EdDecision

logger = logging.getLogger(__name__)

SHADOW_DAYS = 7
PRIMARY_LANES = ("filing", "exchange", "market", "anomaly", "record", "cross")
EMOJI = {"crypto": "🪙", "markets": "📊", "macro": "🏦", "commodities": "🛢️", "regulation": "⚖️", "geopolitics": "🌍", "company": "🏢", "tech": "💻", "other": "📰"}


def switch(settings: Any) -> str:
    return str(getattr(settings, "terminal_editor_publish", "off") or "off")


def shadow_days(state: dict[str, Any], now: datetime) -> float:
    """Days of the evaluation, counted from reliable operation (app/terminal/edhealth.track), not from the deploy (owner, 2026-11-30)."""
    from app.terminal import edhealth

    return edhealth.eval_days(state, now)


def armed(settings: Any, state: dict[str, Any], now: datetime) -> tuple[bool, str]:
    """(may it send, why not). The 7-day lock can't be skipped by the switch."""
    if switch(settings) != "telegram":
        return False, "publishing switch is off (TERMINAL_EDITOR_PUBLISH)"
    days = shadow_days(state, now)
    if days < SHADOW_DAYS:
        return False, f"shadow week not over ({days:.1f} of {SHADOW_DAYS} days of reliable operation): the switch is refused until then"
    return True, ""


def _credit(d: EdDecision) -> dict[str, Any] | None:
    """The source we would credit: an official / primary one first, then a news outlet whose terms permit commercial reuse."""
    from app.datasources import licence, registry

    srcs = [m for m in (d.sources or []) if m.get("kind") != "benchmark"]
    for m in srcs:
        if int(m.get("tier", 2)) == 0 or m.get("kind") == "primary":
            return m
    for m in srcs:  # the one licence gate: the outlet's terms permit commercial reuse with credit (FEED_LICENCE "permitted")
        if licence.allowed(registry.feed_key(m.get("name")), "publish"):
            return m
    return None


def draft(d: EdDecision) -> dict[str, Any]:
    """The Telegram post: our words for primary signals (built from the numbers), the credited source's headline for news."""
    import html as h

    credit = _credit(d)
    breaking = d.urgency == "breaking"
    lead = "🚨 BREAKING: " if breaking else f"{EMOJI.get(d.beat or 'other', '📰')} "
    if d.lane in PRIMARY_LANES:
        head = d.title
        name = (credit or {}).get("name") or "Price Chat market data"
    else:
        head = (credit or {}).get("title") or d.title
        name = (credit or {}).get("name") or ""
    plain = f"{lead}{head}" + (f"\n\nvia {name}" if name else "")
    link = (credit or {}).get("link")
    htm = f"{h.escape(lead)}<b>{h.escape(head)}</b>" + (f"\n\nvia <a href=\"{h.escape(link)}\">{h.escape(name)}</a>" if name and link else (f"\n\nvia {h.escape(name)}" if name else ""))
    return {"plain": plain[:1000], "html": htm[:1500], "headline": head[:200], "source": name[:60], "link": link, "credit_tier": (credit or {}).get("tier")}


def prepare(db: Session, d: EdDecision, now: datetime, settings: Any, state: dict[str, Any]) -> dict[str, Any]:
    """Draft and check one released story. Stored on facts.pipeline; returns it."""
    from app.newsdesk import checks
    from app.terminal import benchmark as bench

    dr = draft(d)
    holds: list[str] = []
    source_text = " ".join([d.title, d.summary or "", *[str(m.get("title") or "") for m in (d.sources or [])],
                            str(((d.facts or {}).get("signal_facts") or {}).get("statement") or "")])
    problems = checks.claim_problems(dr["plain"], source_text)
    if problems:
        holds.append("claim check: " + "; ".join(problems))
    if d.lane not in PRIMARY_LANES and _credit(d) is None:
        holds.append("no source we may credit commercially (licence)")
    if not dr["link"] and d.lane not in PRIMARY_LANES:
        holds.append("no link for a preview")
    for o in bench.published(db, now - timedelta(hours=24), now):
        if o.get("where") == "telegram" and any(bench.same(dr["headline"], t) for t in o["titles"][:2]):
            holds.append(f"Telegram already carried it ({o['at']:%H:%M} UTC)")
            break
    ok, why = armed(settings, state, now)
    status = "held" if holds else ("ready" if ok else "dry_run")
    p = {"status": status, "at": now.isoformat(), "text": dr["plain"], "source": dr["source"], "link": dr["link"], "holds": holds,
         "claim_problems": problems, "switch": switch(settings), "why_not_sent": why if not ok else ""}
    d.facts = {**(d.facts or {}), "pipeline": p}
    return p


async def send(db: Session, d: EdDecision, now: datetime, settings: Any, state: dict[str, Any], client: Any) -> dict[str, Any]:
    """Telegram only, and only when armed() and prepare() said "ready". Never X."""
    from app.members.telegram_missions import channel_handle
    from app.newsdesk import telegram as tgl

    p = (d.facts or {}).get("pipeline") or prepare(db, d, now, settings, state)
    ok, why = armed(settings, state, now)
    if not ok or p.get("status") != "ready" or client is None:
        return {"sent": False, "why": why or p.get("status")}
    handle = channel_handle(db)
    if not handle:
        return {"sent": False, "why": "no announcement channel"}
    rights, problem = await tgl.bot_rights(client, handle)
    if rights is None:
        return {"sent": False, "why": problem}
    dr = draft(d)
    from app.newsdesk import lanepictures

    # owner, 2026-12-04 (mandatory): no image, no publication, and an article's link preview is not a picture: the shared picture pipeline
    pic = await lanepictures.for_story(d.title or dr["headline"], dr["plain"], [{"name": m.get("name"), "url": m.get("link")} for m in (d.sources or [])[:6]],
                                       "news", d.facts or {}, platform="telegram", db=db, now=now)
    if not pic.image:
        d.facts = {**(d.facts or {}), "pipeline": {**p, "status": "held", "holds": [*p.get("holds", []), f"no picture: {pic.why[:200]}"]}}
        return {"sent": False, "why": "no picture (no image, no publication)"}
    message = {"link": f"editor:{d.id}", "title": d.title, "headline": dr["headline"], "plain": dr["plain"], "html": dr["html"],
               "source": dr["source"] or "Price Chat", "sources": [{"name": m.get("name"), "url": m.get("link")} for m in (d.sources or [])[:6]],
               "fingerprint": f"editor:{d.key}"[:64], "writer": "ai-editor", "card": pic.image, "preview": "",
               "label": "BREAKING" if d.urgency == "breaking" else "", "evidence": (d.facts or {}).get("confirmed_by", "")}
    post = await tgl.send(db, tgl.settings_row(db), client, message, handle, rights, now)
    if post is None:
        d.facts = {**(d.facts or {}), "pipeline": {**p, "status": "held", "holds": [*p.get("holds", []), "Telegram did not confirm the send"]}}
        return {"sent": False, "why": "not delivered"}
    d.facts = {**(d.facts or {}), "pipeline": {**p, "status": "sent", "sent_at": now.isoformat(), "message_id": post.message_id}}
    logger.info("ai editor PUBLISHED decision %s to Telegram (message %s)", d.id, post.message_id)
    return {"sent": True, "message": post.message_id}


def view(db: Session, now: datetime, settings: Any, state: dict[str, Any], days: int = 7) -> dict[str, Any]:
    rows = [d for d in db.scalars(select(EdDecision).where(EdDecision.would_publish_at.isnot(None), EdDecision.first_seen >= now - timedelta(days=days))
                                  .order_by(EdDecision.would_publish_at.desc())) if (d.facts or {}).get("pipeline")]
    by: dict[str, int] = {}
    for d in rows:
        s = d.facts["pipeline"]["status"]
        by[s] = by.get(s, 0) + 1
    ok, why = armed(settings, state, now)
    return {"switch": switch(settings), "armed": ok, "why_not": why, "shadow_days": round(shadow_days(state, now), 1), "shadow_needed": SHADOW_DAYS,
            "x": "never: the AI editor has no X path", "counts": by,
            "drafts": [{"id": d.id, "title": d.title, "at": d.would_publish_at.isoformat() if d.would_publish_at else None, **{k: d.facts["pipeline"].get(k) for k in
                        ("status", "text", "source", "link", "holds")}} for d in rows[:20]]}
