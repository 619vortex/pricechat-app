"""The AI editor's daily intelligence report and its day-by-day improvement (owner, 2026-11-30: "Add a daily intelligence report showing
coverage, missed stories, false positives, original discoveries, competitor delays and lessons learned. Measure whether editorial
decisions actually improve each day.").

day_report(D): the stories first seen on UTC day D, judged by what happened (editor.label: desks, market, the owner):
- coverage: of Watcher.Guru's in-scope stories that day, how many the editor would have released (and how many the rules published);
  while Telegram reads are paused (2026-12-03), of the in-scope stories two or more independent outlets carried (app/terminal/reference);
- missed: stories that mattered and it held back, and Watcher.Guru stories no source of ours carried;
- false positives: its publish calls that didn't matter;
- original discoveries: released before any benchmark desk (first) or carried by no desk (exclusive), and they mattered;
- competitor delays: on stories both carried, our release time against the first desk's post (median; who was first how often);
- lessons learned: lessons activated or retired that day, and those proven to help;
- decision quality: agreement (right calls / judged), precision, recall and their F1, the day's score.

Improvement (trend): the daily scores of the last TREND_DAYS days with at least MIN_JUDGED judged decisions. Verdict "improving" or
"getting worse" only when the least-squares slope is at least SLOPE_MIN points a day over MIN_DAYS such days AND the latest day differs from
the earlier days' agreement by a two-proportion z of at least Z_MIN; otherwise "no clear change", or "not enough data yet". Days are
recomputed each run, so a day's numbers settle as its labels become final (24 h).

The report for day D is built at REPORT_HOUR UTC on D+1 (every story then at least that many hours old, so labelled), kept in the
editor's state (last 30) and shown in the Terminal; the owner also gets it on Telegram (one message a day).
"""

from __future__ import annotations

import math
import statistics
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.benchmark import EdDecision, EdLesson

REPORT_HOUR = 8
TREND_DAYS = 14
MIN_JUDGED = 15
MIN_DAYS = 4
SLOPE_MIN = 1.0  # points of F1 per day
Z_MIN = 1.645
KEEP = 30


def _pct(n: int, d: int) -> float | None:
    return round(100.0 * n / d, 1) if d else None


def _bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time(0), tzinfo=timezone.utc)
    return start, start + timedelta(days=1)


def _example(d: EdDecision) -> dict[str, Any]:
    o = d.outcome or {}
    return {"title": d.title[:140], "lane": d.lane, "decision": d.decision, "confidence": d.confidence, "why": (d.why or "")[:160],
            "outcome": (o.get("summary") or "")[:140], "right": d.correct, "released": bool(d.would_publish_at)}


def examples3(judged: list[EdDecision]) -> list[dict[str, Any]]:
    """Three real decisions for the owner to judge: the most confident publish call, the most confident hold, and the most instructive
    mistake (else another lane), never the same story twice."""
    out: list[EdDecision] = []
    pubs = sorted((d for d in judged if d.decision == "publish"), key=lambda d: -(d.confidence or 0))
    holds = sorted((d for d in judged if d.decision != "publish"), key=lambda d: -(d.confidence or 0))
    wrong = sorted((d for d in judged if d.correct is False), key=lambda d: -(d.confidence or 0))
    for pool in (pubs, holds, wrong, [d for d in judged if d.lane != "news"], judged):
        for d in pool:
            if d not in out:
                out.append(d)
                break
        if len(out) >= 3:
            break
    return [_example(d) for d in out[:3]]


def day_report(db: Session, day: date, now: datetime, state: dict[str, Any] | None = None) -> dict[str, Any]:
    from app.terminal import editor as ed

    start, end = _bounds(day)
    rows = list(db.scalars(select(EdDecision).where(EdDecision.first_seen >= start, EdDecision.first_seen < end)))
    decided = [d for d in rows if d.decision]
    judged = [d for d in decided if d.label is not None]
    pub = [d for d in judged if d.decision == "publish"]
    rel = [d for d in judged if d.label]
    tp = sum(1 for d in pub if d.label)
    prec, rec = (tp / len(pub) if pub else None), (tp / len(rel) if rel else None)
    f1 = round(100 * 2 * prec * rec / (prec + rec), 1) if prec and rec else (0.0 if (pub or rel) else None)
    cov = ed.coverage(db, start, end + timedelta(hours=3))
    fp = [d for d in pub if not d.label]
    held = [d for d in rel if d.decision != "publish"]
    firsts = [d for d in judged if (d.outcome or {}).get("original") == "first"]
    excl = [d for d in judged if (d.outcome or {}).get("original") == "exclusive"]
    deltas = []
    for d in judged:
        o = d.outcome or {}
        if o.get("desk_at") and d.would_publish_at:
            deltas.append((ed._utc(d.would_publish_at) - datetime.fromisoformat(o["desk_at"])).total_seconds() / 60)  # type: ignore[operator]
    lessons = list(db.scalars(select(EdLesson)))
    act = [lz for lz in lessons if lz.activated_at and start <= ed._utc(lz.activated_at) < end]  # type: ignore[operator]
    ret = [lz for lz in lessons if lz.retired_at and start <= ed._utc(lz.retired_at) < end]  # type: ignore[operator]
    helping = [lz for lz in lessons if lz.status == "active" and (lz.stats or {}).get("verdict") == "helping"]

    def t(d: EdDecision) -> str:
        return d.title[:120]

    from app.models.intel import IntelJob

    speed = [(ed._utc(d.would_publish_at) - ed._utc(d.confirmed_at)).total_seconds() / 60 for d in rows  # type: ignore[operator]
             if d.would_publish_at and d.confirmed_at and d.would_publish_at >= d.confirmed_at]
    cost = sum(float((j.result or {}).get("cost_usd") or 0) for j in db.scalars(select(IntelJob).where(
        IntelJob.kind == ed.KIND, IntelJob.result_by == "cloud", IntelJob.finished_at >= start, IntelJob.finished_at < end)))
    av = ((state or {}).get("avail") or {}).get(day.isoformat()) or {}
    ticks = int(av.get("ticks") or 0)
    contradicted = sum(1 for d in judged if d.would_publish_at and str((d.outcome or {}).get("accuracy") or "ok") != "ok")

    return {
        "day": day.isoformat(), "built_at": now.isoformat(), "final": now >= end + ed.LABEL_FINAL,
        "stories": len(rows), "decided": len(decided), "judged": len(judged), "released": sum(1 for d in rows if d.would_publish_at),
        "quality": {"agreement_pct": _pct(sum(1 for d in judged if d.correct), len(judged)), "precision_pct": _pct(tp, len(pub)),
                    "recall_pct": _pct(tp, len(rel)), "f1": f1, "right": sum(1 for d in judged if d.correct)},
        "coverage": {"reference": cov.get("reference", "Watcher.Guru"), "wg_in_scope": cov["wg_in_scope"], "editor": cov["ai"], "editor_pct": cov["ai_pct"],
                     "rules": cov["rules"], "rules_pct": cov["rules_pct"]},
        "missed": {"held_back": len(held), "never_seen": cov.get("unseen", 0), "examples": [t(d) for d in held[:5]] + [x["headline"][:120] for x in cov.get("unseen_examples", [])[:3]]},
        "false_positives": {"n": len(fp), "of": len(pub), "examples": [t(d) for d in fp[:5]]},
        "originals": {"first": len(firsts), "exclusive": len(excl), "examples": [t(d) for d in (firsts + excl)[:5]],
                      "median_lead_min": round(statistics.median([float((d.outcome or {}).get("lead_min") or 0) for d in firsts]), 1) if firsts else None},
        "competitors": {"shared": len(deltas), "we_first": sum(1 for x in deltas if x < -1), "they_first": sum(1 for x in deltas if x > 1),
                        "median_min": round(statistics.median(deltas), 1) if deltas else None},
        "lessons": {"activated": [lz.text[:160] for lz in act], "retired": [f"{lz.text[:120]} ({lz.retire_reason})" for lz in ret],
                    "helping": [f"{lz.text[:120]} ({(lz.stats or {}).get('effect')})" for lz in helping][:5]},
        "breaking_refused": sum(1 for d in rows if (d.facts or {}).get("breaking_refused")),
        "stale_blocked": sum(1 for d in rows if (d.floor_reason or "").startswith("stale")),
        "missed_why": [{"title": t(d), "why": (d.why or "")[:120], "outcome": ((d.outcome or {}).get("summary") or "")[:100]} for d in held[:3]]
        + [{"title": x["headline"][:120], "why": "none of our sources carried it" if cov.get("reference", "Watcher.Guru") == "Watcher.Guru"
            else "never became an AI-editor story", "outcome": f"{cov.get('reference', 'Watcher.Guru')} carried it"} for x in cov.get("unseen_examples", [])[:2]],
        "firsts": [{"title": t(d), "lead_min": (d.outcome or {}).get("lead_min"), "original": (d.outcome or {}).get("original")} for d in (firsts + excl)[:3]],
        "wrong": [{"title": t(d), "decision": d.decision, "why": (d.why or "")[:120], "outcome": ((d.outcome or {}).get("summary") or "")[:100]}
                  for d in sorted((d for d in judged if d.correct is False), key=lambda d: -(d.confidence or 0))[:3]],
        "applied": sum(1 for d in decided if (d.facts or {}).get("lessons")),
        "speed_median_min": round(statistics.median(speed), 1) if speed else None,
        "factual": {"released_judged": sum(1 for d in judged if d.would_publish_at), "contradicted": contradicted},
        "availability": {"pc_pct": _pct(int(av.get("pc") or 0), ticks), "cloud_pct": _pct(int(av.get("cloud") or 0), ticks),
                         "none_pct": _pct(int(av.get("none") or 0), ticks)},
        "cost_usd": round(cost, 3),
        "examples": examples3(judged),
    }


def _z(k1: int, n1: int, k2: int, n2: int) -> float | None:
    if not n1 or not n2:
        return None
    p = (k1 + k2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    return round((k1 / n1 - k2 / n2) / se, 2) if se else None


def trend(reports: list[dict[str, Any]]) -> dict[str, Any]:
    """Is the editor getting better? Slope of the daily F1 plus a significance check on the latest day's agreement."""
    days = [r for r in sorted(reports, key=lambda r: r["day"])[-TREND_DAYS:] if r.get("judged", 0) >= MIN_JUDGED and r["quality"]["f1"] is not None]
    out: dict[str, Any] = {"days": [{"day": r["day"], "f1": r["quality"]["f1"], "agreement_pct": r["quality"]["agreement_pct"], "judged": r["judged"]} for r in days],
                           "min_judged": MIN_JUDGED, "min_days": MIN_DAYS}
    if len(days) < MIN_DAYS:
        out.update(verdict="not enough data yet", why=f"{len(days)} of {MIN_DAYS} days with {MIN_JUDGED}+ judged decisions")
        return out
    xs = list(range(len(days)))
    ys = [float(r["quality"]["f1"]) for r in days]
    mx, my = statistics.mean(xs), statistics.mean(ys)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
    last, before = days[-1], days[:-1]
    z = _z(last["quality"]["right"], last["judged"], sum(r["quality"]["right"] for r in before), sum(r["judged"] for r in before))
    out.update(slope_per_day=round(slope, 2), z_latest=z)
    if slope >= SLOPE_MIN and (z or 0) >= Z_MIN:
        out.update(verdict="improving", why=f"F1 +{slope:.1f} points a day over {len(days)} days; the latest day's agreement is significantly higher (z {z})")
    elif slope <= -SLOPE_MIN and (z or 0) <= -Z_MIN:
        out.update(verdict="getting worse", why=f"F1 {slope:.1f} points a day over {len(days)} days; the latest day's agreement is significantly lower (z {z})")
    else:
        out.update(verdict="no clear change", why=f"F1 {slope:+.1f} points a day over {len(days)} days (z {z}): not yet a reliable difference")
    return out


def refresh(db: Session, now: datetime, state: dict[str, Any]) -> list[dict[str, Any]]:
    """Recompute the last TREND_DAYS completed days (numbers settle as labels finalise) and keep KEEP reports."""
    have = {r["day"]: r for r in state.get("reports") or []}
    today = now.date()
    for i in range(1, TREND_DAYS + 1):
        d = today - timedelta(days=i)
        r = have.get(d.isoformat())
        if r is not None and r.get("final"):
            continue
        if not db.scalar(select(EdDecision.id).where(EdDecision.first_seen >= _bounds(d)[0], EdDecision.first_seen < _bounds(d)[1]).limit(1)):
            continue
        have[d.isoformat()] = day_report(db, d, now, state)
    reports = sorted(have.values(), key=lambda r: r["day"])[-KEEP:]
    state["reports"] = reports
    return reports


def _delta(cur: Any, prev: Any, unit: str = " pts", lower_better: bool = False) -> str:
    if cur is None or prev is None:
        return ""
    d = round(float(cur) - float(prev), 1)
    if abs(d) < 0.05:
        return " (=)"
    good = (d < 0) if lower_better else (d > 0)
    return f" ({'▲' if d > 0 else '▼'}{abs(d)}{unit}{' better' if good else ' worse'})"


def message(r: dict[str, Any], tr: dict[str, Any], prev: dict[str, Any] | None = None) -> str:
    """The owner's daily Telegram report (2026-11-30: concise; missed and why, found first, wrong calls, lessons, coverage / speed /
    accuracy against the day before, availability and cost, and 3 real decisions to judge). Kept under Telegram's 4,096 characters."""
    q, c, ls = r["quality"], r["coverage"], r["lessons"]
    pq, pc = (prev or {}).get("quality") or {}, (prev or {}).get("coverage") or {}

    def p(v: Any) -> str:
        return "—" if v is None else f"{v}%"
    L = [f"🧠 AI editor · {r['day']} · shadow (nothing posted)", ""]
    missed = r.get("missed_why") or []
    L.append(f"❌ Missed ({r['missed']['held_back']} held back, {r['missed']['never_seen']} never seen)")
    L += [f"• {m['title']} — {m['why'] or 'no reason given'}" for m in missed[:3]] or ["• none"]
    firsts = r.get("firsts") or []
    ref = c.get("reference") or "Watcher.Guru"
    outlets = ref != "Watcher.Guru"  # Telegram reads paused: measured against independent outlets
    L.append(f"⚡ Found before {'independent outlets' if outlets else 'competitors'} ({r['originals']['first']} first, {r['originals']['exclusive']} "
             f"{'no outlet' if outlets else 'no desk'} had)")
    L += [f"• {f['title']}" + (f" — {f['lead_min']} min ahead" if f.get("lead_min") else f" — no other {'outlet' if outlets else 'desk'} had it")
          for f in firsts[:3]] or ["• none"]
    wrong = r.get("wrong") or []
    L.append(f"⚠️ Wrong calls ({r['false_positives']['n']} published that didn't matter, {r['missed']['held_back']} held back that did)")
    L += [f"• {w['decision']}: {w['title']} — {w['outcome'] or w['why']}" for w in wrong[:3]] or ["• none"]
    L.append(f"📚 Lessons: {len(ls['activated'])} learned, {len(ls['retired'])} retired, {len(ls['helping'])} proven; used in {r.get('applied', 0)} decisions")
    L += [f"• {x}" for x in ls["activated"][:2]]
    L.append("📈 Progress vs the day before")
    L.append(f"• Coverage {c['editor']}/{c['wg_in_scope']} {ref} stories = {p(c['editor_pct'])}"
             f"{_delta(c.get('editor_pct'), pc.get('editor_pct')) if (pc.get('reference') or 'Watcher.Guru') == ref else ''} (rules {p(c['rules_pct'])})")
    L.append(f"• Right calls {p(q['agreement_pct'])} of {r['judged']}{_delta(q.get('agreement_pct'), pq.get('agreement_pct'))} · precision {p(q['precision_pct'])} · recall {p(q['recall_pct'])}")
    if r.get("speed_median_min") is not None:
        L.append(f"• Speed: confirmation → release {r['speed_median_min']} min{_delta(r.get('speed_median_min'), (prev or {}).get('speed_median_min'), ' min', True)}")
    fa = r.get("factual") or {}
    if fa:
        L.append(f"• Accuracy: {fa.get('contradicted', 0)} of {fa.get('released_judged', 0)} released stories later contradicted")
    L.append(f"• Trend: {tr['verdict']}")
    av = r.get("availability") or {}
    L.append(f"🔌 AI: PC {p(av.get('pc_pct'))} · cloud {p(av.get('cloud_pct'))} · none {p(av.get('none_pct'))} · cost ${r.get('cost_usd', 0):.2f} (cap $1/day)")
    ex = r.get("examples") or []
    if ex:
        L.append("")
        L.append("🔍 3 decisions to judge")
        for i, e in enumerate(ex[:3], 1):
            conf = f" ({round(100 * e['confidence'])}% sure)" if e.get("confidence") is not None else ""
            verdict = "✅ right" if e.get("right") else "❌ wrong" if e.get("right") is False else "not judged yet"
            L.append(f"{i}. {e['title']}")
            L.append(f"   → {str(e['decision']).upper()}{conf}: {e['why'] or '—'}")
            L.append(f"   Outcome: {e['outcome'] or '—'} · {verdict}")
    text = "\n".join(L)
    return text if len(text) <= 4000 else text[:3990] + "…"


async def tick(db: Session, now: datetime, settings: Any, state: dict[str, Any]) -> str:
    """Refresh the daily numbers hourly; at REPORT_HOUR UTC send yesterday's report to the owner once."""
    from app import alerts

    if state.get("reports_at") and now - datetime.fromisoformat(state["reports_at"]) < timedelta(hours=1):
        return ""
    reports = refresh(db, now, state)
    state["reports_at"] = now.isoformat()
    state["trend"] = trend(reports)
    y = (now.date() - timedelta(days=1)).isoformat()
    if now.hour < REPORT_HOUR or state.get("report_sent") == y:
        return "refreshed"
    r = next((x for x in reports if x["day"] == y), None)
    if r is None:
        return "refreshed"
    state["report_sent"] = y
    prev = next((x for x in reports if x["day"] == (now.date() - timedelta(days=2)).isoformat()), None)
    if alerts.executive(settings):  # owner, 2026-12-27: one executive report a day; this one stays on the dashboard (view / Terminal › AI Editor)
        return "kept"
    await alerts.notify_owner(db, f"editor:report:{y}", message(r, state["trend"], prev), settings=settings, now=now, cooldown=False)
    return "sent"


def view(state: dict[str, Any]) -> dict[str, Any]:
    reports = state.get("reports") or []
    return {"latest": reports[-1] if reports else None, "trend": state.get("trend") or trend(reports), "days": reports[-TREND_DAYS:]}
