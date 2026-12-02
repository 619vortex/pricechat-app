"""Admin › Telegram Ads (app/gummy_game/ads.py), behind the owner login: campaign links and the onboarding numbers. Nothing here buys an ad."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field

from app.api.deps import DbSession, Runtime
from app.api.schemas import StrictInput
from app.gummy_game import ads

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
