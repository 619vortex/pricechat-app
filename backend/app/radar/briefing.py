"""R9 of the Intelligence Radar: the Daily Intelligence Briefing (owner, 2026-12-01 overnight brief).

Six questions, answered from what the radar already knows, every line traceable to its evidence:
1. What changed in the last 24 hours?        what really changed in developing stories, new narratives, settled claims, confirmed contradictions
2. What narratives are accelerating?          narratives rising or newly identified, and stories gathering pace
3. What important stories are competitors missing?  on-record stories of the day (two or more sources, or a primary source) that no
                                              benchmark desk (tb_posts) has carried
4. What is going viral?                       the Viral Radar's leaders, each with its verification (reach is never evidence)
5. What should we watch tomorrow?             catalysts in the next 48 hours, claim deadlines, early signals being watched
6. What original findings are ready to publish?  findings waiting for the owner whose sources are cleared, and verified viral drafts
                                              (publishing still needs the owner; nothing here sends anything)
A compact copy of each day's briefing is kept (radar.state "briefings", 30 days) so R10 can measure what it got right.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.benchmark import TbPost
from app.models.findings import TmFinding
from app.models.radar import RdCatalyst, RdClaim, RdContradiction, RdEarly, RdItem, RdNarrative, RdThread, RdViral
from app.radar import entities as ent
from app.radar import value


def _utc(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def _iso(t: datetime | None) -> str | None:
    t = _utc(t)
    return t.isoformat() if t else None


def changed(db: Session, now: datetime) -> list[dict[str, Any]]:
    since = now - timedelta(hours=24)
    out: list[dict[str, Any]] = []
    for t in db.scalars(select(RdThread).where(RdThread.last_at >= since)):
        for c in t.changes or []:
            if c.get("at", "") >= since.isoformat()[:19]:
                out.append({"kind": "development", "at": c["at"], "text": f"{t.title}: {c['what']}", "thread": t.id})
    for n in db.scalars(select(RdNarrative).where(RdNarrative.discovered_at >= since)):
        out.append({"kind": "narrative", "at": _iso(n.discovered_at), "text": f"New narrative: {n.title} ({n.level} confidence)", "narrative": n.id})
    for c in db.scalars(select(RdClaim).where(RdClaim.resolved_at >= since, RdClaim.status.in_(("fulfilled", "partially_fulfilled", "cancelled", "contradicted", "delayed")))):
        out.append({"kind": "claim", "at": _iso(c.resolved_at), "text": f"{c.speaker}: “{c.claim[:120]}” · {c.status.replace('_', ' ')}", "claim": c.id})
    for x in db.scalars(select(RdContradiction).where(RdContradiction.updated_at >= since, RdContradiction.status == "confirmed")):
        out.append({"kind": "contradiction", "at": _iso(x.updated_at), "text": f"Confirmed contradiction ({x.kind}) in a developing story", "thread": x.thread_id})
    out.sort(key=lambda r: r.get("at") or "", reverse=True)
    return out[:15]


def accelerating(db: Session, now: datetime) -> list[dict[str, Any]]:
    out = []
    for n in db.scalars(select(RdNarrative).where(RdNarrative.state != "fading").order_by(RdNarrative.confidence.desc())):
        mom = (n.stats or {}).get("momentum")
        if mom == "rising" or n.state == "emerging":
            out.append({"narrative": n.id, "title": n.title, "level": n.level, "confidence": n.confidence, "momentum": mom, "state": n.state,
                        "latest": (n.latest or {}).get("title"), "latest_key": (n.latest or {}).get("key"), "first_at": _iso(n.first_at)})
    return out[:6]


def _covered(db: Session, title: str, strong: list[str], since: datetime) -> dict[str, Any] | None:
    from app.terminal.edmemory import lexical

    for p in db.scalars(select(TbPost).where(TbPost.posted_at >= since).order_by(TbPost.posted_at).limit(3000)):
        keys = set(ent.entities_of(p.headline))
        if strong and strong[0] in keys and lexical(p.headline, title) >= 0.25:
            return {"source": p.source, "at": _iso(p.posted_at), "headline": p.headline}
    return None


def competitors_missing(db: Session, now: datetime) -> list[dict[str, Any]]:
    """On-record stories of the last 24 hours (two or more sources, or a primary source) that no benchmark desk carried. Empty while the
    Telegram reads are paused: "no desk carried it" can't be known then (desks_paused() says so)."""
    if desks_paused(db, now):
        return []
    since = now - timedelta(hours=24)
    out = []
    for t in db.scalars(select(RdThread).where(RdThread.last_at >= since).order_by(RdThread.last_at.desc()).limit(200)):
        items = list(db.scalars(select(RdItem).where(RdItem.thread_id == t.id)))
        record = [i for i in items if i.tier <= 1]
        if not record or (len({i.source for i in record}) < 2 and not any(i.tier == 0 for i in record)):
            continue
        strong = ent.strong(t.entities or [])
        if not strong:
            continue
        first = min(_utc(i.at) for i in items)  # type: ignore[type-var]
        if _covered(db, t.title, strong, first - timedelta(hours=12)):  # type: ignore[operator]
            continue
        best = min(record, key=lambda i: (i.tier, _utc(i.at)))  # type: ignore[arg-type,return-value]
        v = value.of_items(items, t.title)
        # a genuine exclusive has value to traders; the rest are stories the desks left alone because they are not market news
        # (out-of-sample replay 11-23..30: 21 exclusives and 51 ignored stories were one list)
        cls = "exclusive" if v["level"] != "low" and not any(r.startswith("no clear market channel") for r in v["reasons"]) else "ignored"
        out.append({"thread": t.id, "title": t.title, "sources": sorted({i.source for i in record})[:4], "first_at": _iso(first), "key": best.key,
                    "url": best.url, "state": t.state, "value": v["score"], "value_level": v["level"], "why_it_matters": v["reasons"], "class": cls})
    out.sort(key=lambda m: -m["value"])
    return out[:20]


def desks_paused(db: Session, now: datetime) -> str | None:
    """The reason competitor gaps can't be measured now (Telegram reads paused, the desk data stops before now), else None."""
    from app.terminal import benchmark as bench

    if bench.desks_unknown(db, now):
        return ("Paused: the benchmark desks are Telegram channels, not read since Telegram reads were paused (TELEGRAM_PREVIEW_READS=off); "
                "no story is called missed by competitors meanwhile.")
    return None


def going_viral(db: Session, now: datetime) -> list[dict[str, Any]]:
    out = []
    for v in db.scalars(select(RdViral).where(RdViral.last_seen >= now - timedelta(hours=24)).order_by(RdViral.score.desc()).limit(30)):
        if (v.scores or {}).get("relevance", 0) < 0.3:
            continue
        out.append({"post": v.id, "handle": v.handle, "url": v.url, "text": v.story or v.text, "kind": v.kind, "score": v.score,
                    "verification": (v.verification or {}).get("status", "pending"), "small_account": bool((v.scores or {}).get("small_account"))})
    return out[:5]


def watch(db: Session, now: datetime) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for c in db.scalars(select(RdCatalyst).where(RdCatalyst.at >= now, RdCatalyst.at <= now + timedelta(hours=48)).order_by(RdCatalyst.at)):
        out.append({"kind": "catalyst", "at": _iso(c.at), "text": c.title, "official": c.official, "source": c.source, "url": c.source_url})
    for c in db.scalars(select(RdClaim).where(RdClaim.status.in_(("open", "delayed")), RdClaim.deadline >= now, RdClaim.deadline <= now + timedelta(hours=48))):
        out.append({"kind": "deadline", "at": _iso(c.deadline), "text": f"{c.speaker}: “{c.claim[:120]}”", "claim": c.id})
    for w in db.scalars(select(RdEarly).where(RdEarly.status == "watching", RdEarly.detected_at >= now - timedelta(hours=72)).order_by(RdEarly.strength.desc()).limit(4)):
        from app.radar.early import KINDS

        out.append({"kind": "early_signal", "at": _iso(w.detected_at), "text": f"{w.title} ({KINDS.get(w.kind, w.kind).lower()})", "why": w.why, "signal": w.id})
    out.sort(key=lambda r: (r["kind"] != "catalyst", r.get("at") or ""))
    return out[:10]


def ready(db: Session, now: datetime, settings: Any) -> list[dict[str, Any]]:
    from app.terminal import findings as tf

    out = []
    for f in db.scalars(select(TmFinding).where(TmFinding.status == "pending").order_by(TmFinding.score.desc()).limit(20)):
        missing = tf.rights_missing(f, settings)
        out.append({"kind": "finding", "id": f.id, "text": f.headline, "finding_kind": f.kind, "publishable": f.cleared and not missing,
                    "waiting_for": missing})
    for v in db.scalars(select(RdViral).where(RdViral.last_seen >= now - timedelta(hours=24)).order_by(RdViral.score.desc()).limit(50)):
        if (v.draft or {}).get("label") == "verified news":
            out.append({"kind": "viral_draft", "id": v.id, "text": v.draft["text"], "publishable": False, "waiting_for": ["your review (internal draft)"]})
    return out[:8]


def build(db: Session, now: datetime, settings: Any) -> dict[str, Any]:
    gaps = competitors_missing(db, now)
    b = {"at": now.isoformat(), "changed": changed(db, now), "accelerating": accelerating(db, now),
         "missing": [m for m in gaps if m["class"] == "exclusive"][:8], "ignored": [m for m in gaps if m["class"] == "ignored"][:8],
         "viral": going_viral(db, now), "watch": watch(db, now), "ready": ready(db, now, settings), "desks_paused": desks_paused(db, now)}
    from app.radar import top

    b["top"] = top.rank(db, now, b["missing"])
    b["summary"] = summary(b)
    return b


def summary(b: dict[str, Any]) -> list[str]:
    s = []
    if b["changed"]:
        s.append(f"{len(b['changed'])} real developments in 24 hours; first: {b['changed'][0]['text'][:140]}")
    if b["accelerating"]:
        s.append("Accelerating: " + "; ".join(f"{n['title'][:70]} ({n['level']})" for n in b["accelerating"][:3]))
    if b.get("desks_paused"):
        s.append("Competitor gaps: paused (the benchmark desks are Telegram data; Telegram reads are paused)")
    elif b["missing"]:
        s.append(f"{len(b['missing'])} exclusive{'' if len(b['missing']) == 1 else 's'} no benchmark desk has carried; top: {b['missing'][0]['title'][:100]}")
    if b["viral"]:
        v = b["viral"][0]
        s.append(f"Most viral: @{v['handle']} ({v['kind']}, {v['verification']}): {v['text'][:100]}")
    if b["watch"]:
        s.append("Watch: " + "; ".join(w["text"][:70] for w in b["watch"][:3]))
    pub = [r for r in b["ready"] if r["publishable"]]
    s.append(f"{len(pub)} finding{'' if len(pub) == 1 else 's'} ready to publish on your approval"
             + (f", {len(b['ready']) - len(pub)} waiting (rights or review)" if len(b["ready"]) > len(pub) else ""))
    return s


def snapshot(db: Session, now: datetime, settings: Any) -> bool:
    """Once a day (after 06:00 UTC): keep a compact copy for R10's measurements (30 days)."""
    from app.radar import memory

    if now.hour < 6:
        return False
    st, s = memory._state(db, now)
    days = dict(s.get("briefings") or {})
    day = now.strftime("%Y-%m-%d")
    if day in days:
        return False
    b = build(db, now, settings)
    days[day] = {"missing": [{"thread": m["thread"], "title": m["title"], "first_at": m["first_at"]} for m in b["missing"]],
                 "accelerating": [{"narrative": n["narrative"], "title": n["title"]} for n in b["accelerating"]],
                 "watch": [{"kind": w["kind"], "text": w["text"], "at": w["at"]} for w in b["watch"]], "summary": b["summary"]}
    s["briefings"] = dict(sorted(days.items())[-30:])
    memory._save(st, s, now)
    db.commit()
    return True
