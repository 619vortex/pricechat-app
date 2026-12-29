"""Research Desk (owner, 2026-12-01: "I want Terminal to actively investigate financial developments, not just monitor feeds").

Built on what the radar already holds, no parallel system (owner, same day: "Stop adding features that duplicate existing capabilities"):

1. Questions. Opened only from important, unanswered things the radar already has, each with its value to traders (app/radar/value):
   - confirm   a valuable report from one source so far ("Has it been confirmed on the record?");
   - resolve   a pending contradiction between two on-record reports ("Which is right?");
   - verify    an unverified viral claim with market relevance ("Is it true?");
   - deadline  a significant claim whose deadline is within 14 days ("Will it happen?");
   - signal    an early signal being watched ("Is this a real development?");
   - evidence  a rising narrative with no primary source yet ("Is there primary evidence?").
   Quality over quantity: value 50+, at most 4 new a day and 8 under investigation at once.
2. Investigation, every pass, in Terminal's own memory (180 days of compact metadata from permitted feeds, primary sources first): each
   new report about the subject is read as supporting, contradicting or context by rules (similar words and on the record; a denial; an
   official or primary source). Nothing is fetched that the radar does not already read; no paid source is added.
3. History: earlier events on the same subjects (14..180 days old) and earlier research, so a discovery is seen against what came before.
4. Gaps: whether any benchmark desk has covered the subject; an answered question no desk has explored is marked as a gap.
5. The answer: supported (two independent on-record sources or a primary), contradicted (an on-record denial or the opposite measured),
   mixed (both). Confidence high / medium / low from the evidence alone. A deadline or signal question takes the claim tracker's or the
   early-signal tracker's own outcome. No decisive evidence in 7 days: unanswered, still watched for 30 days, reopened by new evidence.
6. The report: a short original summary written from the evidence (the PC may word it, after the AI editor; any figure it writes must be
   in the evidence, else the rules' wording is used), with sources, confidence, what is still unknown, and history.
7. Publication: a high-confidence answer worth publishing becomes a pending Finding (kind research) for the owner; nothing publishes itself.
8. "What Terminal discovered today": answers, decisive new evidence and gaps of the day, in plain sentences; never system statistics.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.radar import RdClaim, RdContradiction, RdEarly, RdItem, RdNarrative, RdResearch, RdThread, RdViral
from app.radar import entities as ent
from app.radar import pc, value

MIN_VALUE = 50.0
NEW_PER_DAY = 4
OPEN_MAX = 8
ANSWER_WINDOW = timedelta(days=7)
WATCH_WINDOW = timedelta(days=30)
DENY = re.compile(r"\b(denies|denied|deny|refutes?|untrue|not true|false report|patently false|no plans? to|has no plans|never happened)\b", re.I)
NUM = re.compile(r"\d+(?:[.,]\d+)?")
REPORT_SYSTEM = ("You write a short research note for traders from the evidence given, and nothing else. Two or three sentences: the answer, "
                 "how sure it is and why, and what is still unknown. Name sources as given. Never add a fact, figure or name that is not in "
                 "the evidence. Never speculate about motives. Answer in JSON.")
REPORT_SCHEMA: dict[str, Any] = {"type": "object", "additionalProperties": False, "required": ["answer", "unknowns"],
                                 "properties": {"answer": {"type": "string", "maxLength": 500}, "unknowns": {"type": "string", "maxLength": 240}}}


def _utc(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def _iso(t: datetime | None) -> str | None:
    t = _utc(t)
    return t.isoformat() if t else None


def _log(r: RdResearch, now: datetime, what: str) -> None:
    r.log = [*(r.log or []), {"at": now.isoformat(), "what": what[:240]}][-40:]


# ------------------------------------------------------------------ 1. questions

def _name(title: str) -> list[str]:
    """A company the radar has no entity for, followed by its name (the headline's leading proper name, two words or more, or one long one)."""
    m = value.NAME.match(title or "")
    if not m:
        return []
    nm = m.group(1).strip()
    return [f"name:{nm}"] if (" " in nm or len(nm) >= 6) and nm.lower() not in ("breaking", "update", "exclusive") else []

def candidates(db: Session, now: datetime) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for it in db.scalars(select(RdItem).where(RdItem.at >= now - timedelta(hours=12), RdItem.kind == "news", RdItem.tier <= 1).order_by(RdItem.at.desc()).limit(200)):
        th = db.get(RdThread, it.thread_id) if it.thread_id else None
        if th is not None and th.sources_n >= 2:
            continue
        v = value.score(it.title, sources=1, on_record=1, primary=it.tier == 0, entities=it.entities or [], sector=it.sector)
        out.append({"key": f"confirm:{it.key}", "kind": "confirm", "question": f"Is it confirmed? “{it.title[:200]}” ({it.source}, one source so far)",
                    "claim": it.title, "subject": ent.strong(it.entities or [])[:3] or _name(it.title), "origin": f"rd_item:{it.id}", "value": v["score"]})
    for c in db.scalars(select(RdContradiction).where(RdContradiction.status == "pending")):
        a, b = (c.detail or {}).get("a", {}), (c.detail or {}).get("b", {})
        th = db.get(RdThread, c.thread_id)
        v = value.score(str(a.get("title") or ""), sources=2, on_record=2, entities=(th.entities if th else []) or [])
        out.append({"key": f"resolve:{c.id}", "kind": "resolve", "question": f"Which is right? “{str(a.get('title'))[:120]}” ({a.get('source')}) or “{str(b.get('title'))[:120]}” ({b.get('source')})",
                    "claim": str(b.get("title") or "")[:300], "subject": ent.strong((th.entities if th else []) or [])[:3], "origin": f"rd_contradiction:{c.id}",
                    "value": v["score"] + 5})
    for p in db.scalars(select(RdViral).where(RdViral.last_seen >= now - timedelta(hours=24)).order_by(RdViral.score.desc()).limit(20)):
        if (p.verification or {}).get("status") in ("verified", "disputed") or p.kind not in ("news", "rumour", "rumor"):
            continue
        text = p.story or p.text
        v = value.score(text, entities=p.entities or [], sector=p.sector)
        out.append({"key": f"verify:{p.post_id}", "kind": "verify", "question": f"Is it true? @{p.handle} on X: “{text[:200]}”", "claim": text[:300],
                    "subject": ent.strong(p.entities or [])[:3], "origin": f"rd_viral:{p.id}", "value": v["score"]})
    for c in db.scalars(select(RdClaim).where(RdClaim.status.in_(("open", "delayed")), RdClaim.significant.is_(True), RdClaim.deadline.isnot(None))):
        dl = _utc(c.deadline)
        if dl is None or not (now <= dl <= now + timedelta(days=14)):
            continue
        out.append({"key": f"deadline:{c.id}", "kind": "deadline", "question": f"Will it happen by {dl:%b %d}? {c.speaker}: “{c.claim[:180]}”",
                    "claim": c.claim[:300], "subject": list(dict.fromkeys([c.speaker_key, *(c.subject or [])]))[:3], "origin": f"rd_claim:{c.id}", "value": 60.0})
    for w in db.scalars(select(RdEarly).where(RdEarly.status == "watching", RdEarly.detected_at >= now - timedelta(hours=48))):
        its = [db.get(RdItem, e.get("item")) for e in (w.evidence or [])[:6] if e.get("item")]
        v = value.of_items([i for i in its if i is not None])
        out.append({"key": f"signal:{w.id}", "kind": "signal", "question": f"Is “{w.title}” a real development or noise?", "claim": w.why[:300],
                    "subject": list(w.subject or [])[:3], "origin": f"rd_early:{w.id}", "value": v["score"] + 4 * w.strength})
    for n in db.scalars(select(RdNarrative).where(RdNarrative.state != "fading")):
        if (n.stats or {}).get("momentum") != "rising" or any(int(e.get("tier", 2)) == 0 for e in n.evidence or []):
            continue
        its = [db.get(RdItem, e.get("item")) for e in (n.evidence or [])[:6] if e.get("item")]
        v = value.of_items([i for i in its if i is not None])
        out.append({"key": f"evidence:{n.id}", "kind": "evidence", "question": f"Is there primary evidence behind “{n.title[:180]}”?", "claim": n.title[:300],
                    "subject": list(n.entities or [])[:3], "origin": f"rd_narrative:{n.id}", "value": 0.7 * v["score"] + 30 * n.confidence})
    return [c for c in out if c["subject"]]


def open_new(db: Session, now: datetime) -> int:
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    opened_today = len(list(db.scalars(select(RdResearch.id).where(RdResearch.opened_at >= today))))
    open_n = len(list(db.scalars(select(RdResearch.id).where(RdResearch.status == "investigating"))))
    made = 0
    for c in sorted(candidates(db, now), key=lambda c: -c["value"]):
        if c["value"] < MIN_VALUE or opened_today + made >= NEW_PER_DAY or open_n + made >= OPEN_MAX:
            break
        if db.scalar(select(RdResearch.id).where(RdResearch.key == c["key"][:160])) is not None:
            continue
        r = RdResearch(key=c["key"][:160], kind=c["kind"], question=c["question"][:300], claim=c["claim"][:300], subject=c["subject"], origin=c["origin"],
                       value=round(c["value"], 1), status="investigating", opened_at=now, evidence=[], history=[], log=[], report={}, gap={})
        _log(r, now, "opened: " + c["question"][:200])
        db.add(r)
        made += 1
    db.commit()
    return made


# ------------------------------------------------------------------ 2-4. investigation, history, gaps

def role(r: RdResearch, it: RdItem) -> tuple[str, str] | None:
    """How a report bears on the question: supports / contradicts / context, with why; None if it doesn't."""
    from app.terminal.edmemory import lexical

    names = [k.split(":", 1)[1].lower() for k in r.subject or [] if k.startswith("name:")]
    if not (set(r.subject or []) & set(it.entities or []) or any(n in it.title.lower() for n in names)):
        return None
    alike = lexical(ent.without_names(it.title), ent.without_names(r.claim))
    on_record = it.tier <= 1 and not (it.facts or {}).get("hedged")
    if DENY.search(it.title) and alike >= 0.15 and it.tier <= 1:  # a denial reads as hedged ("denies plans to…") but is itself on the record
        return "contradicts", f"{it.source} denies it on the record"
    if on_record and alike >= 0.3:
        return "supports", f"{it.source} reports the same on the record" + (" (primary source)" if it.tier == 0 else "")
    if it.tier == 0 and alike >= 0.15:
        return "supports", f"a primary source ({it.source}) on the same subject"
    if alike >= 0.2:
        return "context", f"{it.source} on the same subject"
    return None


def history(db: Session, r: RdResearch, now: datetime) -> list[dict[str, Any]]:
    """Earlier events on the same subjects (14..180 days old), primary sources and major outlets first, and earlier answered research."""
    out: list[dict[str, Any]] = []
    subj = set(r.subject or [])
    for it in db.scalars(select(RdItem).where(RdItem.at <= now - timedelta(days=14), RdItem.at >= now - timedelta(days=180), RdItem.kind == "news")
                         .order_by(RdItem.tier, RdItem.at.desc()).limit(400)):
        if len(subj & set(it.entities or [])) >= min(2, len(subj)):
            out.append({"title": it.title, "at": _iso(it.at), "source": it.source, "url": it.url, "why": "earlier on the same subjects"})
        if len(out) >= 3:
            break
    for p in db.scalars(select(RdResearch).where(RdResearch.status == "answered", RdResearch.id != (r.id or 0)).order_by(RdResearch.answered_at.desc()).limit(50)):
        if subj & set(p.subject or []):
            out.append({"title": p.report.get("headline") or p.question, "at": _iso(p.answered_at), "source": "Terminal research", "url": None,
                        "why": f"earlier research: {p.verdict}"})
            break
    return out


def gap(db: Session, r: RdResearch) -> dict[str, Any]:
    """Only for questions of fact (confirm, resolve, verify, evidence): a signal or a deadline is not a story a desk could have explored."""
    from app.radar.briefing import _covered

    if r.kind in ("signal", "deadline"):
        return {}

    hit = _covered(db, r.claim, list(r.subject or []), _utc(r.opened_at) - timedelta(hours=24))  # type: ignore[operator]
    from app.terminal import benchmark as bench

    if not hit and bench.desks_unknown(db, datetime.now(timezone.utc)):  # Telegram reads paused: unknown, never "no desk covered it"
        return {"covered": None, "paused": bench.PAUSED}
    return {"covered": bool(hit), "by": hit.get("source") if hit else None, "at": hit.get("at") if hit else None}


def _verdict(ev: list[dict[str, Any]], origin_source: str | None = None, primary_needed: bool = False) -> tuple[str, str]:
    """origin_source: the on-record outlet whose report raised a confirm question counts as one source, never as confirmation by itself."""
    sup = [e for e in ev if e["role"] == "supports"]
    con = [e for e in ev if e["role"] == "contradicts"]
    sup_src, con_src = {e["source"] for e in sup}, {e["source"] for e in con}
    if sup_src and origin_source:
        sup_src = sup_src | {origin_source}
    primary = any(e["tier"] == 0 for e in sup)
    if primary_needed and not primary:
        sup_src = set()  # major outlets repeating a narrative are not the primary evidence the question asks for
    if sup_src and con_src:
        return "mixed", "medium" if len(sup_src) + len(con_src) >= 3 else "low"
    if con_src:
        return "contradicted", "high" if len(con_src) >= 2 or any(e["tier"] == 0 for e in con) else "medium"
    if primary or len(sup_src) >= 3:
        return "supported", "high"
    if len(sup_src) >= 2:
        return "supported", "medium"
    return "", ""


def investigate(db: Session, now: datetime, settings: Any) -> dict[str, int]:
    n = {"checked": 0, "evidence": 0, "answered": 0, "unanswered": 0, "reopened": 0}
    rows = list(db.scalars(select(RdResearch).where(RdResearch.status.in_(("investigating", "unanswered", "answered")))))
    for r in rows:
        opened = _utc(r.opened_at)
        if r.status == "answered" and now - (_utc(r.answered_at) or now) > WATCH_WINDOW:  # type: ignore[operator]
            continue
        if r.status == "unanswered" and now - opened > WATCH_WINDOW:  # type: ignore[operator]
            continue
        since = _utc(r.checked_at) or (opened - timedelta(hours=24))  # type: ignore[operator]
        known = {e.get("item") for e in r.evidence or []}
        if r.origin.startswith("rd_narrative:"):
            n_ = db.get(RdNarrative, int(r.origin.split(":", 1)[1]))
            known |= {e.get("item") for e in ((n_.evidence or []) if n_ else [])}  # a narrative's own reports cannot prove it
        own = None  # the report that raised a confirm question, and its outlet: neither can confirm itself
        if r.origin.startswith("rd_item:"):
            o = db.get(RdItem, int(r.origin.split(":", 1)[1]))
            own = (o.id, o.source) if o is not None else None
        new = []
        for it in db.scalars(select(RdItem).where(RdItem.at >= since - timedelta(minutes=5), RdItem.at <= now, RdItem.kind.in_(("news", "update", "signal")))
                             .order_by(RdItem.at).limit(500)):
            if it.id in known or (own and (it.id == own[0] or it.source == own[1])) or it.title.strip().lower() == r.claim.strip().lower():
                continue
            got = role(r, it)
            if got is None:
                continue
            new.append({"item": it.id, "key": it.key, "title": it.title, "source": it.source, "tier": it.tier, "at": _iso(it.at), "url": it.url, "role": got[0], "why": got[1]})
        r.checked_at = now
        n["checked"] += 1
        if new:
            r.evidence = [*(r.evidence or []), *new][-30:]
            n["evidence"] += len(new)
            for e in new:
                if e["role"] != "context":
                    _log(r, now, f"evidence ({e['role']}): {e['title'][:150]} ({e['source']})")
        settled = _settled_elsewhere(db, r)
        verdict, conf = settled[:2] if settled else _verdict(r.evidence or [], own[1] if own and r.kind == "confirm" else None,
                                                             primary_needed=r.kind == "evidence")
        if verdict and (verdict, conf) != (r.verdict, r.confidence):
            was = r.status
            r.verdict, r.confidence = verdict, conf
            if was != "answered":
                r.status, r.answered_at = "answered", now
                n["answered"] += 1
                _log(r, now, f"answered: {verdict} ({conf} confidence)")
            else:
                n["reopened"] += 1
                _log(r, now, f"revised: now {verdict} ({conf} confidence)")
            r.history = history(db, r, now)
            r.gap = gap(db, r)
            r.report = report_rules(r, settled[2] if settled else None)
            ask_pc(db, r, now, settings)
        elif r.status == "investigating" and now - opened > ANSWER_WINDOW:  # type: ignore[operator]
            r.status = "unanswered"
            r.history = history(db, r, now)
            r.gap = gap(db, r)
            n["unanswered"] += 1
            sup = sorted({e["source"] for e in r.evidence or [] if e["role"] == "supports"})
            found = (f"on the record at {', '.join(sup[:4])}, but no primary source" if sup and r.kind == "evidence"
                     else f"one more on-record source so far ({', '.join(sup[:3])})" if sup else "nothing on the record either way")
            r.report = {**report_rules(r), "answer": f"Not answered yet: {found}.", "unknowns": "Still watched for 30 days; new evidence reopens it."}
            _log(r, now, f"no decisive evidence in 7 days ({found}): still watched for 30 days")
    db.commit()
    apply_pc(db, now)
    return n


def _settled_elsewhere(db: Session, r: RdResearch) -> tuple[str, str, str] | None:
    """A deadline, signal or contradiction question takes its own tracker's outcome: (verdict, confidence, the tracker's reason)."""
    kind, _, ref = r.origin.partition(":")
    if kind == "rd_claim":
        c = db.get(RdClaim, int(ref))
        if c is not None and c.status in ("fulfilled", "partially_fulfilled", "contradicted", "cancelled"):
            v, conf = {"fulfilled": ("supported", "high"), "partially_fulfilled": ("mixed", "medium"), "contradicted": ("contradicted", "high"),
                       "cancelled": ("contradicted", "medium")}[c.status]
            return v, conf, f"the claim tracker says {c.status.replace('_', ' ')}. {str((c.resolution or {}).get('why') or '')[:160]}".strip()
    if kind == "rd_early":
        w = db.get(RdEarly, int(ref))
        if w is not None and w.status in ("useful", "noise"):
            why = "; ".join(str(x) for x in ((getattr(w, "outcome", None) or {}).get("reasons") or [])[:2])
            if w.status == "useful":
                return "supported", "medium", f"it became a real development ({why or 'major outlets followed'})."
            return "contradicted", "medium", "it faded: nothing followed within seven days."
    if kind == "rd_contradiction":
        c = db.get(RdContradiction, int(ref))
        if c is not None and c.status in ("confirmed", "dismissed"):
            if c.status == "confirmed":
                return "mixed", "high", "checked: the two reports cannot both be true."
            return "supported", "medium", "checked: the two reports are compatible."
    return None


# ------------------------------------------------------------------ 5-6. answers and reports

ANSWER = {"supported": "Yes, on the record", "contradicted": "No: contradicted on the record", "mixed": "Disputed: on-record sources disagree"}
ANSWER_SHORT = {"supported": "Yes", "contradicted": "No", "mixed": "Disputed"}


def report_rules(r: RdResearch, reason: str | None = None) -> dict[str, Any]:
    ev = [e for e in r.evidence or [] if e["role"] != "context"]
    best = sorted(ev, key=lambda e: (e["tier"], e["at"] or ""))[:4]
    srcs = ", ".join(dict.fromkeys(e["source"] for e in best))
    if reason:
        answer = f"{ANSWER_SHORT.get(r.verdict, 'Not answered yet')}: {reason}" + (f" Evidence: {srcs}." if srcs else "")
    else:
        answer = f"{ANSWER.get(r.verdict, 'Not answered yet')}. Evidence: {srcs or 'none on the record yet'}."
    unknowns = "No primary source yet." if not any(e["tier"] == 0 for e in ev) else "Details beyond the reports above."
    if r.gap.get("covered") is False:
        unknowns += " No benchmark desk has covered this."
    return {"headline": r.claim[:200], "answer": answer, "unknowns": unknowns, "written_by": "rules", "sources": [
        {"title": e["title"], "source": e["source"], "url": e["url"], "at": e["at"], "role": e["role"]} for e in best]}


def ask_pc(db: Session, r: RdResearch, now: datetime, settings: Any) -> None:
    if r.pc_job or not pc.may_queue(db, now, settings) or pc.in_flight(db, "radar.think") >= pc.MAX_THINK_IN_FLIGHT:
        return
    ev = "\n".join(f"- {e['role']}: {e['title']} ({e['source']}, {str(e['at'])[:10]})" for e in (r.evidence or []) if e["role"] != "context")[:3000]
    user = f"Question: {r.question}\nVerdict from the evidence: {r.verdict} ({r.confidence} confidence)\nEvidence:\n{ev}"
    job = pc.think(db, f"rd:r:{r.id}", REPORT_SYSTEM, user, REPORT_SCHEMA, "research", now, settings)
    if job is not None:
        r.pc_job = job.id


def numbers_ok(text: str, r: RdResearch) -> bool:
    """Every figure in the PC's words must appear in the evidence (the accuracy gate: no invented numbers)."""
    pool = " ".join([r.claim, *[e["title"] for e in r.evidence or []]])
    have = set(NUM.findall(pool))
    return all(x in have for x in NUM.findall(text))


def apply_pc(db: Session, now: datetime) -> int:
    done = 0
    for r in db.scalars(select(RdResearch).where(RdResearch.pc_job.isnot(None))):
        how, out = pc.answer(db, r.pc_job)
        if how == "pending":
            continue
        r.pc_job = None
        if how == "pc" and isinstance(out, dict) and out.get("answer") and numbers_ok(str(out["answer"]) + " " + str(out.get("unknowns") or ""), r):
            r.report = {**(r.report or {}), "answer": str(out["answer"])[:500], "unknowns": str(out.get("unknowns") or "")[:240], "written_by": "pc"}
            done += 1
    db.commit()
    return done


# ------------------------------------------------------------------ 7. findings, 8. discoveries, the view

def findings(db: Session, now: datetime, settings: Any) -> int:
    from app.terminal import findings as tf

    ok = tf.confirmed_sources(settings)
    made = 0
    for r in db.scalars(select(RdResearch).where(RdResearch.status == "answered", RdResearch.confidence == "high", RdResearch.finding_id.is_(None),
                                                 RdResearch.value >= 60)):
        srcs = sorted({s["source"] for s in (r.report or {}).get("sources") or []})
        head = f"{r.claim[:160]}: {ANSWER.get(r.verdict, r.verdict).lower()}"
        body = f"{r.report.get('answer', '')} {r.report.get('unknowns', '')}".strip()
        row = tf._add(db, f"research:{r.id}", "research", head, body, subject=", ".join(ent.name_of(k) for k in (r.subject or [])[:2])[:80],
                      facts={"research": r.id, "verdict": r.verdict, "confidence": r.confidence, "sources": (r.report or {}).get("sources")},
                      sources=srcs, origin=f"rd_research:{r.id}", cleared=bool(srcs) and all(s.lower() in ok for s in srcs), score=round(r.value, 1),
                      found_at=now, status="pending")
        if row is not None:
            r.finding_id = row.id
            made += 1
    db.commit()
    return made


def discoveries(db: Session, now: datetime) -> list[dict[str, Any]]:
    """What Terminal discovered in the last 24 hours, in sentences: answers, decisive new evidence, gaps. Never statistics."""
    since = (now - timedelta(hours=24)).isoformat()
    out: list[dict[str, Any]] = []
    for r in db.scalars(select(RdResearch).where(RdResearch.updated_at >= now - timedelta(hours=24))):
        for l in r.log or []:
            if l["at"] < since:
                continue
            if l["what"].startswith(("answered", "revised")):
                gap_note = " No benchmark desk has covered it." if (r.gap or {}).get("covered") is False else ""
                out.append({"at": l["at"], "kind": "answer", "research": r.id, "value": r.value,
                            "text": f"{r.question} {str((r.report or {}).get('answer') or ANSWER.get(r.verdict, r.verdict)).rstrip('.')} ({r.confidence} confidence).{gap_note}"})
            elif l["what"].startswith("evidence (contradicts)") or (l["what"].startswith("evidence (supports)") and "primary" in l["what"]):
                out.append({"at": l["at"], "kind": "evidence", "research": r.id, "value": r.value,
                            "text": f"New evidence on “{r.claim[:120]}”: {l['what'].split(': ', 1)[-1]}"})
    out.sort(key=lambda d: (-d["value"], d["at"]))
    seen: set[int] = set()
    uniq = []
    for d in out:
        if (d["research"], d["kind"]) in {(u["research"], u["kind"]) for u in uniq}:
            continue
        uniq.append(d)
        seen.add(d["research"])
    return uniq[:8]


def card(r: RdResearch) -> dict[str, Any]:
    return {"id": r.id, "kind": r.kind, "question": r.question, "claim": r.claim, "subject": [ent.name_of(k) for k in r.subject or []], "value": r.value,
            "status": r.status, "verdict": r.verdict, "confidence": r.confidence, "opened_at": _iso(r.opened_at), "answered_at": _iso(r.answered_at),
            "evidence": r.evidence or [], "history": r.history or [], "log": (r.log or [])[-12:], "report": r.report or {}, "gap": r.gap or {},
            "finding_id": r.finding_id}


def view(db: Session, now: datetime) -> dict[str, Any]:
    from app.models.findings import TmFinding

    rows = list(db.scalars(select(RdResearch).where(RdResearch.opened_at >= now - timedelta(days=30)).order_by(RdResearch.value.desc())))
    ready = [f for f in db.scalars(select(TmFinding).where(TmFinding.kind == "research", TmFinding.status == "pending").order_by(TmFinding.score.desc()).limit(10))]
    return {"discovered_today": discoveries(db, now),
            "investigating": [card(r) for r in rows if r.status == "investigating"],
            "new_discoveries": [card(r) for r in rows if any(l["at"] >= (now - timedelta(hours=24)).isoformat() and l["what"].startswith("evidence (") for l in r.log or [])][:8],
            "unanswered": [card(r) for r in rows if r.status == "unanswered"],
            "completed": [card(r) for r in sorted((r for r in rows if r.status == "answered"), key=lambda r: _iso(r.answered_at) or "", reverse=True)][:15],
            "ready": [{"finding": f.id, "headline": f.headline, "body": f.body, "cleared": f.cleared, "score": f.score} for f in ready],
            "rules": {"min_value": MIN_VALUE, "new_per_day": NEW_PER_DAY, "open_max": OPEN_MAX, "answer_window_days": ANSWER_WINDOW.days,
                      "watch_days": WATCH_WINDOW.days}}


def dismiss(db: Session, rid: int, note: str, now: datetime) -> RdResearch:
    r = db.get(RdResearch, rid)
    if r is None:
        raise LookupError("no such research")
    r.status = "dismissed"
    _log(r, now, f"dismissed by the owner: {note[:120]}")
    db.commit()
    return r


def tick(db: Session, now: datetime, settings: Any) -> dict[str, Any]:
    return {"opened": open_new(db, now), **investigate(db, now, settings), "findings": findings(db, now, settings)}


def prune(db: Session, now: datetime) -> int:
    """Research older than 180 days is deleted (its Finding, if any, keeps its own record)."""
    old = list(db.scalars(select(RdResearch).where(RdResearch.opened_at < now - timedelta(days=180))))
    for r in old:
        db.delete(r)
    db.commit()
    return len(old)
