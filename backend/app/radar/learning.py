"""R10 of the Intelligence Radar: Intelligence Learning (owner, 2026-12-01 overnight brief: "Never silently modify editorial rules").

measure()    did early signals become significant developments (precision and lead, by detector)? narrative accuracy (did a narrative
             hold up: more sources, a benchmark desk, or did it fade unconfirmed), discovery speed and originality (identified before the
             benchmark desks, or covered only by Terminal), claim and contradiction quality (the owner's corrections), what the briefings
             flagged as missing that desks later carried, and missed opportunities (desk stories Terminal had first but never flagged).
mistakes()   recurring patterns behind the misses and the noise, each with its counts.
proposals()  improvements worked out from those numbers, each with its evidence and the exact rule it would change. A proposal does
             nothing until the owner accepts it; an accepted change is stored as a visible, dated, reversible override (radar.state
             "overrides") that the detectors read, and the owner can revert it at any time. Rules never change silently.
"""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.benchmark import TbPost
from app.models.radar import RdClaim, RdContradiction, RdEarly, RdItem, RdNarrative
from app.radar import entities as ent

# the rules R10 may propose to change, their current values and safe bounds (the detectors read them through param())
PARAMS: dict[str, dict[str, Any]] = {
    "early.theme_ratio": {"default": 3.0, "min": 2.0, "max": 8.0, "label": "Emerging theme: how far above its baseline a subject must rise"},
    "early.theme_min": {"default": 3, "min": 2, "max": 8, "label": "Emerging theme: items needed in 24 hours"},
    "early.cluster_min": {"default": 3, "min": 2, "max": 8, "label": "Cluster of announcements: primary signals needed in 48 hours"},
    "early.community_min": {"default": 5, "min": 3, "max": 20, "label": "Community discussion: messages needed in 24 hours"},
    "early.quiet_majors": {"default": 1, "min": 0, "max": 3, "label": "Early signals: major-outlet reports allowed before it counts as early"},
}
MIN_JUDGED = 8  # settled signals of a kind before R10 proposes anything about it


def _utc(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def _state(db: Session, now: datetime) -> tuple[Any, dict[str, Any]]:
    from app.radar import memory

    return memory._state(db, now)


def param(db: Session, name: str, now: datetime | None = None) -> Any:
    """A rule's value: the owner's accepted override, else the default."""
    _, s = _state(db, now or datetime.now(timezone.utc))
    o = (s.get("overrides") or {}).get(name)
    return o["value"] if o and o.get("active", True) else PARAMS[name]["default"]


def _median(xs: list[float]) -> float | None:
    return round(statistics.median(xs), 1) if xs else None


def measure(db: Session, now: datetime, days: int = 30) -> dict[str, Any]:
    since = now - timedelta(days=days)
    early = list(db.scalars(select(RdEarly).where(RdEarly.detected_at >= since, RdEarly.status != "dismissed")))
    by_kind: dict[str, dict[str, Any]] = {}
    for k in sorted({w.kind for w in early}):
        ws = [w for w in early if w.kind == k]
        c = Counter(w.status for w in ws)
        judged = c["useful"] + c["noise"]
        leads = [float((w.outcome or {}).get("lead_min")) for w in ws if w.status == "useful" and (w.outcome or {}).get("lead_min") is not None]
        by_kind[k] = {"signals": len(ws), "useful": c["useful"], "noise": c["noise"], "watching": c["watching"],
                      "precision_pct": round(100 * c["useful"] / judged, 1) if judged else None, "median_lead_min": _median(leads),
                      "owner_overrides": sum(1 for w in ws if (w.outcome or {}).get("by") == "owner")}
    narr = list(db.scalars(select(RdNarrative).where(RdNarrative.discovered_at >= since)))
    old = [n for n in narr if now - _utc(n.discovered_at) >= timedelta(hours=72)]  # type: ignore[operator]
    held = [n for n in old if (n.stats or {}).get("sources", 0) >= 4 or (n.competitor or {}).get("outcome") in ("ahead", "saw_first", "behind") or n.state != "fading"]
    comp = Counter((n.competitor or {}).get("outcome", "pending") for n in narr)
    covered = comp["ahead"] + comp["saw_first"] + comp["behind"]
    leads = [float(n.competitor["discovery_lead_min"]) for n in narr if (n.competitor or {}).get("outcome") == "ahead" and n.competitor.get("discovery_lead_min") is not None]
    claims = list(db.scalars(select(RdClaim).where(RdClaim.made_at >= since)))
    cs = Counter(c.status for c in claims)
    cx = list(db.scalars(select(RdContradiction).where(RdContradiction.created_at >= since)))
    cx_conf = [c for c in cx if c.status == "confirmed" or (c.detail or {}).get("pc") == "contradiction"]
    overturned = [c for c in cx if c.decided_by == "owner" and c.status in ("dismissed", "speculative") and ((c.detail or {}).get("pc") == "contradiction" or c.kind == "price")]
    return {
        "days": days,
        "early_signals": by_kind,
        "narratives": {"identified": len(narr), "judged": len(old), "held_up": len(held), "accuracy_pct": round(100 * len(held) / len(old), 1) if old else None,
                       "ahead_of_desks": comp["ahead"], "saw_first": comp["saw_first"], "behind": comp["behind"], "only_terminal": comp["not_covered"],
                       "ahead_pct": round(100 * comp["ahead"] / covered, 1) if covered else None, "median_lead_min": _median(leads),
                       "originality_pct": round(100 * (comp["ahead"] + comp["not_covered"]) / max(1, covered + comp["not_covered"]), 1) if (covered + comp["not_covered"]) else None},
        "claims": {"extracted": len(claims), "by_pc": sum(1 for c in claims if c.extracted_by == "pc"), "owner_dismissed": cs["dismissed"],
                   "dismissed_pct": round(100 * cs["dismissed"] / len(claims), 1) if claims else None, "outcomes": dict(cs)},
        "contradictions": {"found": len(cx), "confirmed": len(cx_conf), "owner_overturned": len(overturned),
                           "precision_pct": round(100 * (len(cx_conf) - len(overturned)) / len(cx_conf), 1) if cx_conf else None},
        "briefings": briefing_hits(db, now),
        "missed": missed(db, now, days),
    }


def briefing_hits(db: Session, now: datetime) -> dict[str, Any]:
    """Stories a briefing flagged as missed by the desks: how many a desk carried later (a real scoop the desks then followed)."""
    _, s = _state(db, now)
    flagged = followed = 0
    from app.models.radar import RdThread
    from app.terminal.edmemory import lexical

    for day, b in (s.get("briefings") or {}).items():
        for m in b.get("missing") or []:
            flagged += 1
            t = db.get(RdThread, m.get("thread")) if m.get("thread") else None
            title = m.get("title") or (t.title if t else "")
            since = datetime.fromisoformat(m["first_at"]) if m.get("first_at") else now - timedelta(days=30)
            if any(lexical(p.headline, title) >= 0.3 for p in db.scalars(select(TbPost).where(TbPost.posted_at >= since).limit(2000))):
                followed += 1
    from app.terminal import benchmark as bench

    paused = bench.desks_until(db)
    return {"flagged": flagged, "desks_followed": followed,
            "desks_data_until": paused.isoformat() if paused else None}  # paused: "followed" only counts desk posts up to then


def missed(db: Session, now: datetime, days: int = 30) -> list[dict[str, Any]]:
    """Desk stories (tb_posts) Terminal had in memory first (an on-record item, earlier, on the same subject) but never flagged with a
    narrative or an early signal: missed opportunities."""
    from app.terminal.edmemory import lexical

    out = []
    signals = list(db.scalars(select(RdEarly).where(RdEarly.detected_at >= now - timedelta(days=days))))
    narrs = list(db.scalars(select(RdNarrative).where(RdNarrative.discovered_at >= now - timedelta(days=days))))
    for p in db.scalars(select(TbPost).where(TbPost.posted_at >= now - timedelta(days=days)).order_by(TbPost.posted_at.desc()).limit(300)):
        keys = ent.strong(ent.entities_of(p.headline))
        at = _utc(p.posted_at)
        # a named entity and similar words; with no entity Terminal knows (a less common company), much closer words
        ours = [i for i in db.scalars(select(RdItem).where(RdItem.at < at, RdItem.at >= at - timedelta(hours=24), RdItem.tier <= 1))  # type: ignore[operator]
                if (keys and keys[0] in (i.entities or []) and lexical(i.title, p.headline) >= 0.3) or (not keys and lexical(i.title, p.headline) >= 0.45)]
        if not ours:
            continue
        flagged = bool(keys) and (any(keys[0] in (w.subject or []) and _utc(w.detected_at) <= at for w in signals) or
                                  any(keys[0] in (n.entities or []) and _utc(n.discovered_at) <= at for n in narrs))  # type: ignore[operator]
        if not flagged:
            first = min(ours, key=lambda i: _utc(i.at))  # type: ignore[arg-type,return-value]
            out.append({"desk": p.source, "headline": p.headline, "desk_at": at.isoformat(), "ours_first": _utc(first.at).isoformat(),  # type: ignore[union-attr]
                        "ours": first.title, "source": first.source, "lead_min": round((at - _utc(first.at)).total_seconds() / 60), "key": first.key})  # type: ignore[operator]
    return out[:15]


def mistakes(db: Session, now: datetime, days: int = 30) -> list[dict[str, Any]]:
    since = now - timedelta(days=days)
    out = []
    noise: dict[tuple[str, str], list[RdEarly]] = defaultdict(list)
    for w in db.scalars(select(RdEarly).where(RdEarly.detected_at >= since, RdEarly.status.in_(("useful", "noise")))):
        for s in w.subject or []:
            noise[(w.kind, ent.type_of(s))].append(w)
    for (kind, typ), ws in noise.items():
        n = sum(1 for w in ws if w.status == "noise")
        if len(ws) >= 5 and n / len(ws) >= 0.7:
            out.append({"pattern": f"{kind} signals about {typ}s are mostly noise", "count": n, "of": len(ws), "kind": "noise"})
    dis = Counter(ent.type_of(c.speaker_key) for c in db.scalars(select(RdClaim).where(RdClaim.made_at >= since, RdClaim.status == "dismissed")))
    for typ, n in dis.items():
        if n >= 3:
            out.append({"pattern": f"claims attributed to {typ}s are often not claims (you dismissed {n})", "count": n, "kind": "claims"})
    cxd = Counter(c.kind for c in db.scalars(select(RdContradiction).where(RdContradiction.created_at >= since, RdContradiction.decided_by == "owner",
                                                                          RdContradiction.status == "dismissed")))
    for kind, n in cxd.items():
        if n >= 3:
            out.append({"pattern": f"'{kind}' contradictions you dismissed: {n}", "count": n, "kind": "contradictions"})
    behind = Counter((n.entities or ["?"])[0].split(":")[0] for n in db.scalars(select(RdNarrative).where(RdNarrative.discovered_at >= since))
                     if (n.competitor or {}).get("outcome") == "behind")
    for typ, n in behind.items():
        if n >= 3:
            out.append({"pattern": f"narratives about {typ}s identified after the desks ({n})", "count": n, "kind": "speed"})
    return out


def proposals(db: Session, now: datetime) -> list[dict[str, Any]]:
    """Worked out from the measurements; each says what it would change, from what to what, and why. Accepting is the owner's act."""
    m = measure(db, now)
    _, s = _state(db, now)
    decided = s.get("proposal_decisions") or {}
    out: list[dict[str, Any]] = []

    def add(pid: str, name: str, to: Any, why: str, evidence: dict[str, Any]) -> None:
        cur = param(db, name, now)
        p = PARAMS[name]
        to = max(p["min"], min(p["max"], to))
        if to == cur:
            return
        d = decided.get(pid) or {}
        out.append({"id": pid, "rule": name, "label": p["label"], "from": cur, "to": to, "why": why, "evidence": evidence, "status": d.get("status", "proposed"),
                    "decided_at": d.get("at")})

    e = m["early_signals"]
    th = e.get("theme") or {}
    if (th.get("useful", 0) + th.get("noise", 0)) >= MIN_JUDGED and th.get("precision_pct") is not None:
        if th["precision_pct"] < 30:
            add("theme-stricter", "early.theme_ratio", round(param(db, "early.theme_ratio", now) + 1.0, 1),
                f"Only {th['precision_pct']}% of emerging-theme signals proved useful ({th['useful']} of {th['useful'] + th['noise']}): ask for a bigger rise above the baseline",
                th)
        elif th["precision_pct"] > 75 and (th.get("median_lead_min") or 0) > 0:
            add("theme-looser", "early.theme_ratio", round(param(db, "early.theme_ratio", now) - 0.5, 1),
                f"{th['precision_pct']}% of emerging-theme signals proved useful, with a median lead of {th['median_lead_min']} minutes: flag themes a little earlier", th)
    cl = e.get("cluster") or {}
    if (cl.get("useful", 0) + cl.get("noise", 0)) >= MIN_JUDGED and cl.get("precision_pct") is not None and cl["precision_pct"] < 30:
        add("cluster-stricter", "early.cluster_min", int(param(db, "early.cluster_min", now)) + 1,
            f"Only {cl['precision_pct']}% of announcement clusters proved useful: ask for one more announcement", cl)
    co = e.get("community") or {}
    if (co.get("useful", 0) + co.get("noise", 0)) >= MIN_JUDGED and co.get("precision_pct") is not None:
        if co["precision_pct"] < 30:
            add("community-stricter", "early.community_min", int(param(db, "early.community_min", now)) + 3,
                f"Only {co['precision_pct']}% of community signals proved useful: ask for a busier discussion", co)
        elif co["precision_pct"] > 75:
            add("community-looser", "early.community_min", int(param(db, "early.community_min", now)) - 1,
                f"{co['precision_pct']}% of community signals proved useful: catch them earlier", co)
    lates = [k for k, v in e.items() if (v.get("useful", 0) + v.get("noise", 0)) >= MIN_JUDGED and (v.get("median_lead_min") or 1) < 0]
    if lates:
        add("quiet-stricter", "early.quiet_majors", int(param(db, "early.quiet_majors", now)) - 1,
            f"{', '.join(lates)} signals arrive after the major outlets on median: only count a subject as early while no major outlet has it", {k: e[k] for k in lates})
    return out


def decide(db: Session, pid: str, accept: bool, now: datetime, who: str = "owner") -> dict[str, Any]:
    """The owner's decision on a proposal. Accepting stores a dated override the detectors read; nothing else changes."""
    props = {p["id"]: p for p in proposals(db, now)}
    p = props.get(pid)
    if p is None:
        raise LookupError("no such proposal (it may no longer apply)")
    st, s = _state(db, now)
    dec = dict(s.get("proposal_decisions") or {})
    dec[pid] = {"status": "accepted" if accept else "rejected", "at": now.isoformat(), "by": who, "rule": p["rule"], "from": p["from"], "to": p["to"]}
    s["proposal_decisions"] = dec
    if accept:
        ov = dict(s.get("overrides") or {})
        ov[p["rule"]] = {"value": p["to"], "was": p["from"], "since": now.isoformat(), "by": who, "proposal": pid, "why": p["why"], "active": True}
        s["overrides"] = ov
    from app.radar import memory

    memory._save(st, s, now)
    db.commit()
    return dec[pid]


def revert(db: Session, rule: str, now: datetime, who: str = "owner") -> dict[str, Any]:
    st, s = _state(db, now)
    ov = dict(s.get("overrides") or {})
    if rule not in ov:
        raise LookupError("no override on this rule")
    ov[rule] = {**ov[rule], "active": False, "reverted_at": now.isoformat(), "reverted_by": who}
    s["overrides"] = ov
    from app.radar import memory

    memory._save(st, s, now)
    db.commit()
    return ov[rule]


def view(db: Session, now: datetime) -> dict[str, Any]:
    _, s = _state(db, now)
    return {"measures": measure(db, now), "mistakes": mistakes(db, now), "proposals": proposals(db, now),
            "overrides": s.get("overrides") or {}, "rules": {k: {"value": param(db, k, now), **v} for k, v in PARAMS.items()}}
