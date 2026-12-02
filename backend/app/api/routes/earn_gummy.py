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


@router.get("/earn/gummy/card.png")
def gummy_card(db: DbSession) -> Response:
    """Today's adventure as a shareable picture (GUMMY's story; 404 while GUMMY_STORY_MODE is off)."""
    from fastapi import HTTPException

    from app.gummy_game import abilities, service as gummy_life, story

    if story.mode() == "off":
        raise HTTPException(404, "Not available.")
    _, v, _ = gummy_life.load(db)
    return Response(abilities.card_png(v.get("story") or {}, v["game"]), media_type="image/png", headers={"Cache-Control": "public, max-age=600"})


@router.get("/earn/gummy/life.gif")
def life_gif(db: DbSession) -> Response:
    """GUMMY as he looks right now in the Telegram game (animated pixel art). Cached a minute."""
    from app.gummy_game import service as gummy_life

    return Response(gummy_life._gif(gummy_life.life_view(db)["look"]), media_type="image/gif", headers={"Cache-Control": "public, max-age=60"})


# --- pricechat.live/earn/baked: the same things for BAKED (404 while BAKED_LIFE_MODE is off) ------------------------------------------


def _baked_on() -> None:
    from fastapi import HTTPException

    from app.config.settings import get_settings
    from app.gummy_game import service as game

    if game.mode(get_settings()) == "off":
        raise HTTPException(404, "Not available.")


@router.get("/earn/baked")
async def baked(db: DbSession) -> dict[str, Any]:
    """BAKED: live DEX figures, his mood, the game, his caretakers, and where he and GUMMY stand."""
    from app.gummy_game import characters, duo
    from app.gummy_game import service as game
    from app.members import gummy_passport

    with characters.use("baked"):
        _baked_on()
        out = await gummy_market.state(db)
        out["life"] = None
        _, v, _ = game.load(db)
        if (v.get("msg") or {}).get("id"):  # he's awake (launched)
            out["life"] = game.life_view(db)
            out["caretakers"] = gummy_passport.caretaker_stats(db)
            out["duo"] = duo.view(db)
        db.rollback()  # a read: nothing is stored
    return out


@router.get("/earn/baked/card.png")
def baked_card(db: DbSession) -> Response:
    from app.gummy_game import abilities, characters
    from app.gummy_game import service as game

    with characters.use("baked"):
        _baked_on()
        _, v, _ = game.load(db)
        png = abilities.card_png(v.get("story") or {}, v["game"])
        db.rollback()
    return Response(png, media_type="image/png", headers={"Cache-Control": "public, max-age=600"})


@router.get("/earn/baked/life.gif")
def baked_gif(db: DbSession) -> Response:
    from app.gummy_game import characters
    from app.gummy_game import service as game

    with characters.use("baked"):
        _baked_on()
        gif = game._gif(game.life_view(db)["look"])
        db.rollback()
    return Response(gif, media_type="image/gif", headers={"Cache-Control": "public, max-age=60"})
