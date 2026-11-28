"""Growth Center routes.

Public (under /api/members/, which needs no owner login):
  POST /members/v            one page view, counted on our own server (no cookie set, no IP stored; Do Not Track and Global
                             Privacy Control are honoured). Always answers 204, so the website never waits or shows an error.
  GET  /members/g/{token}    the button under the bot's one-time nudge or welcome: notes the click, then opens the Passport.
Owner only (everything else is behind the owner login): the dashboard, invite links, the digest and the bot's permissions.
All of it answers 404 while GROWTH_CENTER_MODE is off.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import Field

from app.api.deps import DbSession, Runtime
from app.api.routes.members import SessionToken, _current
from app.api.schemas import StrictInput
from app.db.base import utcnow
from app.growth_center import service as gc
from app.growth_center import telegram as gc_tg
from app.security.client_ip import client_ip
from app.telegram import destinations

router = APIRouter(tags=["growth-center"])


def _on(runtime: Any) -> None:
    if not gc.on(runtime.settings):
        raise HTTPException(404, "Not found.")


def _client(runtime: Any) -> Any:
    from app.telegram.service import make_client

    if not runtime.settings.telegram_configured:
        raise HTTPException(400, "Telegram is not configured on this server.")
    return make_client(runtime.settings, runtime.telegram.transport)


# ---------------------------------------------------------------- public


class VisitIn(StrictInput):
    p: str = Field("/", max_length=300)
    r: str = Field("", max_length=300)
    us: str = Field("", max_length=60)
    uc: str = Field("", max_length=60)
    src: str = Field("", max_length=40)


def _own_hosts(request: Request, settings: Any) -> tuple[str, ...]:
    from urllib.parse import urlparse

    site = urlparse(getattr(settings, "predictions_site_url", "") or "https://pricechat.live").hostname or ""
    return tuple(h.removeprefix("www.") for h in ((request.headers.get("host") or "").split(":")[0], site) if h)


@router.post("/members/v", status_code=204)
def visit(payload: VisitIn, request: Request, db: DbSession, runtime: Runtime, pc_session: SessionToken = None) -> Response:
    if gc.on(runtime.settings) and request.headers.get("dnt") != "1" and request.headers.get("sec-gpc") != "1":
        try:
            gc.record_visit(db, path=payload.p, referrer=payload.r, utm_source=payload.us, utm_campaign=payload.uc, src=payload.src,
                            ua=request.headers.get("user-agent", ""), ip=client_ip(request, runtime.settings),
                            own_host=_own_hosts(request, runtime.settings),
                            member=_current(db, pc_session) if pc_session else None)
        except Exception:  # noqa: BLE001 - counting must never break the website
            db.rollback()
    return Response(status_code=204)


@router.get("/members/g/{token}")
def nudge_click(token: str, db: DbSession, runtime: Runtime) -> RedirectResponse:
    row = gc.click(db, token) if gc.on(runtime.settings) else None
    src = "tg-welcome" if row is not None and row.kind == "welcome" else "tg-nudge"
    return RedirectResponse(f"/passport?src={src}", status_code=302)


# ---------------------------------------------------------------- owner


@router.get("/growth-center/overview")
async def overview(db: DbSession, runtime: Runtime, period: int = Query(30)) -> dict[str, Any]:
    _on(runtime)
    if period not in (7, 30):
        raise HTTPException(400, "period is 7 or 30 days.")
    admins: set[int] = set()
    if runtime.settings.telegram_configured:
        client = _client(runtime)
        try:
            admins = await gc_tg.admins(client)
        finally:
            await client.aclose()
    if gc.db_empty(db):
        gc.rollup(db, utcnow())
    return gc.overview(db, runtime.settings, utcnow(), period, admins)


@router.post("/growth-center/rollup")
def rollup(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    _on(runtime)
    return {"rows": gc.rollup(db, utcnow())}


@router.get("/growth-center/permissions")
async def permissions(runtime: Runtime) -> dict[str, Any]:
    _on(runtime)
    client = _client(runtime)
    try:
        return {"chat": destinations.COMMUNITY, "permissions": await gc_tg.permissions(client)}
    finally:
        await client.aclose()


class LinkIn(StrictInput):
    source: str = Field(..., max_length=16)
    label: str = Field("", max_length=40)


@router.post("/growth-center/links")
async def create_link(payload: LinkIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    _on(runtime)
    client = _client(runtime)
    try:
        row = await gc.create_link(db, client, payload.source, payload.label, "owner")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - usually the missing "Invite users via link" right
        raise HTTPException(409, f"Telegram refused to create the link ({type(exc).__name__}). Check the bot's permissions below.") from exc
    finally:
        await client.aclose()
    return {"link": {"id": row.id, "name": row.name, "url": row.url, "source": row.source}}


@router.delete("/growth-center/links/{link_id}")
async def revoke_link(link_id: int, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    _on(runtime)
    client = _client(runtime)
    try:
        row = await gc.revoke_link(db, client, link_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    finally:
        await client.aclose()
    return {"ok": True, "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None}


@router.get("/growth-center/digest")
def digest(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    _on(runtime)
    row = gc.digest_draft(db, utcnow(), gc_tg.site(runtime.settings))
    return {"digest": {"week": row.week, "status": row.status, "text": row.text, "data": row.data, "sent_at": row.sent_at.isoformat() if row.sent_at else None,
                       "error": row.error}, "mode": gc.sub(runtime.settings, "digest")}


@router.post("/growth-center/digest/send")
async def send_digest(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    _on(runtime)
    if gc.sub(runtime.settings, "digest") == "off":
        raise HTTPException(400, "The weekly digest is switched off (GROWTH_DIGEST_MODE).")
    row = gc.digest_draft(db, utcnow(), gc_tg.site(runtime.settings))
    if row.status == "sent":
        raise HTTPException(409, "This week's digest was already posted.")
    client = _client(runtime)
    try:
        row = await gc_tg.post_digest(db, client, row, "owner")
    finally:
        await client.aclose()
    if row.status != "sent":
        raise HTTPException(502, f"Telegram did not take the digest ({row.error}).")
    return {"ok": True, "sent_at": row.sent_at.isoformat() if row.sent_at else None}
