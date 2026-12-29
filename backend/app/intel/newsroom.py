"""The shadow newsroom's one read (2026-12-19): proposed posts, what was read and left out, open investigations, the watch's health and its
latency. Reads only. Used by the local page (scripts/intel_newsroom.py) and by Admin (GET /intel/investigations/newsroom)."""

from __future__ import annotations

import html
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.intel import wirejobs as WJ
from app.models.exchange import ExSetting
from app.models.investigations import InvCase, InvDraft, InvStep


def _iso(t: datetime | None) -> str | None:
    return None if t is None else (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).isoformat()


def evidence(finding: dict[str, Any] | None) -> dict[str, Any]:
    """What a story rests on, for the page: its source, the figures it was told from and the editorial gate's checks."""
    f = finding or {}
    ev = {k: v for k, v in (f.get("evidence") or {}).items() if isinstance(v, (str, int, float, bool)) or k in ("people", "record")}
    checks = [{"name": c.get("name"), "ok": bool(c.get("ok")), "note": c.get("note") or ""} for c in ((f.get("editorial") or {}).get("checks") or [])]
    return {"source_url": f.get("url") or "", "evidence": ev, "checks": checks, "gate": (f.get("editorial") or {}).get("decision") or ""}


def snapshot(db: Session, settings: Any = None, now: datetime | None = None, *, posts: int = 120) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    state = {k: dict(r.value or {}) if (r := db.get(ExSetting, WJ.KEY[k])) is not None else {} for k in WJ.KEY}
    out: list[dict[str, Any]] = []
    cols = (InvDraft.id, InvDraft.body, InvDraft.headline, InvDraft.licence, InvDraft.blocked_by, InvDraft.chart_meta, InvDraft.review, InvDraft.review_reason, InvDraft.created_at, InvDraft.verified, InvDraft.writer,
            InvDraft.chart_png.isnot(None).label("pic"), InvCase.id.label("case_id"), InvCase.origin, InvCase.question, InvCase.finding)
    from app.intel import desk

    for r in db.execute(select(*cols).join(InvCase, InvCase.id == InvDraft.case_id).where(InvDraft.verified.is_(True)).order_by(InvDraft.id.desc()).limit(posts)):
        m = r.chart_meta or {}
        out.append({"id": r.id, "case": r.case_id, "from": "wire" if r.origin == "wire" else "investigation", "text": r.body or r.headline, "label": m.get("label") or "", "picture": bool(r.pic),
                    "picture_kind": m.get("kind") or "", "why": m.get("why") or "", "url": m.get("url") or "", "event_at": m.get("event_at"), "found_at": m.get("found_at"),
                    "drafted_at": m.get("drafted_at") or _iso(r.created_at), "live": bool(m.get("live")), "publishable": r.licence == "publishable", "blocked_by": r.blocked_by or [],
                    "review": r.review, "writer": r.writer, "market": m.get("market"), "kind": m.get("kind_of_news") or "", "desk": {k: v for k, v in (m.get("desk") or {}).items() if k != "features"}, "reason": r.review_reason,
                    **evidence(r.finding)})
    cases = []
    for c in db.scalars(select(InvCase).where(InvCase.origin != "wire").order_by(InvCase.opened_at.desc()).limit(30)):
        steps = list(db.scalars(select(InvStep).where(InvStep.case_id == c.id).order_by(InvStep.n)))
        cases.append({"id": c.id, "question": c.question, "status": c.status, "verdict": c.verdict, "confidence": c.confidence, "opened_at": _iso(c.opened_at), "concluded_at": _iso(c.concluded_at),
                      "planner": c.planner, "cause": str((c.catalyst or {}).get("name") or (c.catalyst or {}).get("title") or ""), "error": c.error or "",
                      "steps": [{"kind": s.kind, "tool": s.tool, "ok": s.ok, "summary": s.summary} for s in steps][-8:]})
    counts = {k: n for k, n in db.execute(select(InvCase.status, func.count()).where(InvCase.origin != "wire").group_by(InvCase.status))}
    both = (state["docs"], state["slow"], state["crypto"], state["discover"])
    queue = [x for s in both for x in (s.get("queue") or {}).values()]
    left = sorted((x for s in both for x in (s.get("left") or [])), key=lambda x: x["read_at"], reverse=True)
    lanes = [{"lane": lane, "every": LANE[lane], **{k: h.get(k) for k in ("ok_at", "fails", "error", "seconds")}} for s in state.values() for lane, h in (s.get("lanes") or {}).items()]
    return {"now": now.isoformat(), "posts": out, "left": left[:80],
            "waiting": [{"title": x["title"], "feed": x["feed"], "at": x["at"], "found": x["found"]} for x in queue][:40],
            "investigations": cases, "case_counts": counts, "lanes": lanes, "venues": (state["fast"].get("venues") or {}), "feed_errors": {**(state["docs"].get("errors") or {}), **(state["crypto"].get("errors") or {})},
            "feeds": sum(len(state[k].get("feeds") or {}) for k in ("docs", "crypto")), "leads": [{**x, "title": html.unescape(str(x.get("title") or ""))} for x in reversed(state["crypto"].get("leads") or [])][:40],
            "watch": {k: s.get("passes") or {} for k, s in state.items()}, "latency": WJ.latency(db, now, 24), "memory": desk.progress(db, now), "sources": sources(db, settings, now),
            "drafts_today": db.scalar(select(func.count()).select_from(InvDraft).where(InvDraft.created_at >= now - timedelta(hours=24))) or 0}


def sources(db: Session, settings: Any, now: datetime) -> list[dict[str, Any]]:
    """Where the last week's stories came from, and whether each source's terms let them be published."""
    from app.datasources import licence
    from app.growth.sources import SOURCES

    from app.intel import official as OF

    press = {f.licence: f"{f.name}, announcements" for f in reversed(OF.FEEDS) if f.licence.startswith("rss:")}
    n: dict[str, list[int]] = {}
    for meta, trig in db.execute(select(InvDraft.blocked_by, InvCase.stages).join(InvCase, InvCase.id == InvDraft.case_id).where(InvDraft.created_at >= now - timedelta(days=7), InvCase.origin == "wire")):
        for k in filter(None, str(((trig or {}).get("observe") or {}).get("note") or "").split(", ")):
            x = n.setdefault(k, [0, 0])
            x[0] += 1
            x[1] += k in (meta or [])
    return [{"key": k, "name": SOURCES[k].label if k in SOURCES else press.get(k) or k.replace("rss:", ""), "stories": a, "cleared": licence.allowed(k, "publish", settings)} for k, (a, _) in sorted(n.items(), key=lambda kv: -kv[1][0])]


LANE = {lane: every for lanes in WJ.LANES.values() for lane, every in lanes.items()}
__all__ = ["snapshot"]
