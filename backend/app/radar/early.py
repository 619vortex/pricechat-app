"""R5 of the Intelligence Radar: Early Signals (owner, 2026-12-01).

Detect, before widespread media coverage:
- theme:     an emerging theme: a subject pair (an asset, company, institution or country with a second subject) seen in the last 24 hours far
             above its 14-day baseline, from at least two sources;
- cluster:   an unusual cluster of announcements: primary signals (SEC filings, exchange notices, listings) about one subject bunching up in
             48 hours, well above its baseline, across at least two venues;
- community: an accelerating community discussion: a Community Radar topic at least doubling day over day, about a subject the major
             outlets barely mention;
- momentum:  a change in narrative momentum: a narrative turning to "rising" after at least a day steady or falling.
"Before widespread coverage": each detector fires only while major outlets (tier 0-1 news) carried the subject at most once in the last
24 hours (momentum: at most twice); the coverage at detection is stored with the signal.

Track every signal for seven days against what happened next (owner: "measure whether it was genuinely useful or just noise"):
- major-outlet coverage of the subject (how many outlets, when the first one came: the lead time);
- the benchmark desks (app/terminal/benchmark tb_posts) covering it;
- a narrative forming on it (app/radar/narratives);
- an unusual price move on its instrument (over twice its typical daily move, Hyperliquid daily closes).
Useful: three or more major outlets, a benchmark desk, a narrative, or an unusual move within seven days. Noise: none of those. The owner's
call always wins. A scoreboard gives each detector's precision and median lead.

Internal and rules-only: nothing here is published or sent to a model, and nothing writes the AI editor's tables.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.benchmark import TbPost
from app.models.radar import RdEarly, RdItem, RdNarrative
from app.radar import entities as ent

BASELINE = timedelta(days=14)
HORIZON = timedelta(days=7)
THEME_MIN = 3
THEME_RATIO = 3.0
CLUSTER_MIN = 3
COMMUNITY_MIN = 5
QUIET_MAJORS = 1  # major-outlet items on the subject in the last 24 h, at most
MOMENTUM_QUIET = 2
USEFUL_MAJORS = 3
MOVE_FACTOR = 2.0
KINDS = {"theme": "Emerging theme", "cluster": "Cluster of announcements", "community": "Accelerating community discussion",
         "viral": "Emerging discussion on X",
         "momentum": "Change in narrative momentum"}


def _utc(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def _major(i: RdItem) -> bool:
    return i.tier <= 1 and i.kind in ("news", "update")


def _about(i: RdItem, subject: list[str]) -> bool:
    es = set(i.entities or [])
    return all(s in es for s in subject)


def _items(db: Session, since: datetime) -> list[RdItem]:
    return list(db.scalars(select(RdItem).where(RdItem.at >= since).order_by(RdItem.at)))


def _coverage(items: list[RdItem], subject: list[str], start: datetime, end: datetime) -> list[RdItem]:
    return [i for i in items if _major(i) and start <= _utc(i.at) <= end and _about(i, subject)]  # type: ignore[operator]


def _title(subject: list[str]) -> str:
    return " + ".join(ent.name_of(s) for s in subject)


def _open(db: Session, kind: str, subject: list[str], now: datetime) -> bool:
    key = "|".join(subject)
    return db.scalar(select(RdEarly.id).where(RdEarly.kind == kind, RdEarly.subject_key == key, RdEarly.detected_at >= now - timedelta(hours=72))
                     .limit(1)) is not None


def _add(db: Session, kind: str, subject: list[str], why: str, now: datetime, evidence: list[RdItem], metrics: dict[str, Any], coverage: list[RdItem],
         strength: float, narrative_id: int | None = None) -> RdEarly | None:
    if _open(db, kind, subject, now):
        return None
    key = f"{kind}:{'|'.join(subject)}:{now:%Y%m%d%H}"
    sig = RdEarly(key=key[:200], kind=kind, subject=subject, subject_key="|".join(subject)[:160], title=_title(subject)[:200], why=why[:500],
                  detected_at=now, first_at=min((_utc(i.at) for i in evidence), default=now), strength=round(strength, 3),  # type: ignore[type-var]
                  metrics=metrics, coverage={"majors_24h": len(coverage), "outlets": sorted({i.source for i in coverage})},
                  evidence=[{"item": i.id, "key": i.key, "title": i.title, "source": i.source, "tier": i.tier, "kind": i.kind, "at": _utc(i.at).isoformat()}  # type: ignore[union-attr]
                            for i in evidence[-12:]],
                  status="watching", outcome={}, narrative_id=narrative_id)
    db.add(sig)
    db.flush()
    return sig


# ------------------------------------------------------------------ detectors

def _pairs(i: RdItem) -> list[tuple[str, str]]:
    es = list(dict.fromkeys(i.entities or []))
    strong = ent.strong(es)
    out = []
    for a in strong:
        for b in es:
            if b != a and (ent.type_of(b) not in ent.STRONG or b > a):
                out.append((a, b))
    return out


def themes(db: Session, items: list[RdItem], now: datetime) -> int:
    day = now - timedelta(hours=24)
    recent: dict[tuple[str, str], list[RdItem]] = defaultdict(list)
    base: Counter[tuple[str, str]] = Counter()
    for i in items:
        if i.kind in ("community", "market"):
            continue  # market data is not a theme: "Bitcoin + Liquidations" every hour (replay 11-16..23)
        for p in _pairs(i):
            if _utc(i.at) >= day:  # type: ignore[operator]
                recent[p].append(i)
            else:
                base[p] += 1
    made = 0
    days = BASELINE.days
    for p, its in sorted(recent.items(), key=lambda kv: -len(kv[1])):
        n = len(its)
        if n < THEME_MIN or len({i.source for i in its}) < 2:
            continue
        rate = base[p] / days
        ratio = (n + 1) / (rate + 1)
        if ratio < THEME_RATIO:
            continue
        cov = _coverage(items, list(p), day, now)
        if len(cov) > QUIET_MAJORS:
            continue
        why = (f"{n} items in 24 hours from {len({i.source for i in its})} sources about {_title(list(p))}, against {rate:.1f} a day over the "
               f"previous {days} days; major outlets: {len(cov)}")
        if _add(db, "theme", list(p), why, now, its, {"count_24h": n, "baseline_per_day": round(rate, 2), "ratio": round(ratio, 2),
                                                     "sources": sorted({i.source for i in its})}, cov, min(1.0, math.log(ratio) / 3)):
            made += 1
    return made


def clusters(db: Session, items: list[RdItem], now: datetime) -> int:
    window = now - timedelta(hours=48)
    recent: dict[str, list[RdItem]] = defaultdict(list)
    base: Counter[str] = Counter()
    for i in items:
        if not (i.kind == "signal" and i.lane in ("filing", "exchange")):
            continue
        for e in i.entities or []:
            if _utc(i.at) >= window:  # type: ignore[operator]
                recent[e].append(i)
            else:
                base[e] += 1
    made = 0
    for e, its in recent.items():
        venues = {i.source for i in its}
        rate_48h = base[e] / (BASELINE.days / 2)
        if len(its) < CLUSTER_MIN or len(venues) < 2 or len(its) < 3 * max(rate_48h, 0.34):
            continue
        cov = _coverage(items, [e], now - timedelta(hours=24), now)
        if len(cov) > QUIET_MAJORS:
            continue
        why = f"{len(its)} primary announcements about {ent.name_of(e)} in 48 hours across {len(venues)} venues ({', '.join(sorted(venues))}); usually {rate_48h:.1f}"
        if _add(db, "cluster", [e], why, now, its, {"count_48h": len(its), "venues": sorted(venues), "baseline_per_48h": round(rate_48h, 2)}, cov,
                min(1.0, len(its) / 8)):
            made += 1
    return made


def community(db: Session, items: list[RdItem], now: datetime) -> int:
    from app.models.community import CommunityTopic

    made = 0
    for t in db.scalars(select(CommunityTopic).where(CommunityTopic.last_seen_at >= now - timedelta(hours=24), CommunityTopic.canonical_id.is_(None),
                                                     CommunityTopic.count_24h >= COMMUNITY_MIN)):
        if t.count_24h < 2 * max(t.count_prev_24h, 1):
            continue
        subject = ent.strong(ent.entities_of(f"{t.name} {' '.join(t.keywords or [])}"))[:1]
        if not subject:
            continue
        cov = _coverage(items, subject, now - timedelta(hours=24), now)
        if len(cov) > QUIET_MAJORS:
            continue
        its = [i for i in items if i.kind == "community" and (i.facts or {}).get("topic") == t.id] or \
              [i for i in items if _utc(i.at) >= now - timedelta(hours=24) and _about(i, subject)][-6:]  # type: ignore[operator]
        why = f"Community discussion of {ent.name_of(subject[0])} (\"{t.name}\"): {t.count_24h} messages in 24 hours, up from {t.count_prev_24h}; major outlets: {len(cov)}"
        if _add(db, "community", subject, why, now, its, {"topic": t.id, "count_24h": t.count_24h, "count_prev_24h": t.count_prev_24h,
                                                         "participants": t.participant_count}, cov, min(1.0, t.count_24h / max(1, t.count_prev_24h) / 6)):
            made += 1
    return made


def momentum(db: Session, items: list[RdItem], now: datetime) -> int:
    from app.radar import memory

    st, s = memory._state(db, now)
    seen: dict[str, Any] = dict(s.get("momentum") or {})
    made = 0
    for n in db.scalars(select(RdNarrative).where(RdNarrative.state != "fading")):
        cur = (n.stats or {}).get("momentum") or "steady"
        prev = seen.get(str(n.id)) or {}
        if cur != prev.get("m"):
            seen[str(n.id)] = {"m": cur, "since": now.isoformat(), "was": prev.get("m"), "was_since": prev.get("since")}
            calm_for = (now - datetime.fromisoformat(prev["since"])) if prev.get("since") else timedelta(0)
            if cur == "rising" and prev.get("m") in ("steady", "falling") and calm_for >= timedelta(hours=24):
                subject = list(n.entities or [])[:2]
                cov = _coverage(items, ent.strong(subject)[:1] or subject, now - timedelta(hours=24), now)
                if len(cov) <= MOMENTUM_QUIET:
                    its = [i for i in items if i.thread_id in set(n.thread_ids or [])][-8:]
                    why = f"\"{n.title}\" turned rising after {round(calm_for.total_seconds() / 3600)} hours {prev['m']}; major outlets in 24 hours: {len(cov)}"
                    if _add(db, "momentum", subject, why, now, its, {"narrative": n.id, "was": prev["m"], "calm_hours": round(calm_for.total_seconds() / 3600)},
                            cov, 0.6, narrative_id=n.id):
                        made += 1
    alive = {str(i) for i in db.scalars(select(RdNarrative.id))}
    s["momentum"] = {k: v for k, v in seen.items() if k in alive}  # audit 2026-12-01: never grows past the narratives that exist
    memory._save(st, s, now)
    return made


def viral_discussions(db: Session, items: list[RdItem], now: datetime) -> int:
    """An emerging discussion on X (the Viral Radar's topics): at least three independent accounts on one subject in the last 6 hours,
    growing against the 6 hours before, while major outlets carried it at most once in 24 hours. Tracked like every other early signal."""
    from app.models.radar import RdViral
    from app.radar import viral

    made = 0
    taken: list[set[str]] = []
    for t in viral.topics(db, now):
        if t["accounts"] < 3 or not t["growing"] or t["last_6h"] < 3:
            continue
        subject = [t["key"]]
        cov = _coverage(items, subject, now - timedelta(hours=24), now)
        if len(cov) > QUIET_MAJORS:
            continue
        rows = db.scalars(select(RdViral).where(RdViral.last_seen >= now - timedelta(hours=24)).order_by(RdViral.score.desc()).limit(300))
        posts = [v for v in rows if t["key"] in (v.entities or []) or t["key"].split(":", 1)[-1] in (v.cashtags or [])][:8]
        ids = {v.post_id for v in posts}
        if any(len(ids & seen) >= 0.8 * max(1, len(ids)) for seen in taken):
            continue  # the same posts under another name (Silver and $SLV): one discussion
        taken.append(ids)
        why = (f"{t['posts']} posts on X about {t['subject']} from {t['accounts']} accounts ({t['small_accounts']} small), {t['last_6h']} in 6 hours "
               f"against {t['prev_6h']} before; major outlets: {len(cov)}")
        if _open(db, "viral", subject, now):
            continue
        sig = RdEarly(key=f"viral:{t['key']}:{now:%Y%m%d%H}"[:200], kind="viral", subject=subject, subject_key=t["key"][:160], title=t["subject"][:200],
                      why=why[:500], detected_at=now, first_at=min((_utc(v.posted_at) for v in posts), default=now), strength=min(1.0, t["accounts"] / 8),  # type: ignore[type-var]
                      metrics={"posts": t["posts"], "accounts": t["accounts"], "small_accounts": t["small_accounts"], "velocity_per_h": t["velocity_per_h"]},
                      coverage={"majors_24h": len(cov), "outlets": sorted({i.source for i in cov})},
                      evidence=[{"item": None, "key": f"x:{v.post_id}", "title": v.text[:300], "source": f"@{v.handle}", "tier": 3, "kind": "x",
                                 "at": _utc(v.posted_at).isoformat(), "url": v.url} for v in posts],  # type: ignore[union-attr]
                      status="watching", outcome={})
        db.add(sig)
        db.flush()
        made += 1
    return made


def detect(db: Session, now: datetime, settings: Any = None) -> dict[str, int]:
    # the thresholds: defaults, or the owner's accepted overrides (R10, app/radar/learning: never changed silently)
    global THEME_MIN, THEME_RATIO, CLUSTER_MIN, COMMUNITY_MIN, QUIET_MAJORS
    from app.radar.learning import param

    THEME_MIN, THEME_RATIO = int(param(db, "early.theme_min", now)), float(param(db, "early.theme_ratio", now))
    CLUSTER_MIN, COMMUNITY_MIN = int(param(db, "early.cluster_min", now)), int(param(db, "early.community_min", now))
    QUIET_MAJORS = int(param(db, "early.quiet_majors", now))
    items = _items(db, now - BASELINE - timedelta(days=1))
    out = {"theme": themes(db, items, now), "cluster": clusters(db, items, now), "community": community(db, items, now),
           "momentum": momentum(db, items, now), "viral": viral_discussions(db, items, now)}
    db.commit()
    return out


# ------------------------------------------------------------------ tracking

def _move(db: Session, subject: list[str], start: datetime, end: datetime, now: datetime) -> dict[str, Any] | None:
    from app.radar.claims import INSTRUMENT, _closes

    inst = next((INSTRUMENT[s] for s in subject if s in INSTRUMENT), None)
    if inst is None:
        return None
    series = [(d, float(c)) for d, c in _closes(db, now).get(inst, [])]
    if len(series) < 12:
        return None
    rets = [abs(math.log(b / a)) for (_, a), (_, b) in zip(series, series[1:]) if a > 0 and b > 0]
    typical = statistics.median(rets[-30:]) if rets else 0.0
    d0 = start.date().isoformat()
    before = [c for d, c in series if d <= d0]
    after = [(d, c) for d, c in series if d0 < d <= end.date().isoformat()]
    if not before or not after or not typical:
        return None
    base = before[-1]
    d, c = max(after, key=lambda r: abs(math.log(r[1] / base)))
    size = abs(math.log(c / base))
    return {"instrument": inst, "from": base, "to": c, "on": d, "pct": round(100 * (c / base - 1), 2), "typical_pct": round(100 * typical, 2),
            "unusual": size >= MOVE_FACTOR * typical * max(1, len(after)) ** 0.5}


def track(db: Session, now: datetime, settings: Any = None) -> dict[str, int]:
    """Follow every watching signal: what came next, and once it is clear (or after seven days) useful or noise."""
    done = Counter()
    watching = list(db.scalars(select(RdEarly).where(RdEarly.status == "watching")))
    if not watching:
        return {}
    items = _items(db, min(_utc(w.detected_at) for w in watching) - timedelta(hours=1))  # type: ignore[type-var,operator]
    for w in watching:
        if (w.outcome or {}).get("by") == "owner":
            continue
        start = _utc(w.detected_at)
        end = min(now, start + HORIZON)  # type: ignore[operator]
        strong = ent.strong(w.subject or []) or list(w.subject or [])
        later = [i for i in items if start < _utc(i.at) <= end and _about(i, strong)]  # type: ignore[operator]
        majors = [i for i in later if _major(i)]
        outlets = sorted({i.source for i in majors})
        first_major = min((_utc(i.at) for i in majors), default=None)  # type: ignore[type-var]
        comp = None
        for p in db.scalars(select(TbPost).where(TbPost.posted_at > start, TbPost.posted_at <= end).order_by(TbPost.posted_at)):
            if all(s in set(ent.entities_of(p.headline)) for s in strong):
                comp = {"source": p.source, "headline": p.headline[:200], "at": _utc(p.posted_at).isoformat()}  # type: ignore[union-attr]
                break
        narr = None
        if w.kind != "momentum":
            for n in db.scalars(select(RdNarrative).where(RdNarrative.discovered_at > start, RdNarrative.discovered_at <= end)):
                if all(s in (n.entities or []) for s in strong[:1]):
                    narr = {"id": n.id, "title": n.title, "at": _utc(n.discovered_at).isoformat()}  # type: ignore[union-attr]
                    break
        move = _move(db, strong, start, end, now)  # type: ignore[arg-type]
        from app.terminal import benchmark as bench

        desks_paused = comp is None and bench.desks_unknown(db, end)  # type: ignore[arg-type]
        reasons = []
        if len(outlets) >= USEFUL_MAJORS:
            reasons.append(f"{len(outlets)} major outlets followed ({', '.join(outlets[:4])})")
        if comp:
            reasons.append(f"{comp['source']} covered it")
        if narr:
            reasons.append(f"a narrative formed: {narr['title']}")
        if move and move.get("unusual"):
            reasons.append(f"{move['instrument']} moved {move['pct']:+.1f}% (typical {move['typical_pct']:.1f}% a day)")
        firsts = [t for t in (first_major if len(outlets) >= USEFUL_MAJORS else None, datetime.fromisoformat(comp["at"]) if comp else None) if t]
        lead = round((min(firsts) - start).total_seconds() / 60) if firsts else None  # type: ignore[operator]
        w.outcome = {"checked_at": now.isoformat(), "majors_after": len(majors), "outlets_after": outlets, "first_major_at": first_major.isoformat() if first_major else None,
                     "competitor": comp, "narrative": narr, "move": move, "lead_min": lead, "reasons": reasons,
                     "competitor_check": "paused: benchmark desks not read (Telegram terms)" if desks_paused else "checked",
                     "developments": [{"key": i.key, "title": i.title, "source": i.source, "tier": i.tier, "at": _utc(i.at).isoformat()} for i in later[:20]]}  # type: ignore[union-attr]
        if reasons:
            w.status, w.settled_at = "useful", now
            done["useful"] += 1
        elif now - start >= HORIZON:  # type: ignore[operator]
            w.status, w.settled_at = "noise", now
            w.outcome = {**w.outcome, "reasons": [f"nothing followed within {HORIZON.days} days"
                                                  + (" (benchmark desks not checked: Telegram reads paused)" if desks_paused else "")]}
            done["noise"] += 1
    db.commit()
    return dict(done)


def decide(db: Session, sid: int, status: str, note: str, now: datetime) -> RdEarly:
    if status not in ("useful", "noise", "dismissed"):
        raise ValueError("status must be useful | noise | dismissed")
    w = db.get(RdEarly, sid)
    if w is None:
        raise LookupError("no such signal")
    w.status, w.settled_at = status, now
    w.outcome = {**(w.outcome or {}), "by": "owner", "owner_note": note[:300]}
    db.commit()
    return w


def scoreboard(db: Session, now: datetime, days: int = 30) -> dict[str, Any]:
    rows = list(db.scalars(select(RdEarly).where(RdEarly.detected_at >= now - timedelta(days=days), RdEarly.status != "dismissed")))
    out: dict[str, Any] = {"days": days, "kinds": {}}
    for k in [*KINDS, "all"]:  # viral: the Viral Radar's emerging discussions
        rs = rows if k == "all" else [r for r in rows if r.kind == k]
        c = Counter(r.status for r in rs)
        judged = c["useful"] + c["noise"]
        leads = sorted(int(r.outcome["lead_min"]) for r in rs if r.status == "useful" and (r.outcome or {}).get("lead_min") is not None)
        out["kinds"][k] = {"label": KINDS.get(k, "All signals"), "signals": len(rs), "useful": c["useful"], "noise": c["noise"], "watching": c["watching"],
                           "precision_pct": round(100 * c["useful"] / judged, 1) if judged else None,
                           "median_lead_min": leads[len(leads) // 2] if leads else None}
    return out


def out(w: RdEarly) -> dict[str, Any]:
    return {"id": w.id, "kind": w.kind, "label": KINDS.get(w.kind, w.kind), "subject": [{"key": s, "name": ent.name_of(s)} for s in w.subject or []],
            "title": w.title, "why": w.why, "detected_at": _utc(w.detected_at).isoformat(), "first_at": _utc(w.first_at).isoformat() if w.first_at else None,  # type: ignore[union-attr]
            "strength": w.strength, "metrics": w.metrics, "coverage": w.coverage, "evidence": w.evidence, "status": w.status,
            "settled_at": _utc(w.settled_at).isoformat() if w.settled_at else None, "outcome": w.outcome, "narrative_id": w.narrative_id}  # type: ignore[union-attr]


def view(db: Session, now: datetime) -> dict[str, Any]:
    rows = list(db.scalars(select(RdEarly).where(RdEarly.detected_at >= now - timedelta(days=30)).order_by(RdEarly.detected_at.desc()).limit(200)))
    return {"watching": [out(w) for w in rows if w.status == "watching"], "settled": [out(w) for w in rows if w.status in ("useful", "noise")][:60],
            "scoreboard": scoreboard(db, now), "kinds": KINDS}


def prune(db: Session, now: datetime) -> int:
    """Early signals are compact records of the radar's own measurements: kept with the claims, 5 years."""
    old = list(db.scalars(select(RdEarly).where(RdEarly.detected_at < now - timedelta(days=5 * 365))))
    for w in old:
        db.delete(w)
    db.commit()
    return len(old)
