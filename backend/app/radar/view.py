"""What the Terminal shows from the Intelligence Radar's memory: the radar's contacts and threads, one contact opened (the original story,
its sources, the thread's timeline, related developments, contradictions, its narrative), narratives and contradictions. Read only."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.newsdesk import NdEvent
from app.models.radar import RdClaim, RdContradiction, RdItem, RdNarrative, RdThread
from app.radar import entities as ent
from app.radar import narratives as nar
from app.radar.contradictions import on_record

KIND_OF = {"news": "story", "update": "update", "market": "signal", "signal": "signal", "finding": "finding", "community": "community"}


def _utc(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def _iso(t: datetime | None) -> str | None:
    t = _utc(t)
    return t.isoformat() if t else None


def has_memory(db: Session, now: datetime, hours: int) -> bool:
    return db.scalar(select(RdItem.id).where(RdItem.at >= now - timedelta(hours=hours)).limit(1)) is not None


def _item(i: RdItem) -> dict[str, Any]:
    f = i.facts or {}
    return {"key": i.key, "kind": i.kind, "lane": i.lane, "title": i.title, "source": i.source, "tier": i.tier, "url": i.url, "at": _iso(i.at),
            "sector": i.sector, "entities": [{"key": k, "name": ent.name_of(k), "type": ent.type_of(k)} for k in i.entities or []],
            "on_record": on_record(i), "hedged": bool(f.get("hedged")), "denial": bool(f.get("denial")), "thread_id": i.thread_id or None}


def _thread_card(th: RdThread, now: datetime, items: list[RdItem]) -> dict[str, Any]:
    ages = [(now - _utc(i.at)).total_seconds() / 3600 for i in items]  # type: ignore[operator]
    last24 = sum(1 for a in ages if a <= 24)
    prev = sum(1 for a in ages if 24 < a <= 72) / 2
    pace = "accelerating" if last24 >= 2 and last24 > 1.5 * max(prev, 0.5) else "fading" if last24 == 0 else "steady"
    latest = max(items, key=lambda i: _utc(i.at)) if items else None  # type: ignore[arg-type,return-value]
    return {"id": th.id, "subject": " · ".join(ent.name_of(e) for e in ent.strong(th.entities or [])[:2]) or th.title[:40], "title": th.title,
            "count": th.items_n, "kinds": sorted({KIND_OF.get(i.kind, i.kind) for i in items}), "first_h": round(max(ages, default=0), 1),
            "last_h": round(min(ages, default=0), 1), "span_h": round((_utc(th.last_at) - _utc(th.first_at)).total_seconds() / 3600, 1),  # type: ignore[operator]
            "pace": pace, "state": th.state if th.state in ("developing", "emerging") else "ongoing", "score": 0.0, "sector": th.sector,
            "latest": latest.title if latest else th.title, "ids": [i.key for i in sorted(items, key=lambda i: _utc(i.at), reverse=True)[:24]],  # type: ignore[arg-type,return-value]
            "narrative_id": th.narrative_id, "sources": th.sources_n}


def memory_view(db: Session, now: datetime) -> dict[str, Any]:
    from app.terminal import radar as v0

    items = list(db.scalars(select(RdItem).where(RdItem.at >= now - timedelta(hours=v0.WINDOW_H)).order_by(RdItem.at.desc()).limit(600)))
    blips = []
    threaded: Counter[int] = Counter(i.thread_id for i in items if i.thread_id)
    for i in items:
        kind = KIND_OF.get(i.kind, i.kind)
        age_h = (now - _utc(i.at)).total_seconds() / 3600  # type: ignore[operator]
        weight = {0: 0.8, 1: 0.6, 2: 0.4}.get(i.tier, 0.3) + (0.2 if threaded.get(i.thread_id or -1, 0) >= 3 else 0)
        blips.append({"id": i.key, "kind": kind, "title": i.title, "at": _iso(i.at), "age_h": round(max(0.0, age_h), 2), "sector": i.sector,
                      "subjects": [ent.name_of(k) for k in ent.strong(i.entities or [])[:3]], "weight": round(min(1.0, weight), 3),
                      "r": v0._radius(age_h), "angle": v0._angle(i.sector, i.key), "lane": i.lane, "thread": threaded.get(i.thread_id or -1, 0) >= 2,
                      "thread_id": i.thread_id or None, "url": i.url})
    blips = blips[:300]
    tids = [t for t, n in threaded.most_common(60) if n >= 2]
    threads = []
    for th in db.scalars(select(RdThread).where(RdThread.id.in_(tids))):
        its = [i for i in items if i.thread_id == th.id]
        card = _thread_card(th, now, its)
        card["score"] = round(len(card["kinds"]) * 2 + len(its) ** 0.5 + (1.5 if card["pace"] == "accelerating" else 0) + (1 if th.state == "developing" else 0), 2)
        threads.append(card)
    threads.sort(key=lambda t: (-t["score"], t["last_h"]))
    counts = Counter(b["kind"] for b in blips)
    narr = list(db.scalars(select(RdNarrative).where(RdNarrative.state != "fading").order_by(RdNarrative.confidence.desc()).limit(5)))
    cx = Counter(c for (c,) in db.execute(select(RdContradiction.status).where(RdContradiction.created_at >= now - timedelta(days=7))))
    return {"now": now.isoformat(), "window_h": v0.WINDOW_H, "rings_h": v0.RINGS_H, "sectors": [{"key": k, "label": v} for k, v in v0.SECTORS],
            "kinds": v0.KIND_LABEL, "blips": blips, "total": len(items), "counts": dict(counts), "threads": threads[:8],
            "last_hour": sum(1 for b in blips if b["age_h"] <= 1), "mode": "memory",
            "narratives": [{"id": n.id, "title": n.title, "level": n.level, "confidence": n.confidence, "state": n.state,
                            "competitor": (n.competitor or {}).get("outcome", "pending")} for n in narr],
            "contradictions": {"confirmed": cx["confirmed"], "speculative": cx["speculative"], "pending": cx["pending"]}}


# ------------------------------------------------------------------ one contact

def _contradiction(c: RdContradiction, db: Session) -> dict[str, Any]:
    a, b = db.get(RdItem, c.a_item), db.get(RdItem, c.b_item)
    return {"id": c.id, "kind": c.kind, "status": c.status, "decided_by": c.decided_by, "why": (c.detail or {}).get("why", ""),
            "owner_note": (c.detail or {}).get("owner_note", ""), "detail": {k: v for k, v in (c.detail or {}).items() if k not in ("a", "b", "why")},
            "a": _item(a) if a else (c.detail or {}).get("a"), "b": _item(b) if b else (c.detail or {}).get("b"), "at": _iso(c.created_at),
            "thread_id": c.thread_id}


def _narrative(n: RdNarrative, full: bool = True) -> dict[str, Any]:
    out = {"id": n.id, "title": n.title, "thesis": n.thesis, "named_by": n.named_by, "state": n.state, "confidence": n.confidence, "level": n.level,
           "entities": [{"key": k, "name": ent.name_of(k)} for k in n.entities or []], "first_at": _iso(n.first_at), "discovered_at": _iso(n.discovered_at),
           "latest_at": _iso(n.latest_at), "latest": n.latest, "competitor": n.competitor or {"outcome": "pending"}, "thread_ids": n.thread_ids}
    if full:
        out.update({"evidence": n.evidence, "stats": n.stats})
    return out


def _sources_of(db: Session, i: RdItem, timeline: list[RdItem]) -> list[dict[str, Any]]:
    """The outlets and data sources behind it: the News Desk's own list when it made a decision on it, then the thread's other sources."""
    out: list[dict[str, Any]] = [{"name": i.source, "url": i.url, "at": _iso(i.at), "tier": i.tier, "original": True}]
    seen = {i.source.lower()}
    ev_id = (i.facts or {}).get("event")
    if ev_id:
        ev = db.get(NdEvent, int(ev_id))
        for s in (ev.sources if ev else []) or []:
            name = str(s.get("name") or "")
            if name and name.lower() not in seen:
                seen.add(name.lower())
                out.append({"name": name, "url": s.get("url"), "at": s.get("at"), "tier": None, "original": False})
    for t in timeline:
        if t.source.lower() not in seen and t.id != i.id:
            seen.add(t.source.lower())
            out.append({"name": t.source, "url": t.url, "at": _iso(t.at), "tier": t.tier, "original": False})
    return out[:12]


def contact(db: Session, key: str, now: datetime) -> dict[str, Any]:
    i = db.scalar(select(RdItem).where(RdItem.key == key))
    if i is None:
        return v0_contact(db, key, now)
    th = db.get(RdThread, i.thread_id) if i.thread_id else None
    timeline = list(db.scalars(select(RdItem).where(RdItem.thread_id == th.id).order_by(RdItem.at))) if th else [i]
    related: list[dict[str, Any]] = []
    if th:
        strong = ent.strong(th.entities or [])[:3]
        for other in db.scalars(select(RdThread).where(RdThread.id != th.id, RdThread.last_at >= now - timedelta(days=21))
                                .order_by(RdThread.last_at.desc()).limit(300)):
            shared = [e for e in strong if e in (other.entities or [])]
            if shared:
                related.append({"id": other.id, "title": other.title, "state": other.state, "last_at": _iso(other.last_at), "items": other.items_n,
                                "shared": [ent.name_of(e) for e in shared], "same_narrative": bool(th.narrative_id and other.narrative_id == th.narrative_id)})
        related.sort(key=lambda r: (not r["same_narrative"], -len(r["shared"]), r["last_at"] or ""), reverse=False)
    cx = list(db.scalars(select(RdContradiction).where(or_(RdContradiction.a_item == i.id, RdContradiction.b_item == i.id,
                                                           RdContradiction.thread_id == (th.id if th else -1))).order_by(RdContradiction.id.desc()).limit(10)))
    narrative = db.get(RdNarrative, th.narrative_id) if th and th.narrative_id else None
    return {"mode": "memory", "item": _item(i), "sources": _sources_of(db, i, timeline),
            "thread": None if th is None else {"id": th.id, "title": th.title, "state": th.state, "first_at": _iso(th.first_at), "last_at": _iso(th.last_at),
                                                "items": th.items_n, "sources": th.sources_n, "lead": th.lead, "changes": th.changes,
                                                "entities": [ent.name_of(e) for e in th.entities or []]},
            "timeline": [{**_item(t), "this": t.id == i.id} for t in timeline[-40:]],
            "developments": [c for c in (th.changes if th else [])][-10:],
            "related": related[:6], "contradictions": [_contradiction(c, db) for c in cx],
            "narrative": _narrative(narrative, full=False) if narrative else None,
            "claims": [claim_out(c) for c in db.scalars(select(RdClaim).where(RdClaim.key.like(f"{i.key}:%")))]}


def v0_contact(db: Session, key: str, now: datetime) -> dict[str, Any]:
    """Before the memory has the item (radar preview data): the source row itself, and the items sharing its subjects this week."""
    from app.models.benchmark import EdSignal
    from app.models.community import CommunityTopic
    from app.models.findings import TmFinding
    from app.terminal import radar as v0

    kind, _, rid = key.partition(":")
    rid = rid.split(":")[0]
    if not rid.isdigit():
        raise LookupError("no such contact")
    row: Any = {"event": NdEvent, "signal": EdSignal, "finding": TmFinding, "community": CommunityTopic}.get(kind)
    obj = db.get(row, int(rid)) if row else None
    if obj is None:
        raise LookupError("no such contact")
    items = v0.collect(db, now)
    me = next((x for x in items if x["id"] == key), None)
    subjects = set(me["subjects"]) if me else set()
    timeline = sorted([x for x in items if subjects & set(x["subjects"])] or ([me] if me else []), key=lambda x: x["at"])
    if kind == "event":
        title, url, src, at = obj.headline or obj.title, None, [{"name": s.get("name"), "url": s.get("url"), "at": s.get("at"), "tier": None,
                                                                 "original": n == 0} for n, s in enumerate(obj.sources or [])], obj.first_seen
        url = (obj.sources or [{}])[0].get("url") if obj.sources else None
    elif kind == "signal":
        title, url, src, at = obj.title, obj.url, [{"name": obj.source, "url": obj.url, "at": _iso(obj.at), "tier": 0, "original": True}], obj.at
    elif kind == "finding":
        title, url, src, at = obj.headline, None, [{"name": s, "url": None, "at": None, "tier": None, "original": True} for s in obj.sources or []], obj.found_at
    else:
        title, url, src, at = obj.name, None, [{"name": "Community", "url": None, "at": None, "tier": 3, "original": True}], obj.last_seen_at
    item = {"key": key, "kind": kind, "lane": (me or {}).get("lane", ""), "title": title, "source": src[0]["name"] if src else kind, "tier": None,
            "url": url, "at": _iso(at), "sector": (me or {}).get("sector", "other"), "entities": [{"key": s, "name": s, "type": ""} for s in subjects],
            "on_record": kind in ("event", "signal"), "hedged": False, "denial": False, "thread_id": None}
    return {"mode": "preview", "item": item, "sources": src[:12], "thread": None,
            "timeline": [{"key": x["id"], "kind": x["kind"], "lane": x.get("lane", ""), "title": x["title"], "source": "", "tier": None, "url": x.get("url"),
                          "at": x["at"], "sector": x["sector"], "entities": [], "on_record": None, "hedged": False, "denial": False, "thread_id": None,
                          "this": x["id"] == key} for x in timeline[-40:]],
            "developments": [], "related": [], "contradictions": [], "narrative": None, "claims": []}


# ------------------------------------------------------------------ narratives and contradictions

def narratives_view(db: Session, now: datetime) -> dict[str, Any]:
    rows = list(db.scalars(select(RdNarrative).where(RdNarrative.latest_at >= now - timedelta(days=30))))
    order = {"emerging": 0, "active": 1, "fading": 2}
    rows.sort(key=lambda n: (order.get(n.state, 3), -n.confidence))
    return {"narratives": [_narrative(n) for n in rows[:40]], "scoreboard": nar.scoreboard(db, now)}


def contradictions_view(db: Session, now: datetime) -> dict[str, Any]:
    out: dict[str, list[dict[str, Any]]] = {"confirmed": [], "speculative": [], "pending": [], "dismissed": []}
    for c in db.scalars(select(RdContradiction).where(RdContradiction.created_at >= now - timedelta(days=30)).order_by(RdContradiction.id.desc()).limit(200)):
        if len(out.setdefault(c.status, [])) < 40:
            out[c.status].append(_contradiction(c, db))
    return out


# ------------------------------------------------------------------ R4: claims and track records

def claim_out(c: RdClaim) -> dict[str, Any]:
    from app.radar import claims

    return {"id": c.id, "kind": c.kind, "speaker": c.speaker, "speaker_key": c.speaker_key, "claim": c.claim, "status": c.status,
            "label": claims.LABEL.get(c.status, c.status), "asset": c.asset, "comparator": c.comparator, "value": c.value, "unit": c.unit,
            "deadline": _iso(c.deadline), "deadline_text": c.deadline_text, "made_at": _iso(c.made_at), "source": c.source, "hedged": c.hedged,
            "extracted_by": c.extracted_by, "resolved_at": _iso(c.resolved_at), "baseline": c.baseline,
            "resolution": {k: v for k, v in (c.resolution or {}).items() if k != "asked_items"}, "evidence": c.evidence, "significant": c.significant,
            "finding_id": c.finding_id, "subject": [ent.name_of(k) for k in c.subject or []]}


def claims_view(db: Session, now: datetime) -> dict[str, Any]:
    from app.radar import claims

    rows = list(db.scalars(select(RdClaim).where(RdClaim.status != "dismissed").order_by(RdClaim.made_at.desc()).limit(500)))
    open_ = sorted((c for c in rows if c.status == "open"), key=lambda c: (_utc(c.deadline) is None, _utc(c.deadline) or now))
    overdue = [c for c in rows if c.status == "overdue"]
    delayed = sorted((c for c in rows if c.status == "delayed"), key=lambda c: (_utc(c.deadline) is None, _utc(c.deadline) or now))
    settled = sorted((c for c in rows if c.status in ("fulfilled", "partially_fulfilled", "cancelled", "contradicted", "unresolved")),
                     key=lambda c: _utc(c.resolved_at) or now, reverse=True)
    speakers = Counter(c.speaker_key for c in rows)
    records = [claims.record(db, k) for k, _ in speakers.most_common(12)]
    records.sort(key=lambda r: (-r["settled"], -r["claims"]))
    return {"open": [claim_out(c) for c in open_[:40]], "delayed": [claim_out(c) for c in delayed[:40]], "overdue": [claim_out(c) for c in overdue[:40]], "settled": [claim_out(c) for c in settled[:40]],
            "counts": dict(Counter(c.status for c in rows)), "records": records, "labels": claims.LABEL, "min_record": claims.MIN_RECORD}


def speaker_view(db: Session, speaker_key: str) -> dict[str, Any]:
    from app.radar import claims

    rows = list(db.scalars(select(RdClaim).where(RdClaim.speaker_key == speaker_key).order_by(RdClaim.made_at.desc()).limit(200)))
    if not rows:
        raise LookupError("no claims by this speaker")
    return {**claims.record(db, speaker_key), "history": [claim_out(c) for c in rows]}
