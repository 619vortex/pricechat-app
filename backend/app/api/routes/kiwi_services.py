"""Admin › Kiwi Services (/api/kiwi/admin/*): admin-only (not on admin_auth's public list).

GET  /kiwi/admin           the report (app/kiwi/admin.py) and the current settings
POST /kiwi/admin/test      a real request as the owner (flows.owner_test): through the queue and the Spark worker to the owner's own
                          Telegram, counted like any other
PUT  /kiwi/admin/settings  service status (guarded: preview / available need a handler in code; an AI service's "available" also needs
                          confirm_public and the customer worker online for it with a passing security check), allowances, costs,
                          promo rest days and frequency, planned prices (never charged)
"""

from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import Field

from app.api.deps import DbSession, Runtime
from app.api.schemas import StrictInput
from app.kiwi import admin, flows, ledger, registry

router = APIRouter(tags=["kiwi-services"])


@router.get("/kiwi/services")
def kiwi_public(db: DbSession) -> dict[str, Any]:
    """Public, for the website's Services page: each service, whether it is open to everyone now, its free limit and an example. A
    service in preview reads "upcoming". The queue is a count per service ("" = a request starts at once); nothing about members."""
    from app.kiwi import jobs, tg

    live = registry.mode() == "live"
    st = registry.statuses(db) if live else {}
    queues = jobs.queue_state(db) if live else {}
    return {"services": [{"key": s.key, "emoji": s.emoji, "name": s.name, "line": s.line, "example": s.example, "limit": tg.limit_of(db, s.key),
                          "open": st.get(s.key) == "available",
                          "queue": tg.queue_word(queues.get(registry.KINDS.get(s.key, ""))) if st.get(s.key) == "available" else ""} for s in registry.SERVICES if s.key != "account"],
            "open_url": tg.start_url(db, "web") if live else None}


@router.get("/kiwi/admin")
def kiwi_admin(db: DbSession) -> dict[str, Any]:
    out = admin.report(db)
    db.commit()
    return out


class AllowanceIn(StrictInput):
    limit: int = Field(..., ge=0, le=100_000)
    period: str = Field(..., pattern="^(day|week|month)$")


class KiwiSettingsIn(StrictInput):
    status: dict[str, str] | None = None  # {"ai": "preview"}
    confirm_public: bool = False  # the owner's explicit OK to open an AI service to everyone ("available")
    allowances: dict[str, dict[str, AllowanceIn]] | None = None  # {"member": {"ai": {"limit": 10, "period": "day"}}}
    costs: dict[str, float | None] | None = None  # ledger.COST_KEYS
    rest_days: list[int] | None = Field(None, max_length=7)
    promo_every_days: int | None = Field(None, ge=0, le=30)  # 1 = daily, 0 = paused
    prices: dict[str, float | None] | None = None  # planned $ a month per paid tier; nothing is charged


@router.put("/kiwi/admin/settings")
def kiwi_settings(payload: KiwiSettingsIn, db: DbSession) -> dict[str, Any]:
    """All or nothing: any refused change (an unbuilt service set available, an unknown key) rolls everything back."""
    try:
        for key, value in (payload.status or {}).items():
            registry.set_status(db, key, value, confirm_public=payload.confirm_public)
        for tier, per in (payload.allowances or {}).items():
            for svc, a in per.items():
                ledger.set_allowance(db, tier, svc, a.limit, a.period)
        if payload.costs is not None:
            ledger.set_costs(db, payload.costs)
        if payload.rest_days is not None:
            if any(not 0 <= d <= 6 for d in payload.rest_days):
                raise ValueError("Rest days are 0 (Monday) to 6 (Sunday).")
            registry.save(db, promo={**(registry.stored(db).get("promo") or {}), "rest_days": sorted(set(payload.rest_days))})
        if payload.promo_every_days is not None:
            registry.save(db, promo={**(registry.stored(db).get("promo") or {}), "every_days": payload.promo_every_days})
        if payload.prices is not None:
            ledger.set_prices(db, payload.prices)
    except ValueError as e:
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
    db.commit()
    return admin.settings_view(db)


class KiwiTestIn(StrictInput):
    service: str = Field(..., pattern="^(" + "|".join(flows.TEST_SERVICES) + ")$")
    text: str = Field(..., min_length=1, max_length=20_000)


@router.post("/kiwi/admin/test")
async def kiwi_test(payload: KiwiTestIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    from app.api.routes import kiwi_worker  # its telegram_client: the bot's client (tests replace it there)

    client = kiwi_worker.telegram_client(runtime)
    try:
        return await flows.owner_test(db, client, payload.service, payload.text)
    except ValueError as e:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from None
    finally:
        close = getattr(client, "aclose", None)
        if close is not None:
            await close()
