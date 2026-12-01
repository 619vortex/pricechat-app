"""pricechat.live/earn/gummy: GUMMY's live market figures and mood (public, read-only)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.api.deps import DbSession
from app.earn import gummy_market

router = APIRouter(tags=["earn"])


@router.get("/earn/gummy")
async def gummy(db: DbSession) -> dict[str, Any]:
    """Live figures from DEX Screener (cached 30 s), GUMMY's mood from real trades in the last hour, and our own 24 h price samples.
    A figure that isn't available is null (the page hides it); nothing is simulated."""
    return await gummy_market.state(db)
