"""The AI editor's operating health (owner, 2026-11-30: "Enable the $1/day cloud fallback once I configure the API key. Automatically
switch between local and cloud AI without losing stories. Show AI availability, pending stories, processing speed, model usage and costs
live in Terminal. Alert me if neither model is available. Ensure the learning system continues operating 24/7. Start the seven-day
evaluation from reliable operation, not the original deployment date.").

Switching (reroute): the PC answers while it is online (the intel router offers it each job for 3 minutes, then the cloud). When the PC
goes offline, editor jobs already waiting for it are handed to the cloud, as many as the editor's remaining cloud budget for the UTC day
covers (EDITOR_CLOUD_DAY_USD, $1; estimated from today's real cost per decision). Over budget or without a key, jobs wait for the PC and
stories that got no answer are asked again with back-off until they expire (24 h). Nothing is dropped while any model is available.

Reliability clock (track): the seven-day evaluation starts once a model has been available, and the queue moving, for RELIABLE_FOR
without a break. An outage (no model, or editor jobs stuck past STUCK_AFTER) longer than OUTAGE_RESET restarts it; each restart is
recorded with its reason. Shorter outages are recorded but don't restart it.

Alert: when no model has been available for ALERT_AFTER, the owner gets one Telegram message (app.alerts.notify_owner, immediate, not the
digest), and one more when a model is back.

Learning runs in every editor pass whether or not a model is available: labelling and lessons need no model (embeddings fall back to the
lexical memory while the PC is off).
"""

from __future__ import annotations

import statistics
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

RELIABLE_FOR = timedelta(hours=1)
OUTAGE_RESET = timedelta(minutes=60)
STUCK_AFTER = timedelta(minutes=20)
ALERT_AFTER = timedelta(minutes=10)
DEFAULT_DECISION_USD = 0.004  # a Haiku decision (~1.5k tokens in, ~150 out) until today's real average is known
ALERT_KEY = "editor:no_model"


def _iso(v: datetime | None) -> str | None:
    return v.isoformat() if v else None


def _dt(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


# ------------------------------------------------------------------ cloud budget and switching

def cloud_today(db: Session, now: datetime) -> dict[str, Any]:
    from app.intel import router  # noqa: F401  (the job kinds live with the router)
    from app.models.intel import IntelJob
    from app.terminal import editor as ed

    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    costs = [float((r.result or {}).get("cost_usd") or 0) for r in db.scalars(select(IntelJob).where(
        IntelJob.kind == ed.KIND, IntelJob.result_by == "cloud", IntelJob.finished_at >= start))]
    spent = round(sum(costs), 4)
    per = (sum(costs) / len(costs)) if costs else DEFAULT_DECISION_USD
    return {"spent_usd": spent, "cap_usd": ed.EDITOR_CLOUD_DAY_USD, "decisions": len(costs), "per_decision_usd": round(per, 5),
            "left_usd": round(max(0.0, ed.EDITOR_CLOUD_DAY_USD - spent), 4)}


def reroute(db: Session, now: datetime, settings: Any, av: dict[str, Any]) -> int:
    """PC offline and the cloud usable: hand the editor jobs waiting for the PC to the cloud, within today's remaining budget."""
    from app.models.intel import IntelJob
    from app.terminal import editor as ed

    if av.get("pc") or not av.get("cloud"):
        return 0
    budget = cloud_today(db, now)
    room = int(budget["left_usd"] / max(budget["per_decision_usd"], 1e-4))
    if room <= 0:
        return 0
    n = 0
    for j in db.scalars(select(IntelJob).where(IntelJob.kind == ed.KIND, IntelJob.status == "queued", IntelJob.route == "pc",
                                               IntelJob.shadow.is_(False)).order_by(IntelJob.id).limit(room)):
        j.route, j.priority, j.offer_until = "cloud", "slot", None
        n += 1
    if n:
        db.commit()
    return n


# ------------------------------------------------------------------ reliability clock and alert

def stuck(db: Session, now: datetime) -> int:
    from app.models.benchmark import EdDecision
    from app.models.intel import IntelJob

    asked = [d.job_id for d in db.scalars(select(EdDecision).where(EdDecision.status == "asked", EdDecision.job_id.isnot(None)))]
    if not asked:
        return 0
    return sum(1 for j in db.scalars(select(IntelJob).where(IntelJob.id.in_(asked), IntelJob.status.in_(("queued", "leased")),
                                                             IntelJob.created_at <= now - STUCK_AFTER)))


def track(state: dict[str, Any], now: datetime, healthy: bool, why: str) -> dict[str, Any]:
    """Advance the reliability clock one pass. Returns the clock (also stored in state["reliability"])."""
    r = dict(state.get("reliability") or {})
    if healthy:
        out = _dt(r.get("outage_since"))
        if out is not None:
            hist = list(r.get("outages") or [])
            hist.append({"from": r["outage_since"], "to": now.isoformat(), "min": round((now - out).total_seconds() / 60), "why": r.get("outage_why")})
            r["outages"] = hist[-30:]
            r["outage_since"], r["outage_why"] = None, None
        if not r.get("up_since"):
            r["up_since"] = now.isoformat()
        if not r.get("eval_started_at") and now - _dt(r["up_since"]) >= RELIABLE_FOR:  # type: ignore[operator]
            r["eval_started_at"] = r["up_since"]
    else:
        if not r.get("outage_since"):
            r["outage_since"], r["outage_why"] = now.isoformat(), why
        r["up_since"] = None
        if r.get("eval_started_at") and now - _dt(r["outage_since"]) >= OUTAGE_RESET:  # type: ignore[operator]
            resets = list(r.get("resets") or [])
            resets.append({"at": now.isoformat(), "eval_started_at": r["eval_started_at"], "why": f"{why} for over {int(OUTAGE_RESET.total_seconds() // 60)} min"})
            r["resets"] = resets[-20:]
            r["eval_started_at"] = None
    state["reliability"] = r
    return r


def eval_days(state: dict[str, Any], now: datetime) -> float:
    s = (state.get("reliability") or {}).get("eval_started_at")
    return (now - datetime.fromisoformat(s)).total_seconds() / 86400 if s else 0.0


async def alert(db: Session, now: datetime, settings: Any, state: dict[str, Any], av: dict[str, Any], waiting: int) -> str:
    """One owner message when no model has been available for ALERT_AFTER; one when a model is back. Returns what it did."""
    from app import alerts

    r = state.get("reliability") or {}
    out = _dt(r.get("outage_since"))
    if out is not None and now - out >= ALERT_AFTER:  # no model, or one that answers heartbeats but not jobs (2026-12-02)
        if alerts._is_open(db, ALERT_KEY):
            return "open"
        if av.get("any"):
            reason = f"a model is connected but not answering: {r.get('outage_why') or 'jobs are stuck'}"
        else:
            reason = "your PC is offline or its local model is down" + (" and today's $1 cloud budget is used up" if av.get("cloud_key") else "")
        text = (f"⚠️ AI editor offline for {int((now - out).total_seconds() // 60)} min ({reason}). {waiting} stories are waiting; "
                f"none are lost while they wait (up to 24 h). The 7-day evaluation restarts if this lasts over {int(OUTAGE_RESET.total_seconds() // 60)} min. "
                "The PC worker restarts the local model by itself; if this message stays open, check that the PC is on and signed in.")
        sent = await alerts.notify_owner(db, ALERT_KEY, text, settings=settings, now=now, cooldown=False, open_=True)
        return "sent" if sent else "queued"
    if av.get("any") and out is None and alerts._is_open(db, ALERT_KEY):
        if await alerts.notify_owner(db, f"{ALERT_KEY}:recovered", f"✅ AI editor: a model is available again ({'your PC' if av.get('pc') else 'the cloud fallback'}). "
                                     f"{waiting} stories are being decided now.", settings=settings, now=now, cooldown=False):
            alerts._close(db, ALERT_KEY)
            return "recovered"
    return ""


# ------------------------------------------------------------------ live numbers for the Terminal

def usage(db: Session, now: datetime, settings: Any) -> dict[str, Any]:
    """Model usage today, processing speed in the last hour, the pending queue, costs."""
    from app.intel import ledger
    from app.models.benchmark import EdDecision
    from app.models.intel import IntelJob
    from app.terminal import editor as ed

    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    jobs = list(db.scalars(select(IntelJob).where(IntelJob.kind == ed.KIND, IntelJob.finished_at >= start)))
    by = Counter(j.result_by or "none" for j in jobs)
    hour = [j for j in jobs if j.finished_at and ed._utc(j.finished_at) >= now - timedelta(hours=1)]  # type: ignore[operator]
    lat = {k: statistics.median([j.latency_ms / 1000 for j in hour if j.result_by == k and j.latency_ms]) for k in ("pc", "cloud")
           if any(j.result_by == k and j.latency_ms for j in hour)}
    pend = Counter(d.status for d in db.scalars(select(EdDecision).where(EdDecision.first_seen >= now - ed.EXPIRE,
                                                                        EdDecision.status.in_(("new", "asked", "redecide", "no_ai")))))
    oldest = db.scalar(select(EdDecision.first_seen).where(EdDecision.first_seen >= now - ed.EXPIRE, EdDecision.status.in_(("new", "asked", "redecide", "no_ai")))
                       .order_by(EdDecision.first_seen).limit(1))
    try:
        intel_today, intel_cap = round(ledger.spent_today(db, now), 4), float(ledger._cap(settings))
    except Exception:  # noqa: BLE001 - the ledger being unreadable never hides the rest
        intel_today, intel_cap = None, None
    return {"today": {"pc": by.get("pc", 0), "cloud": by.get("cloud", 0), "unanswered": by.get("rules", 0) + by.get("none", 0)},
            "last_hour": {"decided": sum(1 for j in hour if j.result_by in ("pc", "cloud")), "seconds_pc": round(lat["pc"], 1) if "pc" in lat else None,
                          "seconds_cloud": round(lat["cloud"], 1) if "cloud" in lat else None},
            "pending": {"total": sum(pend.values()), "waiting_for_model": pend.get("asked", 0) + pend.get("new", 0) + pend.get("redecide", 0),
                        "to_retry": pend.get("no_ai", 0), "oldest_min": round((now - ed._utc(oldest)).total_seconds() / 60) if oldest else None},  # type: ignore[operator]
            "cost": {**cloud_today(db, now), "intel_today_usd": intel_today, "intel_cap_usd": intel_cap}}
