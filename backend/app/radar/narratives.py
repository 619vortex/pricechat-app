"""R2 of the Intelligence Radar: narratives (owner, 2026-12-01: "Give each narrative a confidence level, first discovery date, latest
development and supporting evidence" and "Track which emerging narratives Terminal identified before competitors").

A narrative is a theme that runs across developing stories and days: threads that share an entity and a second subject (Bitcoin + ETF
flows, Oil + Iran, the Fed + inflation) over at least two days and three independent sources, or one entity across three threads.

Each one carries:
- confidence (0..1, low / medium / high) from independent sources, primary or official evidence, measured market data, persistence,
  breadth, and minus confirmed (or speculative) contradictions and a mostly-unverified evidence base; every part is stored;
- first_at (its earliest evidence) and discovered_at (when Terminal first identified it as a narrative);
- the latest development and up to eight pieces of supporting evidence (primary and major sources first, one per source);
- competitor: the first benchmark-desk post on it (app/terminal/benchmark tb_posts) and whether Terminal identified it before them.

Names: by rules at once; the owner's PC may rename it with a short thesis (app/radar/pc.py), checked so it adds no figure the evidence
doesn't contain. Nothing here is published.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.benchmark import TbPost
from app.models.radar import RdContradiction, RdItem, RdNarrative, RdThread
from app.radar import entities as ent
from app.radar import pc

LOOKBACK = timedelta(days=21)
MIN_DAYS = 2
MIN_SOURCES = 3
SETTLE = timedelta(hours=72)  # a narrative no desk covered within 72 h of its discovery is settled "not covered"
NAME_SYSTEM = ("You name a financial narrative from the evidence given: a short neutral title (max 90 characters) and a one- or two-sentence "
               "thesis (max 320) saying what is developing and why it matters to markets. Use only facts in the evidence. No numbers that are "
               "not in the evidence, no predictions, no advice, no hype words. Answer in JSON.")
NUM = re.compile(r"\d+(?:[.,]\d+)?")


def _utc(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def _days(items: list[RdItem]) -> int:
    return len({_utc(i.at).date() for i in items})  # type: ignore[union-attr]


def confidence(items: list[RdItem], threads: int, contradictions: list[RdContradiction]) -> tuple[float, str, dict[str, float]]:
    sources = {(i.source or i.kind).lower() for i in items if i.tier <= 2}
    parts = {
        "sources": round(0.35 * min(1.0, len(sources) / 5), 3),
        "primary": 0.20 if any(i.tier == 0 for i in items) else 0.0,
        "measured": 0.15 if any(i.kind in ("market", "signal") and (i.facts or {}).get("measured") or i.kind == "market" for i in items) else 0.0,
        "persistence": round(0.15 * min(1.0, (_days(items) - 1) / 3), 3),
        "breadth": round(0.10 * min(1.0, threads / 4), 3),
        "major_outlets": 0.10 if len({i.source for i in items if i.tier == 1 and i.kind == "news"}) >= 2 else 0.0,
        "contradicted": -min(0.30, 0.15 * sum(c.status == "confirmed" for c in contradictions) + 0.05 * sum(c.status == "speculative" for c in contradictions)),
        "unverified": -0.10 if sum(i.tier >= 3 for i in items) * 2 > len(items) else 0.0,
    }
    c = round(max(0.0, min(1.0, sum(parts.values()))), 3)
    return c, ("high" if c >= 0.70 else "medium" if c >= 0.45 else "low"), parts


def evidence(items: list[RdItem], k: int = 8) -> list[dict[str, Any]]:
    """Primary sources and major outlets first, one per source, newest first among equals; round-ups are not evidence."""
    seen: set[str] = set()
    out = []
    for i in sorted((i for i in items if not ROUNDUP.search(i.title)), key=lambda i: (i.tier, -_utc(i.at).timestamp())):  # type: ignore[union-attr]
        src = (i.source or i.kind).lower()
        if src in seen:
            continue
        seen.add(src)
        out.append({"item": i.id, "key": i.key, "title": i.title, "source": i.source, "tier": i.tier, "kind": i.kind, "lane": i.lane,
                    "at": _utc(i.at).isoformat(), "url": i.url})  # type: ignore[union-attr]
        if len(out) >= k:
            break
    return out


def _momentum(items: list[RdItem], now: datetime) -> str:
    last = sum(1 for i in items if now - _utc(i.at) <= timedelta(hours=24))  # type: ignore[operator]
    prev = sum(1 for i in items if timedelta(hours=24) < now - _utc(i.at) <= timedelta(hours=96)) / 3  # type: ignore[operator]
    return "rising" if last >= 2 and last > 1.5 * max(prev, 0.5) else "falling" if last == 0 else "steady"


def enough(key: str, ths: list[RdThread]) -> bool:
    """An entity with a second subject in >= 2 threads, or an entity alone in >= 3; or one long story (an entity with a second subject,
    one thread, >= 4 items from >= 4 sources: the days and sources are checked on its items)."""
    if "|" in key:
        return len(ths) >= 2 or (len(ths) == 1 and ths[0].items_n >= 4 and ths[0].sources_n >= 4)
    # one entity alone: only stories that are ABOUT it (their main subject), else every story that mentions Russia becomes one narrative
    # (replay 2026-11-16..23: a "Russia" narrative of 23 sources over 8 days)
    return sum(1 for t in ths if (t.entities or [None])[0] == key) >= 3


def groups(threads: list[RdThread]) -> list[tuple[str, list[str], list[RdThread]]]:
    """(key, entities, threads) for every candidate (see enough())."""
    by: dict[str, list[RdThread]] = defaultdict(list)
    for th in threads:
        es = list(th.entities or [])
        strong = ent.strong(es)
        for e in strong:
            by[e].append(th)
            for x in es:
                if x != e and (ent.type_of(x) not in ent.STRONG or x > e):
                    by[f"{e}|{x}"].append(th)
    out = []
    for key, ths in by.items():
        if enough(key, ths):
            out.append((key, key.split("|"), ths))
    return out


ROUNDUP = re.compile(r"\b(winners and losers|week in|what to watch|morning brief|evening brief|live updates?|recap|wrap|roundup|round-up|"
                     r"things to know|markets? (today|wrap))\b", re.I)


def rule_title(entities: list[str], threads: list[RdThread], items: list[RdItem] | None = None) -> str:
    """The subjects, then the latest on-record headline that names all of them (never a round-up); else the biggest story's title."""
    names = [ent.name_of(e) for e in entities]
    pool = [i for i in items or [] if all(e in (i.entities or []) for e in entities) and not ROUNDUP.search(i.title)]
    lead = max(pool, key=lambda i: (i.tier <= 1, _utc(i.at))).title if pool else max(threads, key=lambda t: (t.items_n, t.last_at)).title  # type: ignore[arg-type,return-value]
    return f"{' and '.join(names)}: {lead}"[:200]


def rule_thesis(items: list[RdItem], threads: list[RdThread]) -> str:
    return (f"{len(threads)} developing stories from {len({i.source for i in items})} sources over {_days(items)} days. "
            f"Latest: {max(items, key=lambda i: _utc(i.at)).title}")[:600]  # type: ignore[arg-type,return-value]


def competitor(db: Session, n: RdNarrative, now: datetime) -> dict[str, Any]:
    """The first benchmark-desk post on this narrative: a post naming all of its entities (or, for a one-entity narrative, the entity
    and the words of one of its stories), from a day before its first evidence on."""
    from app.terminal.edmemory import lexical

    since = _utc(n.first_at) - timedelta(days=1)  # type: ignore[operator]
    titles = [e["title"] for e in (n.evidence or [])]
    first = None
    for p in db.scalars(select(TbPost).where(TbPost.posted_at >= since).order_by(TbPost.posted_at).limit(3000)):
        keys = set(ent.entities_of(p.headline))
        if not all(e in keys for e in n.entities or []):
            continue
        if len(n.entities or []) == 1 and not any(lexical(p.headline, t) >= 0.30 for t in titles):
            continue
        first = p
        break
    disc, seen = _utc(n.discovered_at), _utc(n.first_at)
    if first is None:
        settled = now - disc >= SETTLE  # type: ignore[operator]
        from app.terminal import benchmark as bench

        if settled and bench.desks_unknown(db, now):  # Telegram reads paused: "no desk covered it" can't be known; checked again later
            return {"outcome": "paused", "checked_at": now.isoformat(), "why": bench.PAUSED}
        return {"outcome": "not_covered" if settled else "pending", "checked_at": now.isoformat()}
    at = _utc(first.posted_at)
    out = {"source": first.source, "headline": first.headline[:200], "at": at.isoformat(), "message_id": first.message_id,  # type: ignore[union-attr]
           "discovery_lead_min": round((at - disc).total_seconds() / 60),  # type: ignore[operator]
           "first_seen_lead_min": round((at - seen).total_seconds() / 60)}  # type: ignore[operator]
    out["outcome"] = "ahead" if at > disc else "saw_first" if at > seen else "behind"  # type: ignore[operator]
    return out


def build(db: Session, now: datetime, settings: Any = None) -> dict[str, int]:
    threads = list(db.scalars(select(RdThread).where(RdThread.last_at >= now - LOOKBACK, RdThread.items_n >= 1)))
    cands = []
    for key, es, ths in groups(threads):
        items = list(db.scalars(select(RdItem).where(RdItem.thread_id.in_([t.id for t in ths]))))
        if _days(items) < MIN_DAYS or len({(i.source or i.kind).lower() for i in items}) < MIN_SOURCES:
            continue
        # the subjects must hold the narrative together: items naming all of them, not one passing mention (BlackRock in one headline)
        support = sum(1 for i in items if all(e in (i.entities or []) for e in es))
        if support < (6 if len(es) == 1 else 3 if len(ths) == 1 else 2):
            continue
        score = len(ths) + 2 * math.log1p(support) + 0.5 * len(es)
        cands.append((score, key, es, ths, items))
    cands.sort(key=lambda c: -c[0])
    taken: set[int] = set()
    made = updated = 0
    live_keys: set[str] = set()
    existing = {n.key: n for n in db.scalars(select(RdNarrative))}
    for _score, key, es, ths, items in cands:
        free = [t for t in ths if t.id not in taken or (key in existing and t.narrative_id == existing[key].id)]
        if not enough(key, free):
            continue
        ths = free
        items = [i for i in items if i.thread_id in {t.id for t in ths}]
        if _days(items) < MIN_DAYS or len({(i.source or i.kind).lower() for i in items}) < MIN_SOURCES:
            continue
        taken.update(t.id for t in ths)
        cx = list(db.scalars(select(RdContradiction).where(RdContradiction.thread_id.in_([t.id for t in ths]),
                                                           RdContradiction.status.in_(("confirmed", "speculative")))))
        conf, level, parts = confidence(items, len(ths), cx)
        latest_item = max(items, key=lambda i: _utc(i.at))  # type: ignore[arg-type,return-value]
        changes = sorted((c for t in ths for c in (t.changes or [])), key=lambda c: c.get("at", ""))
        latest: dict[str, Any] = {"item": latest_item.id, "key": latest_item.key, "title": latest_item.title, "source": latest_item.source,
                                  "at": _utc(latest_item.at).isoformat(), "url": latest_item.url}  # type: ignore[union-attr]
        if changes and changes[-1].get("at", "") >= latest["at"][:19]:
            latest["what"] = changes[-1]["what"]
        n = existing.get(key)
        first_at = min(_utc(i.at) for i in items)  # type: ignore[type-var]
        if n is None:
            n = RdNarrative(key=key[:120], title=rule_title(es, ths, items), thesis=rule_thesis(items, ths), named_by="rules", entities=es,
                            first_at=first_at, discovered_at=now, latest_at=_utc(latest_item.at), latest={}, evidence=[], stats={}, competitor={},
                            thread_ids=[])
            db.add(n)
            db.flush()
            existing[key] = n
            made += 1
        else:
            updated += 1
            if n.named_by == "rules":
                n.title, n.thesis = rule_title(es, ths, items), rule_thesis(items, ths)
        live_keys.add(n.key)
        n.first_at = min(_utc(n.first_at), first_at)  # type: ignore[type-var]
        n.latest_at, n.latest = _utc(latest_item.at), latest
        n.thread_ids = [t.id for t in ths]
        n.evidence = evidence(items)
        n.confidence, n.level = conf, level
        mom = _momentum(items, now)
        idle = now - _utc(latest_item.at)  # type: ignore[operator]
        n.state = "fading" if idle > timedelta(hours=72) else "emerging" if now - _utc(n.discovered_at) < timedelta(hours=48) or mom == "rising" else "active"  # type: ignore[operator]
        n.stats = {"items": len(items), "threads": len(ths), "sources": len({i.source for i in items}), "days": _days(items), "momentum": mom,
                   "kinds": dict(Counter(i.kind for i in items)), "confidence_parts": parts,
                   "contradictions": {"confirmed": sum(c.status == "confirmed" for c in cx), "speculative": sum(c.status == "speculative" for c in cx)}}
        for t in ths:
            t.narrative_id = n.id
    for key, n in existing.items():
        if key not in live_keys and n.state != "fading":
            n.state = "fading"
    db.commit()
    return {"narratives": made, "updated": updated}


def name(db: Session, now: datetime, settings: Any) -> dict[str, int]:
    """The PC names narratives the rules named (one or two at a time, after the editor). A name that adds a number the evidence doesn't
    have is refused and the rule name stays."""
    applied = asked = 0
    for n in db.scalars(select(RdNarrative).where(RdNarrative.name_job.isnot(None))):
        how, out = pc.answer(db, n.name_job)
        if how == "pending":
            continue
        n.name_job = None
        if how == "pc" and isinstance(out, dict) and out.get("title"):
            allowed = set(NUM.findall(" ".join(e["title"] for e in n.evidence or [])))
            extra = set(NUM.findall(f"{out['title']} {out.get('thesis', '')}")) - allowed
            if extra:
                n.stats = {**(n.stats or {}), "name_refused": f"numbers not in the evidence: {', '.join(sorted(extra))}"}
            else:
                n.title, n.thesis, n.named_by = out["title"][:200], out.get("thesis", "")[:600], "pc"
                applied += 1
    db.commit()
    if pc.may_queue(db, now, settings):
        room = pc.MAX_THINK_IN_FLIGHT - pc.in_flight(db, "radar.think")
        for n in db.scalars(select(RdNarrative).where(RdNarrative.named_by == "rules", RdNarrative.name_job.is_(None), RdNarrative.state != "fading")
                            .order_by(RdNarrative.confidence.desc()).limit(5)):
            if room <= 0:
                break
            ev = "\n".join(f"- {e['source']} ({e['at'][:10]}): {e['title']}" for e in (n.evidence or [])[:8])
            job = pc.think(db, f"rd:n:{n.id}", NAME_SYSTEM, f"Subjects: {', '.join(ent.name_of(e) for e in n.entities)}\nEvidence:\n{ev}",
                           pc.NAME_SCHEMA, "name", now, settings)
            if job is None:
                break
            n.name_job = job.id
            asked += 1
            room -= 1
        db.commit()
    return {"applied": applied, "asked": asked}


def track_competitors(db: Session, now: datetime) -> dict[str, int]:
    done = 0
    for n in db.scalars(select(RdNarrative).where(RdNarrative.discovered_at >= now - timedelta(days=30))):
        if (n.competitor or {}).get("outcome") in ("ahead", "saw_first", "behind", "not_covered"):
            continue
        n.competitor = competitor(db, n, now)
        done += 1
    db.commit()
    return {"checked": done}


def scoreboard(db: Session, now: datetime, days: int = 30) -> dict[str, Any]:
    """How many narratives Terminal identified before the benchmark desks (settled ones only)."""
    rows = list(db.scalars(select(RdNarrative).where(RdNarrative.discovered_at >= now - timedelta(days=days))))
    c = Counter((n.competitor or {}).get("outcome", "pending") for n in rows)
    covered = c["ahead"] + c["saw_first"] + c["behind"]
    leads = sorted(int((n.competitor or {})["discovery_lead_min"]) for n in rows if (n.competitor or {}).get("outcome") == "ahead")
    return {"days": days, "narratives": len(rows), "ahead": c["ahead"], "saw_first": c["saw_first"], "behind": c["behind"],
            "not_covered": c["not_covered"], "pending": c["pending"], "paused": c["paused"],
            "ahead_pct": round(100 * c["ahead"] / covered, 1) if covered else None,
            "median_lead_min": leads[len(leads) // 2] if leads else None}
