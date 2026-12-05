"""Kiwi Reconnect admin API (Admin › Community › Kiwi Reconnect; owner login, like every /api/ route outside /api/members/).

GET  /api/reconnect                 mode, settings, today's slots, statistics (live vs the shadow baseline), opt-outs, history
PUT  /api/reconnect/settings        tune windows, thresholds, pause
POST /api/reconnect/optout          an admin opts a member out (or back in)
GET  /api/reconnect/preview         who is eligible right now and a sample question for a few of them (nothing is posted)
KIWI_RECONNECT_MODE (off | shadow | live) is a Railway variable: shown here, never changed here.
"""

from __future__ import annotations

import random
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DbSession
from app.community import reconnect
from app.config.settings import get_settings
from app.db.base import utcnow
from app.models.reconnect import KrOptOut, KrTag

router = APIRouter(tags=["reconnect"])


def _settings_dict(s: Any) -> dict[str, Any]:
    return {"paused": s.paused, "timezone": s.timezone, "windows": s.windows, "min_messages": s.min_messages, "inactive_days": s.inactive_days,
            "max_inactive_days": s.max_inactive_days, "cooldown_days": s.cooldown_days, "return_messages": s.return_messages}


@router.get("/reconnect")
def overview(db: DbSession, limit: int = 100) -> dict[str, Any]:
    now = utcnow()
    s = reconnect.settings_row(db)
    st = dict(s.state or {})
    tags = list(db.scalars(select(KrTag).order_by(KrTag.id.desc()).limit(max(1, min(limit, 500)))))
    opt = list(db.scalars(select(KrOptOut).where(KrOptOut.active.is_(True)).order_by(KrOptOut.id.desc()).limit(200)))
    db.commit()
    return {"mode": reconnect.mode(get_settings()), "settings": _settings_dict(s), "today": {"day": st.get("day"), "slots": st.get("slots") or [],
            "done": st.get("done") or {}}, "stats": reconnect.stats(db, now), "history": [reconnect.tag_dict(t) for t in tags],
            "optouts": [{"user_id": o.user_id, "user_name": o.user_name, "via": o.via, "at": o.updated_at.isoformat()} for o in opt]}


class SettingsIn(BaseModel):
    paused: bool | None = None
    timezone: str | None = Field(None, max_length=64)
    windows: str | None = Field(None, max_length=64)
    min_messages: int | None = Field(None, ge=1, le=100)
    inactive_days: int | None = Field(None, ge=7, le=180)
    max_inactive_days: int | None = Field(None, ge=14, le=730)
    cooldown_days: int | None = Field(None, ge=60, le=365)  # never below the owner's 60 days
    return_messages: int | None = Field(None, ge=1, le=50)


@router.put("/reconnect/settings")
def save_settings(body: SettingsIn, db: DbSession) -> dict[str, Any]:
    s = reconnect.settings_row(db)
    data = body.model_dump(exclude_none=True)
    if "windows" in data:
        try:
            reconnect.parse_windows(data["windows"])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    if "timezone" in data:
        from zoneinfo import ZoneInfo

        try:
            ZoneInfo(data["timezone"])
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(422, "unknown timezone") from exc
    if data.get("max_inactive_days", s.max_inactive_days) <= data.get("inactive_days", s.inactive_days):
        raise HTTPException(422, "max_inactive_days must be more than inactive_days")
    for k, v in data.items():
        setattr(s, k, v)
    if {"windows", "timezone"} & data.keys():
        s.state = {**(s.state or {}), "day": None}  # re-plan today's slots with the new windows
    db.commit()
    return {"settings": _settings_dict(s)}


class OptOutIn(BaseModel):
    user_id: int = Field(..., gt=0)
    opted_out: bool = True
    user_name: str | None = Field(None, max_length=128)


@router.post("/reconnect/optout")
def optout(body: OptOutIn, db: DbSession) -> dict[str, Any]:
    reconnect.set_optout(db, body.user_id, body.user_name, "admin", active=body.opted_out)
    db.commit()
    return {"user_id": body.user_id, "opted_out": body.opted_out}


@router.get("/reconnect/preview")
def preview(db: DbSession, n: int = 3) -> dict[str, Any]:
    now = utcnow()
    s = reconnect.settings_row(db)
    _, ids = reconnect.community_ids(db)
    pool = reconnect.candidates(db, s, now, ids)
    rng = random.Random()
    sample = rng.sample(pool, min(max(1, min(n, 10)), len(pool))) if pool else []
    out = []
    for c in sample:
        q = reconnect.compose(db, c["user_id"], c["name"], ids, rng)
        out.append({"user_id": c["user_id"], "user_name": c["name"], "messages": c["messages"], "last_at": c["last_at"].isoformat(), **q})
    db.commit()
    return {"eligible": len(pool), "sample": out}
