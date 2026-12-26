"""The Telegram Pulse dashboard (Admin › Publishing › Telegram Pulse) and the daily report's section."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.pulse import PlCandidate, PlDecision, PlPost
from app.pulse import engine, metrics, modes

RECOMMENDED = 12
READY = ("would_publish", "awaiting_approval")


def _iso(d: datetime | None) -> str | None:
    d = engine._aware(d)
    return d.isoformat() if d else None


def candidate_out(c: PlCandidate, now: datetime, mode: str) -> dict[str, Any]:
    d = c.draft or {}
    pic = d.get("image") or d.get("picture") or {}
    if c.status == "awaiting_approval":
        ready = "ready for approval" if mode == "approval" else "ready (approval mode is off: switch PULSE_MODE=approval to approve)"
    elif c.status == "would_publish":
        ready = f"shadow: would publish at {engine._aware(c.would_publish_at):%Y-%m-%d %H:%M} UTC (nothing sent)" if c.would_publish_at else "shadow"
    elif c.status == "published":
        ready = "published after your approval"
    elif c.status == "waiting":
        ready = f"waiting for room on the channel: {(c.decision or {}).get('reason', '')}"
    elif c.status == "held":
        ready = f"held: {c.hold_reason or d.get('reason') or ''}"
    elif not c.scope_ok and c.scope_reason:
        ready = c.scope_reason
    elif not c.verified:
        ready = f"not yet verified: {c.verify_reason}"
    else:
        ready = c.status
    return {"id": c.id, "title": c.title, "origin": c.origin, "origins": [o.get("origin") for o in c.origins or []], "category": c.category,
            "score": c.score, "stage": c.stage, "why": c.why, "momentum": c.momentum, "growth": c.growth[-24:] if c.growth else [],
            "signals": engine.signals_of(c, now), "scope_ok": c.scope_ok, "scope_reason": c.scope_reason, "verified": c.verified,
            "verified_by": c.verified_by, "verify_reason": c.verify_reason,
            "sources": [{"name": s.get("name"), "url": s.get("url"), "kind": engine.pv.kind_of(s)} for s in c.sources or []][:12],
            "status": c.status, "ready": ready, "can_approve": mode == "approval" and c.status in ("awaiting_approval", "held") and c.verified and c.scope_ok,
            "proposed": d.get("text") or "", "draft_ok": bool(d.get("ok")), "draft_reason": d.get("reason") or "", "writer": d.get("writer"),
            "checks_failed": [x for x in d.get("checks") or [] if not x.get("passed")][:5],
            "photo": pic, "has_photo": bool(c.image_png), "would_publish_at": _iso(c.would_publish_at), "queued_at": _iso(c.queued_at),
            "published_at": _iso(c.published_at), "first_seen": _iso(c.first_seen), "last_seen": _iso(c.last_seen), "decision": c.decision or {},
            "coverage": c.coverage, "coverage_reason": c.coverage_reason, "covered_by": c.covered_by or {}, "lead_minutes": c.lead_minutes,
            "link": c.link, "investigation": c.investigation or {}}


def measurements(settings: Any) -> list[dict[str, Any]]:
    om, ov = modes.own_metrics(settings), modes.own_views(settings)
    return [
        {"name": "Our posts per lane, timing, coverage, detection to publication", "state": "on", "how": "our own records (nd_telegram_posts)"},
        {"name": "Subscriber count (hourly)", "state": "on" if om else "off until clarified", "how": "Bot API getChatMemberCount (PULSE_OWN_METRICS)"},
        {"name": "Reaction counts on our posts", "state": "on" if om else "off until clarified", "how": "Bot API message_reaction_count (PULSE_OWN_METRICS)"},
        {"name": "Views and forwards of our posts", "state": "on" if ov else "off until clarified", "how": "Telethon account, our channel only (PULSE_OWN_VIEWS)"},
        {"name": "Other channels' engagement", "state": "not built (terms check first)", "how": "PULSE_TG_SIGNALS placeholder"},
    ]


def overview(db: Session, now: datetime, settings: Any) -> dict[str, Any]:
    from app.pulse.signals import TelegramSignalsSource

    mode = modes.mode(settings)
    cands = list(db.scalars(select(PlCandidate).where(PlCandidate.last_seen >= now - timedelta(hours=48))))
    live = [c for c in cands if c.status not in ("rejected",) and c.scope_ok and c.coverage != "covered"]
    order = {"awaiting_approval": 0, "would_publish": 1, "waiting": 2, "held": 3, "watching": 4}
    recommended = sorted(live, key=lambda c: (order.get(c.status, 5), -(c.score or 0)))[:RECOMMENDED]
    emerging = sorted([c for c in cands if c.stage in ("emerging", "accelerating")], key=lambda c: -(c.score or 0))[:20]
    st = metrics.state_row(db).state or {}
    om = modes.own_metrics(settings)
    out: dict[str, Any] = {
        "modes": modes.summary(settings), "measurements": measurements(settings), "approve_enabled": mode == "approval",
        "automatic": "never: no mode publishes on its own", "state": {k: st.get(k) for k in ("last_run", "metrics_run", "subscribers_problem", "views_problem")},
        "tg_signals": TelegramSignalsSource(settings).status(),
        "recommended": [candidate_out(c, now, mode) for c in recommended],
        "emerging": [candidate_out(c, now, mode) for c in emerging],
        "missed": [candidate_out(c, now, mode) for c in sorted([c for c in cands if c.coverage == "missed"], key=lambda c: -(c.score or 0))[:20]],
        "opportunities": [candidate_out(c, now, mode) for c in sorted([c for c in cands if c.status in READY + ("published",)],
                                                                         key=lambda c: c.would_publish_at or c.queued_at or c.first_seen, reverse=True)[:20]],
        "excluded": [{"id": c.id, "title": c.title, "reason": c.scope_reason} for c in cands if not c.scope_ok and c.scope_reason][:20],
        "decisions": [{"at": _iso(d.at), "candidate": d.candidate_id, "kind": d.kind, "ok": d.ok, "reason": d.reason}
                      for d in db.scalars(select(PlDecision).order_by(PlDecision.id.desc()).limit(40))],
        "counts": {s: n for s, n in db.execute(select(PlCandidate.status, func.count()).group_by(PlCandidate.status)).all()},
        "own": metrics.own_records(db, now),
    }
    if om:
        out["subscribers"] = metrics.subscriber_series(db, now)
        out["lanes"] = metrics.comparison(db, now)
        out["posts"] = [{"message_id": p.message_id, "lane": p.lane, "headline": p.headline, "published_at": _iso(p.published_at),
                         "reactions": p.reactions_total, "views": p.views, "forwards": p.forwards, "snapshots": p.snapshots}
                        for p in db.scalars(select(PlPost).where(PlPost.published_at.isnot(None)).order_by(PlPost.published_at.desc()).limit(25))]
    return out


def report_lines(db: Session, now: datetime, settings: Any) -> list[str]:
    """The daily report's short section (app/terminal/dailyops), only while PULSE_MODE is not off."""
    since = now - timedelta(hours=24)
    rows = list(db.scalars(select(PlCandidate).where(PlCandidate.first_seen >= since)))
    verified = [c for c in rows if c.verified]
    would = [c for c in db.scalars(select(PlCandidate).where(PlCandidate.would_publish_at >= since))]
    queued = [c for c in db.scalars(select(PlCandidate).where(PlCandidate.queued_at >= since))]
    missed = [c for c in rows if c.coverage == "missed"]
    sub = metrics.subscriber_change(db, now) if modes.own_metrics(settings) else None
    L = [f"📡 Telegram Pulse ({modes.mode(settings)}: {len(rows)} detected, {len(verified)} verified, {len(would)} would publish, "
         f"{len(queued)} queued for approval, {len(missed)} missed)"]
    for c in sorted(would + queued, key=lambda c: -(c.score or 0))[:2]:
        L.append(f"• {c.stage or '—'} [{c.score:.0f}] {(c.draft or {}).get('text', c.title).split(chr(10))[0][:110]}")
    for c in missed[:1]:
        L.append(f"• missed: {c.title[:110]}")
    L.append(f"• channel subscribers 24 h: {sub:+d}" if sub is not None else "• channel subscribers: off until clarified (PULSE_OWN_METRICS)")
    return L
