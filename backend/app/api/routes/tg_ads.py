"""Admin › Telegram Ads (app/gummy_game/ads.py), behind the owner login: campaign links and the onboarding numbers. Nothing here buys an ad."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field

from app.api.deps import DbSession, Runtime
from app.api.schemas import StrictInput
from app.gummy_game import ads
from app.telegram.errors import TelegramNotConfiguredError
from app.telegram.service import make_client

router = APIRouter(tags=["tg-ads"])


@router.get("/tg-ads")
def overview(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    return ads.report(db, runtime.settings)


class CampaignIn(StrictInput):
    code: str = Field(..., min_length=1, max_length=24)
    who: Literal["gummy", "baked", "both"]
    name: str = Field("", max_length=60)
    spend_usd: float = Field(0, ge=0, le=1_000_000)


@router.post("/tg-ads/campaign")
def campaign(payload: CampaignIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    try:
        ads.save_campaign(db, payload.code, payload.who, payload.name, payload.spend_usd)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return ads.report(db, runtime.settings)


class OnIn(StrictInput):
    on: bool


class TickIn(OnIn):
    key: str = Field(..., max_length=24)


@router.get("/tg-ads/checklist")
async def checklist(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    try:
        client = make_client(runtime.settings, runtime.telegram.transport)
    except TelegramNotConfiguredError:
        return await ads.checklist(db, None, runtime.settings)
    try:
        return await ads.checklist(db, client, runtime.settings)
    finally:
        await client.aclose()


@router.post("/tg-ads/tick")
async def tick(payload: TickIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    try:
        ads.set_tick(db, payload.key, payload.on)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return await checklist(db, runtime)


@router.post("/tg-ads/test-link")
def test_link(payload: OnIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """The fresh-user test: a new secret link (the one before stops), or none."""
    ads.set_test(db, payload.on)
    return ads.report(db, runtime.settings)
