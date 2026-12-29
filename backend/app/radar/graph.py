"""R7 of the Intelligence Radar: the Financial Knowledge Graph (owner, 2026-12-01 overnight brief).

Nodes are the radar's entities (rd_entities: assets, companies, institutions, countries, themes) plus the people who make claims
(person:<Name>, from the claim tracker). Edges (rd_edges) connect two entities and say how: named together in one report (comention), in
one developing story (thread), in one narrative (narrative), or one making a claim about the other (claim). They are built incrementally
from the radar's memory, so nothing is read twice and nothing is sent to a model.

profile()     everything Terminal knows about one entity: its history, developments, narratives, claims and track record, early signals,
              viral posts, contradictions and the entities around it, each traceable to its evidence;
connections() relationships between seemingly unrelated stories: active developing stories that share no named entity but whose
              entities are strongly connected (an Iran story and an oil story, via Iran-Oil), with the edge's own evidence.
Internal: nothing here is published.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from itertools import combinations
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.radar import RdClaim, RdContradiction, RdEarly, RdEdge, RdEntity, RdItem, RdNarrative, RdThread, RdViral
from app.radar import entities as ent

STRONG_EDGE = 3  # reports naming both, at least, for a "strong" relationship
EXAMPLES = 4


def _utc(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def _pair(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a < b else (b, a)


def _bump(db: Session, a: str, b: str, kind: str, at: datetime, example: dict[str, Any] | None, cache: dict[tuple[str, str], RdEdge]) -> None:
    if a == b:
        return
    key = _pair(a, b)
    e = cache.get(key) or db.scalar(select(RdEdge).where(RdEdge.a == key[0], RdEdge.b == key[1]))
    if e is None:
        e = RdEdge(a=key[0], b=key[1], weight=0.0, count=0, kinds={}, first_at=at, last_at=at, examples=[])
        db.add(e)
    cache[key] = e
    e.count += 1
    e.weight = round(e.weight + {"comention": 1.0, "thread": 0.5, "narrative": 2.0, "claim": 1.5}.get(kind, 1.0), 2)
    e.kinds = {**(e.kinds or {}), kind: int((e.kinds or {}).get(kind, 0)) + 1}
    e.first_at = min(_utc(e.first_at), at)  # type: ignore[type-var]
    e.last_at = max(_utc(e.last_at), at)  # type: ignore[type-var]
    if example:
        e.examples = ([example] + [x for x in (e.examples or []) if x.get("key") != example.get("key")])[:EXAMPLES]


def build(db: Session, now: datetime) -> dict[str, int]:
    """New items since the last pass (co-mentions), new narratives and claims: each counted once (watermarks in radar.state)."""
    from app.radar import memory

    st, s = memory._state(db, now)
    g = dict(s.get("graph") or {})
    cache: dict[tuple[str, str], RdEdge] = {}
    n = Counter()
    for it in db.scalars(select(RdItem).where(RdItem.id > int(g.get("item", 0))).order_by(RdItem.id).limit(2000)):
        g["item"] = it.id
        if it.kind == "market":
            continue  # the desk's hourly market data names the same exchanges every hour: a reading, not a relationship (replay 11-16..23)
        keys = list(dict.fromkeys(it.entities or []))[:6]
        strong = set(ent.strong(keys))
        ex = {"key": it.key, "title": it.title, "source": it.source, "at": _utc(it.at).isoformat(), "url": it.url}  # type: ignore[union-attr]
        for a, b in combinations(keys, 2):
            if a in strong or b in strong:
                _bump(db, a, b, "comention", _utc(it.at), ex, cache)  # type: ignore[arg-type]
                n["comention"] += 1
    done_n = set(g.get("narratives") or [])
    for nar in db.scalars(select(RdNarrative)):
        if nar.id in done_n:
            continue
        done_n.add(nar.id)
        ex = {"key": f"narrative:{nar.id}", "title": nar.title, "source": "narrative", "at": _utc(nar.discovered_at).isoformat(), "url": None}  # type: ignore[union-attr]
        for a, b in combinations(list(dict.fromkeys(nar.entities or [])), 2):
            _bump(db, a, b, "narrative", _utc(nar.discovered_at), ex, cache)  # type: ignore[arg-type]
            n["narrative"] += 1
    g["narratives"] = sorted(done_n)[-2000:]
    for c in db.scalars(select(RdClaim).where(RdClaim.id > int(g.get("claim", 0))).order_by(RdClaim.id)):
        g["claim"] = c.id
        ex = {"key": (c.source or {}).get("key"), "title": c.claim, "source": (c.source or {}).get("name"), "at": _utc(c.made_at).isoformat(), "url": (c.source or {}).get("url")}  # type: ignore[union-attr]
        for sub in (c.subject or [])[:4]:
            _bump(db, c.speaker_key, sub, "claim", _utc(c.made_at), ex, cache)  # type: ignore[arg-type]
            n["claim"] += 1
    s["graph"] = g
    memory._save(st, s, now)
    db.commit()
    return dict(n)


# ------------------------------------------------------------------ reading the graph

def prune(db: Session, now: datetime) -> int:
    """Relationships not seen for a year that were only ever weak (under STRONG_EDGE) go; strong ones stay as history (audit 2026-12-01:
    the edge table had no retention)."""
    old = list(db.scalars(select(RdEdge).where(RdEdge.last_at < now - timedelta(days=365), RdEdge.count < STRONG_EDGE)))
    for e in old:
        db.delete(e)
    db.commit()
    return len(old)


def neighbours(db: Session, key: str, limit: int = 12) -> list[dict[str, Any]]:
    rows = db.scalars(select(RdEdge).where(or_(RdEdge.a == key, RdEdge.b == key)).order_by(RdEdge.weight.desc()).limit(limit))
    out = []
    for e in rows:
        other = e.b if e.a == key else e.a
        out.append({"key": other, "name": ent.name_of(other), "type": ent.type_of(other), "weight": e.weight, "count": e.count, "kinds": e.kinds,
                    "first_at": _utc(e.first_at).isoformat(), "last_at": _utc(e.last_at).isoformat(), "examples": e.examples or []})  # type: ignore[union-attr]
    return out


def directory(db: Session, now: datetime, q: str = "", limit: int = 40) -> list[dict[str, Any]]:
    """Entities by recent attention (mentions in the last 7 days), or matching a search."""
    since = now - timedelta(days=7)
    rows = list(db.scalars(select(RdEntity).order_by(RdEntity.last_at.desc()).limit(600)))
    from app.models.radar import RdMention

    counts = dict(db.execute(select(RdMention.entity_id, func.count()).where(RdMention.at >= since).group_by(RdMention.entity_id)).all())
    needle = q.strip().lower()
    out = []
    for e in rows:
        if needle and needle not in e.name.lower() and needle not in e.key.lower():
            continue
        out.append({"key": e.key, "name": e.name, "type": e.type, "mentions": e.mentions, "mentions_7d": int(counts.get(e.id, 0)),
                    "first_at": _utc(e.first_at).isoformat(), "last_at": _utc(e.last_at).isoformat()})  # type: ignore[union-attr]
    if needle:
        speakers = db.execute(select(RdClaim.speaker_key, RdClaim.speaker, func.count()).where(RdClaim.speaker_key.like("person:%"))
                              .group_by(RdClaim.speaker_key, RdClaim.speaker)).all()
        out += [{"key": k, "name": nm, "type": "person", "mentions": int(c), "mentions_7d": 0, "first_at": None, "last_at": None}
                for k, nm, c in speakers if needle in nm.lower()]
    out.sort(key=lambda e: (-e["mentions_7d"], -e["mentions"]))
    return out[:limit]


def profile(db: Session, key: str, now: datetime) -> dict[str, Any]:
    from app.radar import claims as cl
    from app.radar import view

    e = db.scalar(select(RdEntity).where(RdEntity.key == key))
    speaker_claims = list(db.scalars(select(RdClaim).where(RdClaim.speaker_key == key).order_by(RdClaim.made_at.desc()).limit(40)))
    if e is None and not speaker_claims:
        raise LookupError("Terminal knows nothing about this entity yet")
    since = now - timedelta(days=30)
    items = [i for i in db.scalars(select(RdItem).where(RdItem.at >= now - timedelta(days=180)).order_by(RdItem.at.desc()).limit(4000))
             if key in (i.entities or [])]
    per_day = Counter(_utc(i.at).date().isoformat() for i in items if _utc(i.at) >= since)  # type: ignore[operator,union-attr]
    threads = [t for t in db.scalars(select(RdThread).order_by(RdThread.last_at.desc()).limit(1500)) if key in (t.entities or [])]
    developments = sorted(({**c, "thread": t.id, "thread_title": t.title} for t in threads for c in (t.changes or [])), key=lambda c: c.get("at", ""), reverse=True)
    narratives = [n for n in db.scalars(select(RdNarrative).order_by(RdNarrative.latest_at.desc()).limit(300)) if key in (n.entities or [])]
    about = [c for c in db.scalars(select(RdClaim).order_by(RdClaim.made_at.desc()).limit(1500)) if key in (c.subject or []) and c.speaker_key != key][:20]
    early = [w for w in db.scalars(select(RdEarly).order_by(RdEarly.detected_at.desc()).limit(500)) if key in (w.subject or [])][:12]
    tids = {t.id for t in threads}
    cx = list(db.scalars(select(RdContradiction).where(RdContradiction.thread_id.in_(tids)).order_by(RdContradiction.id.desc()).limit(10))) if tids else []
    vir = [v for v in db.scalars(select(RdViral).where(RdViral.last_seen >= now - timedelta(days=7)).order_by(RdViral.score.desc()).limit(500))
           if key in (v.entities or [])][:8]
    from app.radar import early as early_mod
    from app.radar import viral as viral_mod

    rec = cl.record(db, key) if speaker_claims else None
    return {
        "key": key, "name": e.name if e else (speaker_claims[0].speaker if speaker_claims else ent.name_of(key)), "type": e.type if e else ent.type_of(key),
        "first_at": _utc(e.first_at).isoformat() if e else None, "last_at": _utc(e.last_at).isoformat() if e else None,  # type: ignore[union-attr]
        "mentions": e.mentions if e else len(speaker_claims), "mentions_30d": sum(per_day.values()),
        "activity": [{"day": d, "items": per_day[d]} for d in sorted(per_day)],
        "sectors": dict(Counter(i.sector for i in items).most_common(3)),
        # news first: the desk's hourly market data would otherwise fill the list (replay: 15 liquidation readings for Binance)
        "latest": [view._item(i) for i in ([i for i in items if i.kind != "market"] + [i for i in items if i.kind == "market"][:3])[:15]],
        "developments": developments[:15],
        "threads": [{"id": t.id, "title": t.title, "state": t.state, "items": t.items_n, "last_at": _utc(t.last_at).isoformat()} for t in threads[:10]],  # type: ignore[union-attr]
        "narratives": [view._narrative(n, full=False) for n in narratives[:8]],
        "claims_by": [view.claim_out(c) for c in speaker_claims[:12]], "track_record": rec,
        "claims_about": [view.claim_out(c) for c in about],
        "early_signals": [early_mod.out(w) for w in early],
        "contradictions": [view._contradiction(c, db) for c in cx],
        "viral": [viral_mod.out(v) for v in vir],
        "related": neighbours(db, key),
    }


def connections(db: Session, now: datetime, limit: int = 10) -> list[dict[str, Any]]:
    """Active stories that look unrelated (no named entity in common) but whose entities are strongly connected in the graph."""
    active = [t for t in db.scalars(select(RdThread).where(RdThread.last_at >= now - timedelta(hours=72), RdThread.items_n >= 2)
                                    .order_by(RdThread.last_at.desc()).limit(80))]
    strong_of = {t.id: set(ent.strong(t.entities or [])[:3]) for t in active}
    edge_cache: dict[tuple[str, str], RdEdge | None] = {}

    def edge(a: str, b: str) -> RdEdge | None:
        k = _pair(a, b)
        if k not in edge_cache:
            edge_cache[k] = db.scalar(select(RdEdge).where(RdEdge.a == k[0], RdEdge.b == k[1]))
        return edge_cache[k]

    mentions = {e.key: max(1, e.mentions) for e in db.scalars(select(RdEntity))}
    out = []
    used: set[int] = set()
    for t1, t2 in combinations(active, 2):
        s1, s2 = strong_of[t1.id], strong_of[t2.id]
        if not s1 or not s2 or s1 & s2 or t1.id in used or t2.id in used:
            continue
        # between the two stories' MAIN subjects, through a relationship specific to them (not two big countries named together in
        # everything: replay, China-Russia linked an Nvidia spy story to every Ukraine story); each story once
        a, b = (t1.entities or [None])[0], (t2.entities or [None])[0]
        if a not in s1 or b not in s2:
            continue
        e = edge(a, b)
        best = (a, b, e) if e is not None and e.count >= STRONG_EDGE and e.count / min(mentions.get(a, 1), mentions.get(b, 1)) >= 0.2 else None
        if best:
            a, b, e = best
            out.append({"a": {"id": t1.id, "title": t1.title, "state": t1.state}, "b": {"id": t2.id, "title": t2.title, "state": t2.state},
                        "via": {"from": ent.name_of(a), "to": ent.name_of(b), "from_key": a, "to_key": b, "weight": e.weight, "count": e.count,
                                "kinds": e.kinds, "examples": (e.examples or [])[:2]},
                        "why": f"{ent.name_of(a)} and {ent.name_of(b)} were named together in {e.count} reports"})
            used.update((t1.id, t2.id))
    out.sort(key=lambda c: -c["via"]["weight"])
    return out[:limit]
