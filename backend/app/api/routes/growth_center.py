"""Growth Center routes (measurement only).

Public (under /api/members/, which needs no owner login):
  POST /members/v            one page view, counted on our own server (no cookie set, no IP stored; Do Not Track and Global
                             Privacy Control are honoured). Always answers 204, so the website never waits or shows an error.
Owner only (everything else is behind the owner login): the dashboard, the named invite links, lessons and the bot's permissions.
Nothing here sends a Telegram message. All of it answers 404 while GROWTH_CENTER_MODE is off (the visit counter answers 204 and
records nothing).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import Field

from app.api.deps import DbSession, Runtime
from app.api.routes.members import SessionToken, _current
from app.api.schemas import StrictInput
from app.db.base import utcnow
from app.growth_center import lessons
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


# ---------------------------------------------------------------- owner


@router.get("/growth-center/overview")
def overview(db: DbSession, runtime: Runtime, period: int = Query(30)) -> dict[str, Any]:
    _on(runtime)
    if period not in (0, 30, 90):
        raise HTTPException(400, "period is 30 or 90 days, or 0 for everything since measuring began.")
    out = gc.overview(db, runtime.settings, utcnow(), period)
    try:  # 2026-12-07: the referral funnel (members/referrals.funnel), counts only
        from datetime import timedelta

        from app.members import referrals

        now = utcnow()
        out["referrals"] = referrals.funnel(db, now - timedelta(days=period or 3650), now)
    except Exception:  # noqa: BLE001 - one block never breaks the overview
        db.rollback()
        out["referrals"] = None
    return out


@router.get("/growth-center/permissions")
async def permissions(runtime: Runtime) -> dict[str, Any]:
    _on(runtime)
    client = _client(runtime)
    try:
        return {"chat": destinations.COMMUNITY, "permissions": await gc_tg.permissions(client)}
    finally:
        await client.aclose()


class LinkIn(StrictInput):
    source: str | None = Field(None, max_length=16)  # one source; empty = every source that has no link yet


@router.post("/growth-center/links")
async def create_links(payload: LinkIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """The dashboard's Create links button: the only place a named invite link is ever created."""
    _on(runtime)
    if payload.source is not None and payload.source not in gc.rules.SOURCES:
        raise HTTPException(400, "Unknown source.")
    client = _client(runtime)
    try:
        rows = [await gc.create_link(db, client, payload.source, "admin")] if payload.source else await gc.create_missing_links(db, client, "admin")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - usually the missing "Invite users via link" right
        db.rollback()
        raise HTTPException(409, f"Telegram refused to create the link ({type(exc).__name__}). Check the bot's permissions below.") from exc
    finally:
        await client.aclose()
    return {"links": [{"id": r.id, "name": r.name, "url": r.url, "source": r.source} for r in rows]}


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


@router.get("/growth-center/lessons")
def list_lessons(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    _on(runtime)
    return {"lessons": lessons.listing(db, utcnow())}


@router.post("/growth-center/lessons/refresh")
def refresh_lessons(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    _on(runtime)
    return lessons.run(db, utcnow())


@router.post("/growth-center/lessons/{lesson_id}/applied")
def lesson_applied(lesson_id: int, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    _on(runtime)
    try:
        row = lessons.mark_applied(db, lesson_id, "admin", utcnow())
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"ok": True, "status": row.status, "applied_at": row.applied_at.isoformat() if row.applied_at else None}


@router.post("/growth-center/lessons/{lesson_id}/dismiss")
def lesson_dismiss(lesson_id: int, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    _on(runtime)
    try:
        lessons.dismiss(db, lesson_id, utcnow())
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"ok": True}
