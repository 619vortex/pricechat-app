"""Admin › GUMMY Brain and BAKED Brain API (app/gummy_game/brain.py), behind the owner login: /api/gummy-brain and /api/baked-brain, the same
endpoints, each working on its own character only. Overrides change only his next scheduled step."""

from __future__ import annotations

from typing import Annotated, Any, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Cookie, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import Field

from app.api.deps import DbSession, Runtime
from app.api.schemas import StrictInput
from app.gummy_game import brain, characters, x_life
from app.security.admin_auth import COOKIE as ADMIN_COOKIE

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


# --- GUMMY's own X account (x_life.py) -----------------------------------------------------------------------------------------------------

AdminCookie = Annotated[str | None, Cookie(alias=ADMIN_COOKIE)]


class XKeysIn(StrictInput):
    client_id: str = Field(min_length=10, max_length=200)
    client_secret: str = Field(min_length=10, max_length=200)


@router.post("/gummy-brain/x/keys")
def x_keys(payload: XKeysIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    x_life.save_keys(runtime.settings, payload.client_id, payload.client_secret)
    return brain.overview(db, runtime.settings)


@router.post("/gummy-brain/x/connect")
def x_connect(runtime: Runtime, pc_admin: AdminCookie = None) -> dict[str, str]:
    try:
        return {"url": x_life.authorize_url(runtime.settings, pc_admin)}
    except x_life.XError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/gummy-brain/x/callback", include_in_schema=False)
async def x_callback(db: DbSession, runtime: Runtime, code: str | None = None, state: str | None = None, error: str | None = None,
                     pc_admin: AdminCookie = None) -> RedirectResponse:
    back = f"{runtime.settings.dashboard_url.rstrip('/')}/gummy-brain"
    if error or not code or not state:
        return RedirectResponse(f"{back}?{urlencode({'x_error': 'X did not allow it.'})}", status_code=303)
    try:
        await x_life.finish(db, runtime.settings, code, state, pc_admin)
    except x_life.XError as exc:
        return RedirectResponse(f"{back}?{urlencode({'x_error': str(exc)[:300]})}", status_code=303)
    return RedirectResponse(f"{back}?x=connected", status_code=303)


@router.post("/gummy-brain/x/line/{lid}/{decision}")
def x_line(lid: str, decision: Literal["approve", "reject"], db: DbSession, runtime: Runtime) -> dict[str, Any]:
    try:
        x_life.decide(db, lid, decision == "approve")
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    return brain.overview(db, runtime.settings)


@router.post("/gummy-brain/x/{what}")
def x_switch(what: Literal["pause", "resume", "disconnect"], db: DbSession, runtime: Runtime) -> dict[str, Any]:
    if what == "disconnect":
        x_life.disconnect(db, runtime.settings)
    else:
        x_life.pause(db, what == "pause")
    return brain.overview(db, runtime.settings)
