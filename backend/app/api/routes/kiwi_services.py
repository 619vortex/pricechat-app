"""Admin › Kiwi Services (/api/kiwi/admin/*): admin-only (not on admin_auth's public list).

GET  /kiwi/admin           the report (app/kiwi/admin.py) and the current settings
PUT  /kiwi/admin/settings  service status (guarded: preview / available need a handler in code; an AI service's "available" also needs
                          confirm_public and the customer worker online for it with a passing security check), allowances, costs,
                          promo rest days
"""

from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import Field

from app.api.deps import DbSession
from app.api.schemas import StrictInput
from app.kiwi import admin, ledger, registry

router = APIRouter(tags=["kiwi-services"])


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
    except ValueError as e:
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
    db.commit()
    return admin.settings_view(db)
