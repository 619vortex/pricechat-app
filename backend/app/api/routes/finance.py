"""Admin › Finance API (app/finance), behind the owner login: /api/finance is not a public prefix (app/security/admin_auth).

Read-only towards every provider: nothing here moves money, signs anything or stores a key. Provider tokens stay in env vars and are
never part of a response."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field

from app.api.deps import DbSession, Runtime
from app.api.schemas import StrictInput
from app.finance import service as fin
from app.finance.service import FinanceError

router = APIRouter(tags=["finance"])

Category = Literal["hosting", "vpn_servers", "ai", "apis", "subscriptions", "domains", "app_stores", "crypto", "other"]
Project = Literal["price_chat", "kiwi_vpn", "gummy", "shared"]
Currency = Literal["USD", "EUR", "USDT", "SOL", "GUMMY"]
Cadence = Literal["monthly", "yearly", "one_off", "usage"]
Status = Literal["active", "cancelled"]
Reading = Literal["", "hetzner", "railway", "vercel", "ai", "x", "gummy_welcome"]


def _fail(e: FinanceError) -> HTTPException:
    return HTTPException(e.status, str(e))


@router.get("/finance")
async def overview(db: DbSession, runtime: Runtime, refresh: bool = False) -> dict[str, Any]:
    """The whole page: summary, cost items, wallets with balances, automatic readings, revenue. refresh=true reads providers again."""
    return await fin.overview(db, runtime.settings, refresh)


class CostInput(StrictInput):
    vendor: str = Field(..., min_length=1, max_length=80)
    category: Category
    project: Project
    amount: float | None = Field(None, ge=0, le=1e9)
    currency: Currency = "USD"
    cadence: Cadence
    next_renewal: date | None = None
    status: Status = "active"
    notes: str = Field("", max_length=2000)
    billing_url: str = Field("", max_length=300)
    reading: Reading = ""


class CostPatch(StrictInput):
    vendor: str | None = Field(None, min_length=1, max_length=80)
    category: Category | None = None
    project: Project | None = None
    amount: float | None = Field(None, ge=0, le=1e9)
    currency: Currency | None = None
    cadence: Cadence | None = None
    next_renewal: date | None = None
    status: Status | None = None
    notes: str | None = Field(None, max_length=2000)
    billing_url: str | None = Field(None, max_length=300)
    reading: Reading | None = None


# fields that may be cleared with null; the others keep their value when null is sent
NULLABLE = {"amount", "next_renewal", "notes", "billing_url", "reading"}


@router.post("/finance/costs")
def add_cost(payload: CostInput, db: DbSession) -> dict[str, Any]:
    try:
        return fin.cost_out(fin.add_cost(db, payload.model_dump()))
    except FinanceError as e:
        raise _fail(e) from e


@router.patch("/finance/costs/{cost_id}")
def edit_cost(cost_id: int, payload: CostPatch, db: DbSession) -> dict[str, Any]:
    values = {k: getattr(payload, k) for k in payload.model_fields_set if getattr(payload, k) is not None or k in NULLABLE}
    try:
        return fin.cost_out(fin.update_cost(db, cost_id, values))
    except FinanceError as e:
        raise _fail(e) from e


@router.delete("/finance/costs/{cost_id}")
def remove_cost(cost_id: int, db: DbSession) -> dict[str, Any]:
    try:
        fin.delete_cost(db, cost_id)
    except FinanceError as e:
        raise _fail(e) from e
    return {"ok": True}


class WalletInput(StrictInput):
    label: str = Field(..., min_length=1, max_length=80)
    address: str = Field(..., min_length=32, max_length=64)
    purpose: str = Field("", max_length=200)


@router.post("/finance/wallets")
def add_wallet(payload: WalletInput, db: DbSession) -> dict[str, Any]:
    try:
        w = fin.add_wallet(db, payload.label, payload.address, payload.purpose)
    except FinanceError as e:
        raise _fail(e) from e
    return {"id": w.id, "label": w.label, "chain": w.chain, "address": w.address, "purpose": w.purpose}


@router.delete("/finance/wallets/{wallet_id}")
def remove_wallet(wallet_id: int, db: DbSession) -> dict[str, Any]:
    try:
        fin.delete_wallet(db, wallet_id)
    except FinanceError as e:
        raise _fail(e) from e
    return {"ok": True}
