"""Growth Center lessons: findings drawn from first-party numbers only, by fixed rules (no AI, no model, nothing read from message
content), each with its evidence, and a before/after verdict once an admin says "I applied this".

A lesson is proposed only when every group it compares has at least rules.MIN_SAMPLE people; the statement always carries the
numbers and the sample sizes. Verdict: the metric over the rules.VERDICT_WINDOW before applied_at (baseline) against the same length
after it, once the after period is complete and its people had the time the metric needs. Fewer than MIN_SAMPLE people on either
side = insufficient_data. Otherwise a two-proportion z-test: improved / worse beyond rules.VERDICT_Z (two-sided 95%), else no_change.
"""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.growth_center import rules
from app.growth_center import service as gc
from app.models.growth_center import GcLesson

# ---------------------------------------------------------------- metrics


def _pct(yes: int, n: int) -> float | None:
    return round(100 * yes / n, 1) if n else None


def _aware(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def metric_value(db: Session, metric: str, segment: str, start: datetime, end: datetime, now: datetime,
                 facts: list[dict[str, Any]] | None = None, act: tuple[Any, Any] | None = None) -> tuple[int, int]:
    """(yes, people) for a metric over the people who entered in [start, end) and have had the time the metric needs by `now`.
    Joiner metrics: people whose first recorded join was in the period (segment = a source, or "all"). return_7d: people whose
    first-ever message was in the period (segment "all")."""
    if metric not in rules.METRICS:
        raise ValueError(f"unknown metric {metric}")
    mature = timedelta(days=rules.METRICS[metric][1])
    yes = n = 0
    if metric == "return_7d":
        days, first = act if act is not None else gc.activity(db)
        for a, f in first.items():
            fd = date.fromisoformat(f)
            at = datetime.combine(fd, time(), tzinfo=timezone.utc)
            if not (start <= at < end) or at + mature > now:
                continue
            n += 1
            yes += int(any(f < d <= (fd + timedelta(days=7)).isoformat() for d in days[a]))
        return yes, n
    for p in gc.joiner_facts(db) if facts is None else facts:
        j = p["joined_at"]
        if (segment != "all" and p["source"] != segment) or not (start <= j < end) or j + mature > now:
            continue
        n += 1
        if metric == "join_to_active3":
            yes += int(p["days14"] >= rules.ACTIVE_MIN_DAYS)
        elif metric == "join_to_passport":
            yes += int(p["linked_at"] is not None and p["linked_at"] <= j + rules.PASSPORT_WINDOW)
        elif metric == "first_post_24h":
            yes += int(p["first_post_at"] is not None and p["first_post_at"] - j <= rules.FAST_FIRST_POST)
    return yes, n


def verdict(base_yes: int, base_n: int, after_yes: int, after_n: int) -> str:
    """improved | worse | no_change | insufficient_data (see the module docstring)."""
    if base_n < rules.MIN_SAMPLE or after_n < rules.MIN_SAMPLE:
        return "insufficient_data"
    p1, p2 = base_yes / base_n, after_yes / after_n
    pooled = (base_yes + after_yes) / (base_n + after_n)
    se = math.sqrt(pooled * (1 - pooled) * (1 / base_n + 1 / after_n))
    if se == 0:
        return "no_change"
    z = (p2 - p1) / se
    return "improved" if z >= rules.VERDICT_Z else "worse" if z <= -rules.VERDICT_Z else "no_change"


# ---------------------------------------------------------------- generators (deterministic rules)


def _period(start: datetime, end: datetime) -> dict[str, str]:
    return {"from": start.date().isoformat(), "to": (end - timedelta(seconds=1)).date().isoformat()}


def _group(segment: str, yes: int, n: int) -> dict[str, Any]:
    return {"segment": segment, "label": gc._label(segment), "yes": yes, "n": n, "rate": _pct(yes, n)}


def _sources_by_active(db: Session, now: datetime, facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Best and worst named source by join -> active on 3+ of the first 14 days."""
    start = now - rules.LESSON_LOOKBACK
    groups = [_group(s, *metric_value(db, "join_to_active3", s, start, now, now, facts)) for s in rules.SOURCES]
    ok = [g for g in groups if g["n"] >= rules.MIN_SAMPLE]
    if len(ok) < 2:
        return []
    best, worst = max(ok, key=lambda g: g["rate"]), min(ok, key=lambda g: g["rate"])
    if best["rate"] - worst["rate"] < rules.LESSON_GAP_POINTS:
        return []
    ev = {"period": _period(start, now), "groups": ok, "min_sample": rules.MIN_SAMPLE,
          "note": f"joiners who joined at least {rules.ACTIVE_WINDOW.days} days ago"}
    vs = (f"{best['rate']}% ({best['yes']} of {best['n']}) through {best['label']}, against {worst['rate']}% ({worst['yes']} of "
          f"{worst['n']}) through {worst['label']}")
    return [
        {"key": f"best_source:{best['segment']}", "generator": "best_source", "metric": "join_to_active3", "segment": "all", "evidence": ev,
         "statement": f"{best['label']} brings the people most likely to stay: {vs} were active on {rules.ACTIVE_MIN_DAYS}+ days in their "
                      f"first {rules.ACTIVE_WINDOW.days} (joins {ev['period']['from']} to {ev['period']['to']}).",
         "action": f"Put more of your promotion behind {best['label']}. Measured by the share of all joiners who become active."},
        {"key": f"worst_source:{worst['segment']}", "generator": "worst_source", "metric": "join_to_active3", "segment": worst["segment"],
         "evidence": ev,
         "statement": f"People who join through {worst['label']} rarely stay: {worst['rate']}% ({worst['yes']} of {worst['n']}) were active "
                      f"on {rules.ACTIVE_MIN_DAYS}+ days in their first {rules.ACTIVE_WINDOW.days}, against {best['rate']}% ({best['yes']} of "
                      f"{best['n']}) through {best['label']} (joins {ev['period']['from']} to {ev['period']['to']}).",
         "action": f"Change what people from {worst['label']} see before and right after joining (the post, ad or page that carries the "
                   f"link), or move that effort to {best['label']}. Measured on {worst['label']} joiners."},
    ]


def _no_passport(db: Session, now: datetime, facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A source (or "No named link") with enough joiners and not one Passport linked within 14 days."""
    start = now - rules.LESSON_LOOKBACK
    out = []
    for s in [*rules.SOURCES, rules.UNATTRIBUTED]:
        yes, n = metric_value(db, "join_to_passport", s, start, now, now, facts)
        if n < rules.MIN_SAMPLE or yes:
            continue
        g = _group(s, yes, n)
        per = _period(start, now)
        out.append({"key": f"no_passport:{s}", "generator": "no_passport", "metric": "join_to_passport", "segment": s,
                    "evidence": {"period": per, "groups": [g], "min_sample": rules.MIN_SAMPLE,
                                 "note": f"joiners who joined at least {rules.PASSPORT_WINDOW.days} days ago"},
                    "statement": f"{n} people joined through {g['label']} ({per['from']} to {per['to']}) and none of them linked a Passport "
                                 f"within {rules.PASSPORT_WINDOW.days} days.",
                    "action": f"Show people from {g['label']} the Passport early (for example in the post or page that carries the link). "
                              f"Measured on {g['label']} joiners."})
    return out


def _return_trend(db: Session, now: datetime, act: tuple[Any, Any]) -> list[dict[str, Any]]:
    """The 7-day return of the last complete week of first-time posters against the week before."""
    today = datetime.combine(now.astimezone(timezone.utc).date(), time(), tzinfo=timezone.utc)
    w2_end = today - timedelta(days=8)  # first messages before this have had their full 7 days
    w2, w1 = (w2_end - timedelta(days=7), w2_end), (w2_end - timedelta(days=14), w2_end - timedelta(days=7))
    y1, n1 = metric_value(db, "return_7d", "all", *w1, now, act=act)
    y2, n2 = metric_value(db, "return_7d", "all", *w2, now, act=act)
    if n1 < rules.MIN_SAMPLE or n2 < rules.MIN_SAMPLE:
        return []
    r1, r2 = _pct(y1, n1), _pct(y2, n2)
    if abs(r2 - r1) < rules.TREND_GAP_POINTS:  # type: ignore[operator]
        return []
    fell = r2 < r1  # type: ignore[operator]
    p1, p2 = _period(*w1), _period(*w2)
    return [{"key": f"return_trend:{p2['from']}", "generator": "return_trend", "metric": "return_7d", "segment": "all",
             "evidence": {"periods": [p1, p2], "groups": [{"segment": "all", "label": f"first messages {p1['from']} to {p1['to']}", "yes": y1,
                                                             "n": n1, "rate": r1},
                                                            {"segment": "all", "label": f"first messages {p2['from']} to {p2['to']}", "yes": y2,
                                                             "n": n2, "rate": r2}], "min_sample": rules.MIN_SAMPLE},
             "statement": f"The 7-day return {'fell' if fell else 'rose'} from {r1}% ({y1} of {n1} first-time posters, {p1['from']} to "
                          f"{p1['to']}) to {r2}% ({y2} of {n2}, {p2['from']} to {p2['to']}).",
             "action": ("Check what changed in the group that week (which sources brought people, moderation, how lively the chat was) and "
                        "undo it if it was a choice." if fell else "Find what was different that week and keep doing it.")
             + " Measured by the 7-day return."}]


def _first_post_timing(db: Session, now: datetime, facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Joiners who post within a day of joining against those who first post later: who comes back within 7 days."""
    start = now - rules.LESSON_LOOKBACK
    fast = [0, 0]
    slow = [0, 0]
    for p in facts:
        f = p["first_post_at"]
        if f is None or not (start <= p["joined_at"] < now) or f + timedelta(days=8) > now:
            continue
        g = fast if f - p["joined_at"] <= rules.FAST_FIRST_POST else slow
        g[1] += 1
        g[0] += int(p["returned7"])
    if fast[1] < rules.MIN_SAMPLE or slow[1] < rules.MIN_SAMPLE:
        return []
    rf, rs = _pct(*fast), _pct(*slow)
    if rf - rs < rules.LESSON_GAP_POINTS:  # type: ignore[operator]
        return []
    per = _period(start, now)
    return [{"key": "first_post_timing:all", "generator": "first_post_timing", "metric": "first_post_24h", "segment": "all",
             "evidence": {"period": per, "groups": [{"segment": "fast", "label": "first message within 24 h of joining", "yes": fast[0],
                                                     "n": fast[1], "rate": rf},
                                                    {"segment": "slow", "label": "first message later", "yes": slow[0], "n": slow[1], "rate": rs}],
                          "min_sample": rules.MIN_SAMPLE},
             "statement": f"Newcomers who post within a day of joining come back more: {rf}% ({fast[0]} of {fast[1]}) posted again within 7 "
                          f"days of their first message, against {rs}% ({slow[0]} of {slow[1]}) of those who first posted later (joins "
                          f"{per['from']} to {per['to']}).",
             "action": "Make it easy to say something on day one (for example a simple question in the pinned message). Measured by the "
                       "share of joiners who post within 24 hours."}]


def proposals(db: Session, now: datetime) -> list[dict[str, Any]]:
    facts = gc.joiner_facts(db)
    act = gc.activity(db)
    return [*_sources_by_active(db, now, facts), *_no_passport(db, now, facts), *_return_trend(db, now, act), *_first_post_timing(db, now, facts)]


# ---------------------------------------------------------------- storing, applying, verdicts


def generate(db: Session, now: datetime) -> dict[str, int]:
    """Stores this run's proposals: a new finding is added, a still-proposed one is updated with fresh numbers, a proposed one the
    data no longer supports is withdrawn (deleted: nobody acted on it). Applied lessons and verdicts are never touched here; a
    dismissed finding stays away for rules.DISMISS_QUIET."""
    found = proposals(db, now)
    keys = {p["key"] for p in found}
    added = updated = withdrawn = 0
    for p in found:
        latest = db.scalar(select(GcLesson).where(GcLesson.key == p["key"]).order_by(GcLesson.id.desc()).limit(1))
        if latest is not None and latest.dismissed_at is not None and now - _aware(latest.dismissed_at) < rules.DISMISS_QUIET:  # type: ignore[operator]
            continue
        if latest is not None and latest.dismissed_at is None:
            if latest.status == "proposed":
                latest.statement, latest.action, latest.evidence = p["statement"], p["action"], p["evidence"]
                latest.metric, latest.segment, latest.updated_at = p["metric"], p["segment"], now
                updated += 1
            continue
        db.add(GcLesson(key=p["key"][:64], generator=p["generator"], statement=p["statement"], action=p["action"], metric=p["metric"],
                        segment=p["segment"][:32], evidence=p["evidence"], status="proposed", created_at=now, updated_at=now))
        added += 1
    for row in db.scalars(select(GcLesson).where(GcLesson.status == "proposed", GcLesson.dismissed_at.is_(None))):
        if row.key not in keys:
            db.delete(row)
            withdrawn += 1
    db.commit()
    return {"added": added, "updated": updated, "withdrawn": withdrawn}


def _measure(db: Session, row: GcLesson, now: datetime, facts: list[dict[str, Any]] | None, act: tuple[Any, Any] | None) -> tuple[int, int, int, int]:
    a = _aware(row.applied_at)
    w = rules.VERDICT_WINDOW
    by, bn = metric_value(db, row.metric, row.segment, a - w, a, now, facts, act)  # type: ignore[operator]
    ay, an = metric_value(db, row.metric, row.segment, a, a + w, now, facts, act)  # type: ignore[operator]
    row.baseline_value, row.baseline_n, row.after_value, row.after_n = _pct(by, bn), bn, _pct(ay, an), an
    return by, bn, ay, an


def verdict_due(row: GcLesson) -> datetime | None:
    if row.applied_at is None:
        return None
    return _aware(row.applied_at) + rules.VERDICT_WINDOW + timedelta(days=rules.METRICS[row.metric][1])  # type: ignore[operator]


def evaluate(db: Session, now: datetime) -> dict[str, int]:
    """Refreshes the before/after numbers of applied lessons and gives the verdict once the after period is complete."""
    facts = act = None
    done = 0
    for row in db.scalars(select(GcLesson).where(GcLesson.status == "applied", GcLesson.dismissed_at.is_(None))).all():
        if facts is None:
            facts, act = gc.joiner_facts(db), gc.activity(db)
        by, bn, ay, an = _measure(db, row, now, facts, act)
        if now >= verdict_due(row):  # type: ignore[operator]
            row.status, row.verdict_at = verdict(by, bn, ay, an), now
            done += 1
    db.commit()
    return {"verdicts": done}


def run(db: Session, now: datetime) -> dict[str, int]:
    return {**generate(db, now), **evaluate(db, now)}


def mark_applied(db: Session, lesson_id: int, actor: str, now: datetime) -> GcLesson:
    row = db.get(GcLesson, lesson_id)
    if row is None or row.dismissed_at is not None:
        raise LookupError("No such lesson.")
    if row.status != "proposed":
        raise ValueError("This lesson was already marked as applied.")
    row.status, row.applied_at, row.applied_by = "applied", now, actor[:64]
    _measure(db, row, now, None, None)  # the baseline is known at once; the after side fills in
    db.commit()
    return row


def dismiss(db: Session, lesson_id: int, now: datetime) -> GcLesson:
    row = db.get(GcLesson, lesson_id)
    if row is None:
        raise LookupError("No such lesson.")
    row.dismissed_at = now
    db.commit()
    return row


def listing(db: Session, now: datetime) -> list[dict[str, Any]]:
    order = {s: i for i, s in enumerate(rules.LESSON_STATUSES)}
    rows = db.scalars(select(GcLesson).where(GcLesson.dismissed_at.is_(None)).order_by(GcLesson.id.desc())).all()
    out = []
    for r in sorted(rows, key=lambda r: order.get(r.status, 99)):
        due = verdict_due(r)
        out.append({"id": r.id, "created_at": _aware(r.created_at).isoformat(), "updated_at": _aware(r.updated_at).isoformat(),  # type: ignore[union-attr]
                    "statement": r.statement, "action": r.action, "metric": r.metric, "metric_label": rules.METRICS.get(r.metric, ("",))[0],
                    "segment": r.segment, "segment_label": "all joiners" if r.segment == "all" else gc._label(r.segment),
                    "evidence": r.evidence, "status": r.status,
                    "applied_at": _aware(r.applied_at).isoformat() if r.applied_at else None,  # type: ignore[union-attr]
                    "baseline": {"value": r.baseline_value, "n": r.baseline_n}, "after": {"value": r.after_value, "n": r.after_n},
                    "verdict_due": due.isoformat() if due else None, "verdict_at": _aware(r.verdict_at).isoformat() if r.verdict_at else None})  # type: ignore[union-attr]
    return out
