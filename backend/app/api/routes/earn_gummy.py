"""pricechat.live/earn/gummy: GUMMY's live market figures and mood (public, read-only)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response

from app.api.deps import DbSession
from app.earn import gummy_market

router = APIRouter(tags=["earn"])


@router.get("/earn/gummy")
async def gummy(db: DbSession) -> dict[str, Any]:
    """Live figures from DEX Screener (cached 30 s), GUMMY's mood from real trades in the last hour, and our own 24 h price samples.
    A figure that isn't available is null (the page hides it); nothing is simulated."""
    out = await gummy_market.state(db)
    from app.config.settings import get_settings
    from app.gummy_game import service as gummy_life

    if gummy_life.mode(get_settings()) == "live":  # the community's GUMMY from the Telegram game, the same numbers and look
        try:
            out["life"] = gummy_life.life_view(db)
        except Exception:  # noqa: BLE001 - the page works without it
            out["life"] = None
    return out


@router.get("/earn/gummy/wallet")
def gummy_wallet(db: DbSession) -> dict[str, Any]:
    """GUMMY's own wallet and his PAPER liquidity position (transparency only; 404 while GUMMY_WALLET_MODE is off)."""
    from fastapi import HTTPException

    from app.gummy_game import wallet

    out = wallet.view(db)
    if out is None:
        raise HTTPException(404, "Not available.")
    return out


@router.get("/earn/gummy/life.gif")
def life_gif(db: DbSession) -> Response:
    """GUMMY as he looks right now in the Telegram game (animated pixel art). Cached a minute."""
    from app.gummy_game import service as gummy_life

    return Response(gummy_life._gif(gummy_life.life_view(db)["look"]), media_type="image/gif", headers={"Cache-Control": "public, max-age=60"})
