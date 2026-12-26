"""Community › Invite Manager: the owner's desktop Invite Manager, shown and controlled from the admin panel (app/invite_manager/relay.py).

/api/invite-manager/status, /api/invite-manager/relay/{path}  the owner's (admin login)
/api/invite-manager/pc/next, /api/invite-manager/pc/result     the PC's panel link (its own bearer token; public prefix in admin_auth)
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.api.deps import Runtime
from app.invite_manager.relay import RELAY, path_problem, token_ok

router = APIRouter(prefix="/invite-manager", tags=["invite-manager"])
Bearer = Annotated[str | None, Header(alias="Authorization")]


@router.get("/status")
def status() -> dict[str, Any]:
    """Whether the Invite Manager on the PC is connected (it polls every few seconds while it is open)."""
    return RELAY.status()


@router.api_route("/relay/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def relay(path: str, request: Request) -> Response:
    """One call of the Invite Manager's own interface, answered by the app on the PC."""
    why = path_problem(path)
    if why:
        raise HTTPException(403, why)
    body = (await request.body()).decode("utf-8", "replace") if request.method != "GET" else None
    out = await RELAY.ask(request.method, path, request.url.query, body)
    if "raw" in out:
        return Response(out["raw"], status_code=out["status"], media_type=out["content_type"], headers={"Cache-Control": "private, max-age=300"})
    return Response(out["body"], status_code=out["status"], media_type=out.get("content_type") or "application/json",
                    headers={"Cache-Control": "no-store"})


def _pc(runtime: Any, authorization: str | None) -> None:
    if not token_ok(runtime.settings, authorization):
        raise HTTPException(401, "Unknown Invite Manager token.")


@router.get("/pc/next")
async def pc_next(runtime: Runtime, authorization: Bearer = None, version: str = Query("", max_length=40), port: int = Query(0, ge=0, le=65535),
                  accounts: int = Query(0, ge=0, le=1000)) -> dict[str, Any]:
    """The PC's long poll: the next request from the panel, or {"job": null} after about 25 seconds."""
    _pc(runtime, authorization)
    job = await RELAY.next({"version": version, "port": port, "accounts": accounts})
    if job is None:
        return {"job": None}
    return {"job": {"id": job.id, "method": job.method, "path": "/" + job.path, "query": job.query, "body": job.body}}


class ResultIn(BaseModel):
    id: int = Field(ge=1)
    status: int = Field(ge=100, le=599)
    content_type: str = Field("", max_length=120)
    body_b64: str = Field("", max_length=8_000_000)


@router.post("/pc/result")
def pc_result(payload: ResultIn, runtime: Runtime, authorization: Bearer = None) -> dict[str, bool]:
    _pc(runtime, authorization)
    return {"ok": RELAY.answer(payload.id, payload.status, payload.content_type, payload.body_b64)}
