"""Historical replay of the Intelligence Radar (owner, 2026-12-01 overnight brief: "Replay available historical financial events ... Prevent
look-ahead bias. Measure what Terminal would have discovered, missed or incorrectly classified. Compare results against existing benchmarks").

Data: backend/tests/fixtures/nd_replay_7d.json, the News Desk's real stories of 2026-11-16 .. 11-23 (headlines, outlets, URLs and each
outlet's own time; desk decisions; an editor's labels on 77 of them). Every outlet report becomes a feed item at its own time; market events
enter at their first sighting.

No look-ahead: the clock advances in steps; at each step only reports timed at or before it are inserted, and the whole radar runs with
`now` = that step. Afterwards every early signal's and narrative's evidence is checked against the moment it was found, and any violation
is counted (it must be zero).

Benchmarks: the editor's labels (publish / went_out / covered = important; stay_out = not news) and the desk's own decisions (released,
with its release time).
"""

from __future__ import annotations

import json
import statistics
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.newsdesk import NdEvent, NdStory
from app.models.radar import RdClaim, RdContradiction, RdEarly, RdItem, RdNarrative, RdThread
from app.radar import engine
from app.radar.memory import story_key

DATA = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "nd_replay_7d.json"
TIER1 = {"Reuters", "Bloomberg", "Financial Times", "Wall Street Journal", "WSJ", "CNBC", "BBC", "Associated Press", "AP", "New York Times", "The Guardian",
         "CBS News", "NBC News", "Al Jazeera", "DW", "Le Monde", "Nikkei", "Axios", "Politico", "The Economist"}
IMPORTANT = ("publish", "went_out", "covered")


def _t(s: Any) -> datetime | None:
    if not s:
        return None
    try:
        t = datetime.fromisoformat(str(s).replace(" ", "T").replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def load(path: Path = DATA) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))["items"]


def rows(events: list[dict[str, Any]]) -> list[tuple[datetime, str, dict[str, Any]]]:
    """(at, kind, fields) for every feed item and market event, in time order."""
    out: list[tuple[datetime, str, dict[str, Any]]] = []
    for e in events:
        if e.get("kind") == "news":
            for n, s in enumerate(e.get("sources") or []):
                at = _t(s.get("at")) or _t(e.get("first_seen"))
                if at is None:
                    continue
                link = s.get("url") or f"https://replay.test/{e['id']}/{n}"
                out.append((at, "story", {"link": link, "title": e["title"][:300], "source": (s.get("name") or "feed")[:60],
                                          "tier": 1 if s.get("name") in TIER1 else 2, "category": e.get("category"), "published_at": at, "event": e["id"]}))
        else:
            at = _t(e.get("first_seen"))
            if at is not None:
                out.append((at, "market", {"key": f"replay:{e['id']}", "kind": "market", "title": e["title"][:300], "headline": (e.get("headline") or e["title"])[:300],
                                           "category": e.get("category") or "crypto", "facts": e.get("facts") or {}, "first_seen": at, "status": "candidate", "event": e["id"]}))
    out.sort(key=lambda r: r[0])
    return out


def run(db: Session, settings: Any, events: list[dict[str, Any]] | None = None, step: timedelta = timedelta(minutes=30),
        start: datetime | None = None, end: datetime | None = None, posts: list[dict[str, Any]] | None = None,
        observe: Any = None) -> dict[str, Any]:
    """posts: benchmark desks' posts ({source, headline, posted_at}), each inserted at its own time (no look-ahead for competitor checks).
    observe(db, t): called after every step (the out-of-sample harness records what the briefing listed at that moment)."""
    from app.models.benchmark import TbPost

    events = events if events is not None else load()
    bench = sorted(((_t(p.get("posted_at")), p) for p in posts or [] if _t(p.get("posted_at"))), key=lambda x: x[0])  # type: ignore[arg-type,return-value]
    j = 0
    feed = rows(events)
    if not feed:
        return {"error": "no data"}
    t = start or feed[0][0].replace(minute=0, second=0, microsecond=0)
    end = end or feed[-1][0] + timedelta(hours=6)
    i = ticks = 0
    inserted_late = 0
    seen: set[str] = set()  # one feed item per link (some outlets' URLs appear under two desk events)
    while t <= end:
        while i < len(feed) and feed[i][0] <= t:
            at, kind, f = feed[i]
            if kind == "story":
                if f["link"] not in seen and db.scalar(select(NdStory.id).where(NdStory.link == f["link"])) is None:
                    seen.add(f["link"])
                    db.add(NdStory(link=f["link"], title=f["title"], summary="", source=f["source"], tier=f["tier"], category=f["category"], published_at=f["published_at"]))
            elif f["key"] not in seen:
                seen.add(f["key"])
                db.add(NdEvent(key=f["key"], kind="market", title=f["title"], headline=f["headline"], category=f["category"], facts=f["facts"],
                               first_seen=f["first_seen"], status="candidate"))
            if at > t:
                inserted_late += 1
            i += 1
        while j < len(bench) and bench[j][0] <= t:  # type: ignore[operator]
            at, p = bench[j]
            db.add(TbPost(source=str(p.get("source") or "")[:40], message_id=j + 1, text=str(p.get("headline") or ""), headline=str(p.get("headline") or "")[:300], posted_at=at))
            j += 1
        db.commit()
        engine.tick(db, t, settings)
        if observe is not None:
            observe(db, t)
        ticks += 1
        t += step
    return {"ticks": ticks, "reports": len(feed), "inserted_after_their_time": inserted_late, "start": feed[0][0].isoformat(), "end": end.isoformat()}


def look_ahead(db: Session) -> dict[str, int]:
    """Evidence must never post-date the moment a finding was made."""
    bad = Counter()
    for w in db.scalars(select(RdEarly)):
        for e in w.evidence or []:
            if e.get("at") and _t(e["at"]) > _t(w.detected_at.isoformat() if hasattr(w.detected_at, "isoformat") else w.detected_at):  # type: ignore[operator]
                bad["early"] += 1
    for n in db.scalars(select(RdNarrative)):
        disc = n.discovered_at if n.discovered_at.tzinfo else n.discovered_at.replace(tzinfo=timezone.utc)
        if (n.first_at if n.first_at.tzinfo else n.first_at.replace(tzinfo=timezone.utc)) > disc:
            bad["narrative"] += 1
    return {"early": bad["early"], "narrative": bad["narrative"]}


def evaluate(db: Session, events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    events = events if events is not None else load()
    by_link = {i.key: i for i in db.scalars(select(RdItem).where(RdItem.key.like("story:%")))}
    threads = {t.id: t for t in db.scalars(select(RdThread))}
    narrs = list(db.scalars(select(RdNarrative)))
    signals = list(db.scalars(select(RdEarly)))
    thread_items: dict[int, list[RdItem]] = {}
    for it in by_link.values():
        if it.thread_id:
            thread_items.setdefault(it.thread_id, []).append(it)

    def corroborated_at(items: list[RdItem]) -> datetime | None:
        seen: set[str] = set()
        for it in sorted(items, key=lambda x: x.at):
            seen.add(it.source)
            if len(seen) >= 2:
                return it.at if it.at.tzinfo else it.at.replace(tzinfo=timezone.utc)
        return None

    rows_out = []
    for e in events:
        if e.get("kind") != "news" or not e.get("sources"):
            continue
        keys = [story_key(s["url"]) for s in e["sources"] if s.get("url")]
        its = [by_link[k] for k in keys if k in by_link]
        tids = {it.thread_id for it in its if it.thread_id}
        titems = [x for tid in tids for x in thread_items.get(tid, [])]
        first = min((_t(s.get("at")) for s in e["sources"] if s.get("at")), default=None)
        corr = corroborated_at(titems) if titems else None
        n_hits = [n for n in narrs if set(n.thread_ids or []) & tids]
        n_at = min((n.discovered_at if n.discovered_at.tzinfo else n.discovered_at.replace(tzinfo=timezone.utc) for n in n_hits), default=None)
        ents = {x for tid in tids for x in (threads[tid].entities or [])} if tids else set()
        s_hits = [w for w in signals if ents and set(w.subject or []) <= ents]
        s_at = min((w.detected_at if w.detected_at.tzinfo else w.detected_at.replace(tzinfo=timezone.utc) for w in s_hits), default=None)
        flags = [x for x in (corr, n_at, s_at) if x]
        known_before = bool(flags and first and min(flags) < first)  # the developing story was already tracked before this report
        if flags and first:
            flags = [max(min(flags), first)]  # never credited before its own first report
        rows_out.append({"id": e["id"], "title": e["title"], "label": e.get("label"), "status": e.get("status"), "first_report": first.isoformat() if first else None,
                         "released_at": e.get("released_at"), "threaded": bool(tids), "thread_items": len(titems), "corroborated_at": corr.isoformat() if corr else None,
                         "narrative": n_hits[0].title if n_hits else None, "narrative_at": n_at.isoformat() if n_at else None,
                         "early_signal": s_hits[0].title if s_hits else None, "early_at": s_at.isoformat() if s_at else None,
                         "flagged_at": min(flags).isoformat() if flags else None, "story_known_before": known_before})

    def lead(r: dict[str, Any]) -> float | None:
        rel = _t(r["released_at"])
        fl = _t(r["flagged_at"])
        return round((rel - fl).total_seconds() / 60, 1) if rel and fl else None  # type: ignore[operator]

    imp = [r for r in rows_out if r["label"] in IMPORTANT]
    stay = [r for r in rows_out if r["label"] == "stay_out"]
    released = [r for r in rows_out if r["status"] == "released" and r["released_at"]]
    leads = [x for x in (lead(r) for r in released) if x is not None]
    latency = [round((_t(r["flagged_at"]) - _t(r["first_report"])).total_seconds() / 60, 1) for r in imp if r["flagged_at"] and r["first_report"]]  # type: ignore[operator]
    return {
        "events": len(rows_out),
        "important": {"n": len(imp), "flagged": sum(1 for r in imp if r["flagged_at"]), "story_known_before": sum(1 for r in imp if r["story_known_before"]), "in_narrative": sum(1 for r in imp if r["narrative"]),
                      "early_signal": sum(1 for r in imp if r["early_signal"]), "missed": [r["title"] for r in imp if not r["flagged_at"]][:20],
                      "median_minutes_first_report_to_flag": round(statistics.median(latency), 1) if latency else None},
        "stay_out": {"n": len(stay), "escalated": [r["title"] for r in stay if r["narrative"] or r["early_signal"]]},
        "desk_releases": {"n": len(released), "flagged_before_release": sum(1 for x in leads if x > 0), "median_lead_min": round(statistics.median(leads), 1) if leads else None},
        "totals": {"threads": len(threads), "narratives": len(narrs), "early_signals": len(signals), "early_by_kind": dict(Counter(w.kind for w in signals)),
                   "contradictions": dict(Counter(c.status for c in db.scalars(select(RdContradiction)))),
                   "claims": dict(Counter(c.status for c in db.scalars(select(RdClaim))))},
        "narrative_examples": [{"title": n.title, "level": n.level, "first_at": n.first_at.isoformat(), "discovered_at": n.discovered_at.isoformat(),
                                "sources": (n.stats or {}).get("sources"), "days": (n.stats or {}).get("days")} for n in sorted(narrs, key=lambda n: -n.confidence)[:8]],
        "early_examples": [{"kind": w.kind, "title": w.title, "why": w.why, "detected_at": w.detected_at.isoformat(), "status": w.status} for w in signals[:8]],
        "rows": rows_out,
        "look_ahead_violations": look_ahead(db),
    }
