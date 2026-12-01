"""Admin › GUMMY Brain API (app/gummy_game/brain.py), behind the owner login. Overrides change only his next scheduled step."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field

from app.api.deps import DbSession, Runtime
from app.api.schemas import StrictInput
from app.gummy_game import brain

router = APIRouter(tags=["gummy-brain"])


@router.get("/gummy-brain")
def overview(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    return brain.overview(db, runtime.settings)


class OverrideIn(StrictInput):
    kind: Literal["diary", "finance", "job", "adventure"]
    value: str | None = Field(None, max_length=220)


@router.post("/gummy-brain/override")
def override(payload: OverrideIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    try:
        brain.set_override(db, payload.kind, payload.value)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return brain.overview(db, runtime.settings)


@router.post("/gummy-brain/proposal/{index}/{decision}")
def proposal(index: int, decision: Literal["approve", "reject"], db: DbSession, runtime: Runtime) -> dict[str, Any]:
    try:
        brain.decide_proposal(db, index, decision == "approve")
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    return brain.overview(db, runtime.settings)


class MemoryIn(StrictInput):
    add: str | None = Field(None, max_length=120)
    remove: int | None = None


@router.post("/gummy-brain/memory")
def memory(payload: MemoryIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    brain.memory(db, payload.add, payload.remove)
    return brain.overview(db, runtime.settings)


class PauseIn(StrictInput):
    paused: bool


@router.post("/gummy-brain/pause")
def pause(payload: PauseIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    brain.pause(db, payload.paused)
    return brain.overview(db, runtime.settings)


class TipsIn(StrictInput):
    amount: int | None = None
    per_day: int | None = None
    cooldown_days: int | None = None
    min_days: int | None = None
    max_share: float | None = None


@router.post("/gummy-brain/tips")
def tips_config(payload: TipsIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    from app.gummy_game import tips

    try:
        tips.update_config(db, payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return brain.overview(db, runtime.settings)
