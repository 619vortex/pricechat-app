"""Admin › GUMMY Brain and BAKED Brain API (app/gummy_game/brain.py), behind the owner login: /api/gummy-brain and /api/baked-brain, the same
endpoints, each working on its own character only. Overrides change only his next scheduled step."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field

from app.api.deps import DbSession, Runtime
from app.api.schemas import StrictInput
from app.gummy_game import brain, characters

router = APIRouter(tags=["gummy-brain"])
Who = Literal["gummy", "baked"]


@router.get("/{who}-brain")
def overview(who: Who, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    with characters.use(who):
        return brain.overview(db, runtime.settings)


class OverrideIn(StrictInput):
    kind: Literal["diary", "finance", "job", "adventure"]
    value: str | None = Field(None, max_length=220)


@router.post("/{who}-brain/override")
def override(who: Who, payload: OverrideIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    with characters.use(who):
        try:
            brain.set_override(db, payload.kind, payload.value)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        return brain.overview(db, runtime.settings)


@router.post("/{who}-brain/proposal/{index}/{decision}")
def proposal(who: Who, index: int, decision: Literal["approve", "reject"], db: DbSession, runtime: Runtime) -> dict[str, Any]:
    with characters.use(who):
        try:
            brain.decide_proposal(db, index, decision == "approve")
        except ValueError as e:
            raise HTTPException(409, str(e)) from e
        return brain.overview(db, runtime.settings)


class MemoryIn(StrictInput):
    add: str | None = Field(None, max_length=120)
    remove: int | None = None


@router.post("/{who}-brain/memory")
def memory(who: Who, payload: MemoryIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    with characters.use(who):
        brain.memory(db, payload.add, payload.remove)
        return brain.overview(db, runtime.settings)


class PauseIn(StrictInput):
    paused: bool


@router.post("/{who}-brain/pause")
def pause(who: Who, payload: PauseIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    with characters.use(who):
        brain.pause(db, payload.paused)
        return brain.overview(db, runtime.settings)


class ControlIn(StrictInput):
    name: Literal["paused", "trades", "duo", "comedy"]
    on: bool


@router.post("/{who}-brain/control")
def control(who: Who, payload: ControlIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    with characters.use(who):
        brain.set_control(db, payload.name, payload.on)
        return brain.overview(db, runtime.settings)


class TipsIn(StrictInput):
    amount: int | None = None
    per_day: int | None = None
    cooldown_days: int | None = None
    min_days: int | None = None
    max_share: float | None = None


@router.post("/{who}-brain/tips")
def tips_config(who: Who, payload: TipsIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    with characters.use(who):
        from app.gummy_game import tips

        try:
            tips.update_config(db, payload.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return brain.overview(db, runtime.settings)
