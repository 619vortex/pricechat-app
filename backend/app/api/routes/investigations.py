"""Admin › Intelligence › Investigations (owner login: not on the public list). The live investigation dashboard, case details, chart images
and the owner's review. Review buttons ONLY record feedback (LEARN); nothing here publishes or changes a setting."""

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import Field
from sqlalchemy import select

from app.api.deps import DbSession
from app.api.schemas import StrictInput
from app.config.settings import get_settings
from app.intel import investigate as INV
from app.models.investigations import InvCase, InvDraft

router = APIRouter(prefix="/intel/investigations", tags=["intel"])


@router.get("/dashboard")
def dashboard(db: DbSession, limit: int = Query(60, ge=1, le=300)) -> dict[str, Any]:
    return INV.dashboard(db, get_settings(), limit=limit)


@router.get("/newsroom")
def newsroom(db: DbSession) -> dict[str, Any]:
    """The shadow newsroom in one read: proposed posts, what was left out and why, open investigations, the watch's health, latency."""
    from app.intel import newsroom as NR

    return NR.snapshot(db, get_settings())


@router.get("/cases")
def cases(db: DbSession, status: str | None = Query(None, max_length=14), limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    q = select(InvCase).order_by(InvCase.opened_at.desc()).limit(limit)
    if status:
        q = q.where(InvCase.status == status)
    return {"cases": [INV.case_row(db, c) for c in db.scalars(q)]}


@router.get("/cases/{case_id}")
def case(case_id: int, db: DbSession) -> dict[str, Any]:
    c = db.get(InvCase, case_id)
    if c is None:
        raise HTTPException(404, "No such case.")
    return INV.case_detail(db, c)


@router.get("/drafts/{draft_id}/chart.png")
def chart(draft_id: int, db: DbSession) -> Response:
    d = db.get(InvDraft, draft_id)
    if d is None or not d.chart_png:
        raise HTTPException(404, "No chart.")
    return Response(content=d.chart_png, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


class ReviewIn(StrictInput):
    verdict: str = Field(..., pattern="^(good|rejected)$")
    reason: str = Field("", max_length=500)


@router.post("/drafts/{draft_id}/review")
def review(draft_id: int, body: ReviewIn, db: DbSession) -> dict[str, Any]:
    """Feedback only: approve as good / reject + reason. Nothing is published."""
    try:
        d = INV.review(db, draft_id, body.verdict, body.reason)
    except KeyError as e:
        raise HTTPException(404, "No such draft.") from e
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return {"ok": True, "id": d.id, "review": d.review, "published": False}
