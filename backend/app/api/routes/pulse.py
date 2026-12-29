"""Telegram Pulse admin API (Admin › Publishing › Telegram Pulse; owner login, like every /api/ route outside /api/members/).

GET  /api/pulse                          modes (read-only), measurements, recommended stories, emerging, missed, opportunities, own channel
POST /api/pulse/submit                   one field: a headline or a link; investigated at once (app/pulse/investigate)
POST /api/pulse/candidates/{id}/approve  approval mode only: sends through the Telegram lane (optional edited text, re-checked)
POST /api/pulse/candidates/{id}/reject
PULSE_MODE, PULSE_OWN_METRICS, PULSE_OWN_VIEWS are Railway variables: shown here, never changed here.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import DbSession
from app.config.settings import get_settings
from app.db.base import utcnow

router = APIRouter(tags=["pulse"])


@router.get("/pulse")
def overview(db: DbSession) -> dict[str, Any]:
    from app.pulse import view

    out = view.overview(db, utcnow(), get_settings())
    db.commit()
    return out


class SubmitIn(BaseModel):
    text: str = Field(..., min_length=3, max_length=1000)  # a headline, or a link, or both


@router.post("/pulse/submit")
async def submit(body: SubmitIn, db: DbSession) -> dict[str, Any]:
    from app.pulse import investigate, modes

    s = get_settings()
    if modes.mode(s) == "off":
        raise HTTPException(409, "Telegram Pulse is off (PULSE_MODE=off)")
    try:
        report = await investigate.investigate(db, s, body.text, utcnow(), via="dashboard")
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return report


class ApproveIn(BaseModel):
    text: str | None = Field(None, max_length=900)  # the owner's edited words (every gate runs on them)


@router.post("/pulse/candidates/{cid}/approve")
async def approve(cid: int, body: ApproveIn, db: DbSession) -> dict[str, Any]:
    from app.pulse import modes, publish
    from app.telegram.service import make_client

    s = get_settings()
    if modes.mode(s) != "approval":
        raise HTTPException(409, f"PULSE_MODE is {modes.mode(s)}: Approve works only in approval mode")
    if not s.telegram_configured:
        raise HTTPException(409, "Telegram bot token not set")
    client = make_client(s)
    try:
        out = await publish.approve(db, cid, utcnow(), s, client, text=body.text)
    finally:
        await client.aclose()
    if not out.get("ok"):
        raise HTTPException(409, out.get("why") or "not sent")
    return out


class RejectIn(BaseModel):
    note: str = Field("", max_length=300)


@router.post("/pulse/candidates/{cid}/reject")
def reject(cid: int, body: RejectIn, db: DbSession) -> dict[str, Any]:
    from app.pulse import publish

    out = publish.reject(db, cid, utcnow(), body.note)
    if not out.get("ok"):
        raise HTTPException(409, out.get("why") or "not rejected")
    return out
