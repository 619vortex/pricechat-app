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
    if events.sched(p) != "slots":
        return {"at": None, "dubai": None, "open": None, "stopped": "no fixed slots"}
    sc = events.schedule(db, now, p)
    open_ = next((x["dubai"] for x in sc["slots"] if x["state"] == "open"), None)
    return {"at": sc["next_slot"], "dubai": sc["next_slot_dubai"], "open": open_, "stopped": None}


def view(db: Session, now: datetime, settings: Any) -> dict[str, Any]:
    return {"pc": pc(db, now, settings), "last": last_published(db), "next": next_slot(db, now)}
