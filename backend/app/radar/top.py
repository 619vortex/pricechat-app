"""Top intelligence: every kind of radar finding in ONE list, ranked by its value to traders and investors (owner, 2026-12-01: "Rank every
intelligence finding by its actual value" and "Make the most valuable intelligence immediately visible").

Kinds: exclusives (on-record, market-relevant, no benchmark desk carried them), real developments in a story, narratives gaining pace,
early signals being watched, settled claims, confirmed contradictions, verified viral stories and findings waiting for the owner.
Each gets value.py's score of its own evidence, plus a little for what the kind adds (a confirmed contradiction, an early lead); one line
each on why it matters, and a link to open it. Nothing here publishes.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.findings import TmFinding
from app.models.radar import RdClaim, RdContradiction, RdEarly, RdItem, RdNarrative, RdThread, RdViral
from app.radar import value

FIRST_REPORT_MIN = 60.0
TOP_MIN = 40.0  # medium and above: the value levels own definition, not a number tuned to a replay
KIND_LABEL = {"first_report": "First report", "exclusive": "Exclusive", "development": "Development", "narrative": "Narrative", "early": "Early signal", "claim": "Claim settled",
              "contradiction": "Contradiction", "viral": "Viral, verified", "finding": "Finding"}


def _utc(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def _iso(t: datetime | None) -> str | None:
    t = _utc(t)
    return t.isoformat() if t else None


def _items(db: Session, ids: list[int]) -> list[RdItem]:
    ids = [i for i in ids if i][:12]
    return list(db.scalars(select(RdItem).where(RdItem.id.in_(ids)))) if ids else []


def rank(db: Session, now: datetime, briefing_missing: list[dict[str, Any]] | None = None, limit: int = 10) -> list[dict[str, Any]]:
    since = now - timedelta(hours=24)
    out: list[dict[str, Any]] = []
    used_threads: set[int] = set()
    for m in briefing_missing or []:
        out.append({"kind": "exclusive", "title": m["title"], "value": m["value"], "level": m["value_level"], "why": m["why_it_matters"][:3],
                    "at": m["first_at"], "open": {"thread": m["thread"], "key": m.get("key")}, "sources": m.get("sources", [])})
        used_threads.add(m["thread"])
    for t in db.scalars(select(RdThread).where(RdThread.last_at >= since)):
        ch = [c for c in t.changes or [] if c.get("at", "") >= since.isoformat()[:19]]
        if not ch or t.id in used_threads:
            continue
        its = list(db.scalars(select(RdItem).where(RdItem.thread_id == t.id).order_by(RdItem.at.desc()).limit(30)))
        v = value.of_items(its, t.title)
        out.append({"kind": "development", "title": f"{t.title}: {ch[-1]['what']}", "value": v["score"], "level": v["level"], "why": v["reasons"][:3],
                    "at": ch[-1]["at"], "open": {"thread": t.id}, "sources": sorted({i.source for i in its})[:4]})
        used_threads.add(t.id)
    # a single on-record report that is already valuable (a bankruptcy, a big move, a sanction): shown at once, marked unconfirmed, instead of
    # waiting for a second source (out-of-sample replay: most missed important stories were single reports)
    for it in db.scalars(select(RdItem).where(RdItem.at >= now - timedelta(hours=6), RdItem.kind == "news", RdItem.tier <= 1).order_by(RdItem.at.desc()).limit(150)):
        if it.thread_id and it.thread_id in used_threads:
            continue
        th = db.get(RdThread, it.thread_id) if it.thread_id else None
        if th is not None and th.sources_n >= 2:
            continue  # corroborated stories come in as developments or exclusives
        v = value.score(it.title, sources=1, on_record=1, primary=it.tier == 0, entities=it.entities or [], sector=it.sector,
                        hedged=bool((it.facts or {}).get("hedged")))
        if v["score"] < FIRST_REPORT_MIN:
            continue
        out.append({"kind": "first_report", "title": it.title, "value": round(v["score"] - 5, 1), "level": v["level"],
                    "why": ["one source so far, unconfirmed"] + v["reasons"][:2], "at": _iso(it.at), "open": {"key": it.key, "thread": it.thread_id or None},
                    "sources": [it.source]})
        if it.thread_id:
            used_threads.add(it.thread_id)
    for n in db.scalars(select(RdNarrative).where(RdNarrative.state != "fading")):
        if not ((n.stats or {}).get("momentum") == "rising" or _utc(n.discovered_at) >= since):  # type: ignore[operator]
            continue
        v = value.of_items(_items(db, [e.get("item") for e in n.evidence or []]))
        sc = round(0.7 * v["score"] + 30 * n.confidence, 1)
        out.append({"kind": "narrative", "title": n.title, "value": sc, "level": "high" if sc >= 60 else "medium" if sc >= 40 else "low",
                    "why": [f"{n.level} confidence, {(n.stats or {}).get('sources', '?')} sources"] + v["reasons"][:2], "at": _iso(n.latest_at), "open": {"narrative": n.id}})
    for w in db.scalars(select(RdEarly).where(RdEarly.status == "watching", RdEarly.detected_at >= now - timedelta(hours=72))):
        v = value.of_items(_items(db, [e.get("item") for e in w.evidence or []]))
        sc = round(v["score"] + 8 * w.strength, 1)  # early signals proved the strongest part out of sample (0 noise)
        out.append({"kind": "early", "title": w.title, "value": sc, "level": "high" if sc >= 60 else "medium" if sc >= 40 else "low",
                    "why": [w.why[:120]] + v["reasons"][:2], "at": _iso(w.detected_at), "open": {"signal": w.id}})
    for c in db.scalars(select(RdClaim).where(RdClaim.resolved_at >= since, RdClaim.significant.is_(True))):
        out.append({"kind": "claim", "title": f"{c.speaker}: {c.claim[:140]} · {c.status.replace('_', ' ')}", "value": 62.0, "level": "high",
                    "why": ["a significant public claim settled", str((c.resolution or {}).get("why") or "")[:100]], "at": _iso(c.resolved_at), "open": {"claim": c.id}})
    for x in db.scalars(select(RdContradiction).where(RdContradiction.status == "confirmed", RdContradiction.updated_at >= since)):
        out.append({"kind": "contradiction", "title": f"{(x.detail or {}).get('a', {}).get('title', '')[:90]} / {(x.detail or {}).get('b', {}).get('title', '')[:90]}",
                    "value": 58.0, "level": "medium", "why": [str((x.detail or {}).get("why") or "two on-record reports cannot both be true")[:120]],
                    "at": _iso(x.updated_at), "open": {"thread": x.thread_id}})
    for p in db.scalars(select(RdViral).where(RdViral.last_seen >= since).order_by(RdViral.score.desc()).limit(20)):
        if (p.verification or {}).get("status") != "verified":
            continue
        v = value.score(p.story or p.text, entities=p.entities or [], sector=p.sector)
        out.append({"kind": "viral", "title": p.story or p.text, "value": v["score"], "level": v["level"], "why": ["verified against on-record sources"] + v["reasons"][:2],
                    "at": _iso(p.last_seen), "open": {"post": p.id}})
    for f in db.scalars(select(TmFinding).where(TmFinding.status == "pending", TmFinding.found_at >= now - timedelta(hours=48)).order_by(TmFinding.score.desc()).limit(10)):
        v = value.score(f.headline, sector="other")
        sc = round(max(v["score"], min(100.0, f.score)), 1)
        out.append({"kind": "finding", "title": f.headline, "value": sc, "level": "high" if sc >= 60 else "medium" if sc >= 40 else "low",
                    "why": [f"{f.kind} finding, waiting for your approval"] + v["reasons"][:2], "at": _iso(f.found_at), "open": {"finding": f.id}})
    # the same finding recomputed on a later day (production 2026-12-01: "best HYPE +159%, worst APT −77.3%" and "+167%, −76.7%" both in the
    # top ten): only the newest of findings that differ only in their numbers
    seen: set[str] = set()
    kept = []
    for r in sorted(out, key=lambda r: r.get("at") or "", reverse=True):
        if r["kind"] == "finding":
            shape = re.sub(r"[−+\-]?\d[\d.,]*%?", "#", r["title"])
            if shape in seen:
                continue
            seen.add(shape)
        kept.append(r)
    out = kept
    for r in out:
        r["label"] = KIND_LABEL[r["kind"]]
    out = [r for r in out if r["value"] >= TOP_MIN]  # a quiet day shows fewer items, never filler
    out.sort(key=lambda r: (-r["value"], r.get("at") or ""))
    return out[:limit]
