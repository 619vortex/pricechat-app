"""What keeps the Terminal running, in one small view (owner, 2026-12-02: "PC uptime, model availability, last successful publication and
next scheduled publication"). Read-only: the PC worker's heartbeat (app/intel/channel.py) and the News Desk's own records."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session


def _iso(v: datetime | None) -> str | None:
    from app.terminal.editor import _utc

    return _utc(v).isoformat() if v else None  # type: ignore[union-attr]


def pc(db: Session, now: datetime, settings: Any) -> dict[str, Any]:
    from app.intel import channel
    from app.models.intel import IntelWorker

    configured = (channel._settings(settings).intel_worker_token_sha256 or "").strip().lower()
    w = db.scalar(select(IntelWorker).where(IntelWorker.token_hash == configured, IntelWorker.enabled.is_(True))) if configured else None
    if w is None:
        return {"set_up": False, "online": False, "last_seen_at": None, "boot_at": None, "uptime_s": None, "model": False, "ollama_restarts": 0, "version": ""}
    info = w.info or {}
    online = channel.fresh(w, now)
    uptime = None
    if online and info.get("boot_at"):
        try:
            uptime = max(0, round((now - datetime.fromisoformat(info["boot_at"])).total_seconds()))
        except (TypeError, ValueError):
            uptime = None
    ok = info.get("model_ok")  # None: a worker older than 1.4.0, which reports only what is installed
    return {"set_up": True, "online": online, "last_seen_at": _iso(w.last_seen_at), "boot_at": info.get("boot_at") or None, "uptime_s": uptime,
            "model": bool(online and (ok if isinstance(ok, bool) else info.get("models"))), "ollama_restarts": int(info.get("ollama_restarts") or 0),
            "version": info.get("version") or ""}


def last_published(db: Session) -> dict[str, Any]:
    """The newest post each platform confirmed, whatever lane wrote it."""
    from app.models.newsdesk import NdPost, NdTelegramPost
    from app.models.trending import TtPost

    tg = db.scalar(select(NdTelegramPost).where(NdTelegramPost.status == "delivered", NdTelegramPost.delivered_at.isnot(None))
                   .order_by(NdTelegramPost.delivered_at.desc()).limit(1))
    xs = [db.scalar(select(m).where(m.status == "published", m.published_at.isnot(None)).order_by(m.published_at.desc()).limit(1)) for m in (NdPost, TtPost)]
    x = max((p for p in xs if p is not None), key=lambda p: _iso(p.published_at) or "", default=None)
    return {"telegram": {"at": _iso(tg.delivered_at), "headline": tg.headline, "url": tg.url} if tg is not None else None,
            "x": {"at": _iso(x.published_at), "headline": x.text.split("\n")[0][:200]} if x is not None else None}


def next_slot(db: Session, now: datetime) -> dict[str, Any]:
    """The next scheduled slot, and the one open now (its post not out yet). A slot with nothing worth posting stays empty by design."""
    from app.models.newsdesk import NdSettings
    from app.newsdesk import events

    s = db.get(NdSettings, 1)
    if s is None or s.kill_switch or not s.automation:
        return {"at": None, "dubai": None, "open": None, "stopped": "emergency stop" if s is not None and s.kill_switch else "automation is off"}
    p = events.policy(s.state or {})
    if events.sched(p) != "slots":  # owner, 2026-12-05: flexible pacing is the normal state, not a stop
        return {"at": None, "dubai": None, "open": None, "stopped": None, "flow": True}
    sc = events.schedule(db, now, p)
    open_ = next((x["dubai"] for x in sc["slots"] if x["state"] == "open"), None)
    return {"at": sc["next_slot"], "dubai": sc["next_slot_dubai"], "open": open_, "stopped": None}


def _lane(name: str, state: str, why: str, **extra: Any) -> dict[str, Any]:
    return {"name": name, "state": state, "why": why, **extra}


def lanes(db: Session, now: datetime, settings: Any) -> list[dict[str, Any]]:
    """What is running, paused, failing or waiting for the owner, lane by lane, each with its reason in plain words (owner, 2026-12-05:
    "Clearly show what is running, paused, failing or awaiting approval"). Read-only; every value comes from the lanes' own records."""
    from datetime import timedelta

    from sqlalchemy import func, or_

    from app.models.newsdesk import NdEvent, NdTelegramPost
    from app.newsdesk import engine, marketlane
    from app.newsdesk import telegram as tgl

    off = settings.jobs_off(["newsdesk.tick", "newsdesk.telegram", "newsdesk.market_lane", "newsdesk.daily_report", "trending.tick"])
    stop = engine.emergency_stop(db)
    paused = engine.automation_paused(db)
    day = now - timedelta(days=1)
    out: list[dict[str, Any]] = []

    # Telegram news
    t = tgl.settings_row(db)
    run = (t.state or {}).get("last_run") or {}
    news_only = or_(NdTelegramPost.writer.is_(None), NdTelegramPost.writer.notlike("market-lane%"))
    sent = int(db.scalar(select(func.count()).select_from(NdTelegramPost).where(NdTelegramPost.status.in_(tgl.COUNTED), news_only,
                                                                               NdTelegramPost.created_at >= day)) or 0)
    failed = int(db.scalar(select(func.count()).select_from(NdEvent).where(NdEvent.tg_status == "failed", NdEvent.released_at >= day)) or 0)
    waiting = int(db.scalar(select(func.count()).select_from(NdEvent).where(NdEvent.tg_status.in_(("approval", "held")), NdEvent.created_at >= day)) or 0)
    cap = max(1, int(t.max_per_day or 0))
    if "newsdesk.telegram" in off:
        st, why = "stopped", "Its job is turned off on the server (SCHEDULER_DISABLED_JOBS)"
    elif stop or paused:
        st, why = "paused", stop or paused
    elif not t.enabled:
        st, why = "paused", "Telegram news is turned off in Settings › News Desk"
    elif failed:
        st, why = "failing", f"{failed} post{'s' if failed != 1 else ''} not delivered in the last 24 hours"
    else:
        st, why = "running", run.get("skipped") or ("Posted" if run.get("sent") else "Checking for the next story")
    out.append(_lane("Telegram news", st, why, today=sent, limit=cap, waiting=waiting, last_check=run.get("at")))

    # X
    from app.trending.coordinate import newsdesk_live

    x_live = newsdesk_live(db)
    xfail = int(db.scalar(select(func.count()).select_from(NdEvent).where(NdEvent.x_status == "failed", NdEvent.released_at >= day)) or 0)
    spend = _x_today(db, now)
    xcap = float(getattr(settings, "x_daily_budget_usd", 0) or 0)
    if "newsdesk.tick" in off:
        xs, xwhy = "stopped", "The News Desk job is turned off on the server"
    elif stop or paused:
        xs, xwhy = "paused", stop or paused
    elif xfail:
        xs, xwhy = "failing", f"{xfail} X post{'s' if xfail != 1 else ''} failed in the last 24 hours"
    elif not x_live:
        xs, xwhy = "dry_run", "Dry run: posts are recorded, not sent"
    else:
        xs, xwhy = "running", "Live"
    out.append(_lane("X", xs, xwhy, spent_usd=round(spend, 3), cap_usd=xcap))

    # market alerts
    m = marketlane.mode(settings)
    if "newsdesk.market_lane" in off or m == "off":
        ms, mwhy = "off", "Turned off (TERMINAL_MARKET_ALERTS)"
    elif stop or paused:
        ms, mwhy = "paused", stop or paused
    elif m != "live":
        ms, mwhy = "preview", "Preview: alerts are written for review, not posted"
    else:
        ms, mwhy = "running", "Live: big moves only, with their own small budget"
    mw = int(db.scalar(select(func.count()).select_from(NdEvent).where(NdEvent.status == "lane_stat", NdEvent.tg_status == "approval", NdEvent.created_at >= day)) or 0)
    out.append(_lane("Market alerts", ms, mwhy, waiting=mw))

    # daily report
    out.append(_lane("Daily report", "off" if "newsdesk.daily_report" in off else "running",
                     "Turned off on the server" if "newsdesk.daily_report" in off else "Sent to the owner at 08:00 UTC"))
    return out


def _x_today(db: Session, now: datetime) -> float:
    """Today's (UTC) X spend as the connector recorded it before each request."""
    from app.models.enums import Platform
    from app.models.social_intel import ConnectorState

    state = db.scalar(select(ConnectorState).where(ConnectorState.platform == Platform.X))
    usage = (state.usage if state else None) or {}
    key = now.strftime("%Y-%m-%d")
    return sum(float((v or {}).get("cost") or 0) for k, v in usage.items() if str(k).startswith(key))


def _age_min(v: datetime | None, now: datetime) -> int | None:
    from app.terminal.editor import _utc

    return None if v is None else max(0, int((now - _utc(v)).total_seconds() // 60))  # type: ignore[operator]


def _story(e: Any, now: datetime) -> dict[str, Any]:
    return {"id": e.id, "headline": (e.headline or e.title or "")[:200], "status": e.status, "score": round(float(e.virality or 0)), "evidence": e.evidence or "",
            "age_min": _age_min(e.first_seen or e.released_at, now), "tg_status": e.tg_status, "note": (e.tg_note or e.why or "")[:300]}


def quiet(db: Session, now: datetime, settings: Any) -> dict[str, Any]:
    """Why nothing is publishing on Telegram right now, in plain words (owner, 2026-12-05): what the lane last said, the next eligible
    story with its score and what stands in its way, and the important stories that ended without going out. Read-only: the same query
    as the lane's queue (events.pending) without its side effects."""
    from datetime import timedelta

    from app.models.newsdesk import NdEvent
    from app.newsdesk import events
    from app.newsdesk import telegram as tgl

    t = tgl.settings_row(db)
    run = (t.state or {}).get("last_run") or {}
    last = last_published(db)["telegram"]
    waiting = list(db.scalars(select(NdEvent).where(NdEvent.status == events.RELEASED, NdEvent.tg_status.in_(("pending", "queued")),
                                                    NdEvent.released_at >= now - timedelta(hours=12)).order_by(NdEvent.released_at, NdEvent.id).limit(3)))
    if waiting:
        nxt = _story(waiting[0], now)
        blocker = tgl.over_limit(db, t, now, waiting[0].slot, major=bool((waiting[0].facts or {}).get("major"))) or run.get("skipped") or waiting[0].tg_note or ""
        nxt["blocker"] = blocker or "Nothing: it goes out on the lane's next run"
    else:
        cand = db.scalar(select(NdEvent).where(NdEvent.status == "candidate", NdEvent.first_seen >= now - timedelta(hours=6))
                         .order_by(NdEvent.virality.desc(), NdEvent.id.desc()).limit(1))
        nxt = _story(cand, now) if cand is not None else None
        if nxt is not None:
            nxt["blocker"] = f"Not released by the News Desk yet: {cand.why}" if cand.why else "Not released by the News Desk yet"
    lost = [_story(e, now) for e in db.scalars(select(NdEvent).where(NdEvent.status.in_(("missed", "rejected")), NdEvent.updated_at >= now - timedelta(hours=24))
                                                 .order_by(NdEvent.virality.desc()).limit(8)) if (e.facts or {}).get("lost_alerted")]
    since = _age_min(datetime.fromisoformat(last["at"]), now) if last and last.get("at") else None
    return {"last_post_min": since, "why": run.get("skipped") or ("Posted on the last run" if run.get("sent") else ""), "checked_at": run.get("at"),
            "next": nxt, "lost": lost}


def view(db: Session, now: datetime, settings: Any) -> dict[str, Any]:
    return {"pc": pc(db, now, settings), "last": last_published(db), "next": next_slot(db, now), "lanes": lanes(db, now, settings),
            "quiet": quiet(db, now, settings)}
