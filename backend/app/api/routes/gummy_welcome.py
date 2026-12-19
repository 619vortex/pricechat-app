"""GUMMY Welcome API (app/members/gummy_welcome.py).

Member routes under /api/members/... (public prefix; the member is whoever the pc_session cookie says). In preview mode only a
browser that also holds the admin cookie sees the reward. /api/members/gw/go is the tracked Telegram link (counts the click, 302
to Passport registration). Admin routes under /api/gummy-welcome-admin (behind the owner login). Nothing here sends tokens."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Cookie, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import Field

from app.api.deps import DbSession, Runtime
from app.api.routes.members import SessionToken, _current, _require
from app.api.schemas import StrictInput
from app.members import gummy_welcome as gw
from app.members.rewards import RewardError
from app.security import admin_auth

router = APIRouter(tags=["gummy-welcome"])
AdminToken = Annotated[str | None, Cookie(alias=admin_auth.COOKIE)]
ACTOR = "dashboard"


def _fail(e: RewardError) -> HTTPException:
    return HTTPException(e.status, str(e))


def _admin_view(db: Any, token: str | None) -> bool:
    return bool(token) and admin_auth.current(db, token) is not None


def _guard(runtime: Runtime, db: Any, token: str | None) -> bool:
    admin = _admin_view(db, token)
    if not gw.visible(runtime.settings, admin):
        raise HTTPException(404, "This reward isn't available.")
    return admin


# --- member -----------------------------------------------------------------------------------------------------------------


@router.get("/members/gummy-welcome")
def member_status(db: DbSession, runtime: Runtime, pc_session: SessionToken = None, pc_admin: AdminToken = None) -> dict[str, Any]:
    out = gw.status(db, runtime.settings, _current(db, pc_session), _admin_view(db, pc_admin))
    db.commit()
    return out


class WalletAddress(StrictInput):
    address: str = Field(..., min_length=32, max_length=64)


@router.post("/members/gummy-welcome/wallet/challenge")
def wallet_challenge(payload: WalletAddress, db: DbSession, runtime: Runtime, pc_session: SessionToken = None,
                     pc_admin: AdminToken = None) -> dict[str, Any]:
    _guard(runtime, db, pc_admin)
    member = _require(db, pc_session)
    try:
        ch = gw.wallet_challenge(db, member, payload.address)
    except RewardError as e:
        raise _fail(e) from e
    return {"challenge_id": ch.id, "message": ch.message, "expires_at": ch.expires_at.isoformat()}


class WalletSignature(StrictInput):
    challenge_id: int
    signature: str = Field(..., min_length=80, max_length=120)  # base64 of 64 bytes = 88 characters


@router.post("/members/gummy-welcome/wallet/verify")
def wallet_verify(payload: WalletSignature, db: DbSession, runtime: Runtime, pc_session: SessionToken = None,
                  pc_admin: AdminToken = None) -> dict[str, Any]:
    admin = _guard(runtime, db, pc_admin)
    member = _require(db, pc_session)
    try:
        gw.wallet_verify(db, member, payload.challenge_id, payload.signature)
    except RewardError as e:
        raise _fail(e) from e
    return gw.status(db, runtime.settings, member, admin)


@router.post("/members/gummy-welcome/claim")
def claim(db: DbSession, runtime: Runtime, pc_session: SessionToken = None, pc_admin: AdminToken = None) -> dict[str, Any]:
    admin = _guard(runtime, db, pc_admin)
    member = _require(db, pc_session)
    try:
        gw.claim(db, runtime.settings, member, admin)
    except RewardError as e:
        raise _fail(e) from e
    return gw.status(db, runtime.settings, member, admin)


@router.get("/members/gw/go")
def go(db: DbSession, src: str = Query("tg", max_length=24), e: int | None = Query(None, ge=1)) -> RedirectResponse:
    """The Telegram invite's button: count the click, then open Passport registration (Telegram sign-in first)."""
    return RedirectResponse(gw.click(db, src, e), status_code=302)


# --- admin ------------------------------------------------------------------------------------------------------------------


@router.get("/gummy-welcome-admin")
def admin_overview(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    return gw.overview(db, runtime.settings)


class ConfigIn(StrictInput):
    amount: int | None = None
    budget: int | None = None
    treasury: str | None = Field(None, max_length=64)
    min_messages: int | None = None
    min_days: int | None = None
    min_age_days: int | None = None
    existing_min_rank: int | None = None
    group_gap_hours: int | None = None
    group_daily_cap: int | None = None
    user_cooldown_days: int | None = None
    user_lifetime_prompts: int | None = None
    dm_cooldown_days: int | None = None
    autodelete_minutes: int | None = None
    attribution_days: int | None = None
    auto_pay: int | None = None
    auto_pay_daily_cap: int | None = None
    hold_flags: str | None = Field(None, max_length=200)


@router.put("/gummy-welcome-admin/config")
def admin_config(payload: ConfigIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    try:
        gw.update_config(db, payload.model_dump(exclude_none=True))
    except RewardError as e:
        raise _fail(e) from e
    return gw.overview(db, runtime.settings)


class Activate(StrictInput):
    confirm: str = Field("", max_length=16)


@router.post("/gummy-welcome-admin/activate")
def admin_activate(payload: Activate, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    try:
        gw.activate(db, runtime.settings, ACTOR, payload.confirm)
    except RewardError as e:
        raise _fail(e) from e
    return gw.overview(db, runtime.settings)


@router.post("/gummy-welcome-admin/deactivate")
def admin_deactivate(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    gw.deactivate(db, ACTOR)
    return gw.overview(db, runtime.settings)


@router.post("/gummy-welcome-admin/treasury/check")
def admin_treasury(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    gw.check_treasury(db)
    return gw.overview(db, runtime.settings)


@router.post("/gummy-welcome-admin/wallet")
def admin_wallet(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """Create the campaign wallet on the server (its key never leaves it). The owner deposits GUMMY + a little SOL to its address."""
    try:
        gw.create_wallet(db, ACTOR)
    except RewardError as e:
        raise _fail(e) from e
    return gw.overview(db, runtime.settings)


class SendIn(StrictInput):
    to: str = Field(..., min_length=32, max_length=64)
    amount: float = 1.0
    confirm: str = Field("", max_length=16)


@router.post("/gummy-welcome-admin/test-payout")
def admin_test_payout(payload: SendIn, db: DbSession) -> dict[str, Any]:
    try:
        return gw.test_payout(db, payload.to, payload.amount, payload.confirm)
    except RewardError as e:
        raise _fail(e) from e


class SweepIn(StrictInput):
    to: str = Field(..., min_length=32, max_length=64)
    confirm: str = Field("", max_length=16)


@router.post("/gummy-welcome-admin/sweep")
def admin_sweep(payload: SweepIn, db: DbSession) -> dict[str, Any]:
    try:
        return gw.sweep(db, payload.to, payload.confirm)
    except RewardError as e:
        raise _fail(e) from e


# --- GUMMY Life Support (app/gummy_game): the Passport side and the admin's repost ------------------------------------------------


@router.get("/members/gummy-life")
def member_gummy_life(db: DbSession, pc_session: SessionToken = None) -> dict[str, Any]:
    """The signed-in member's caretaker record (achievements, title, level) when their linked Telegram account has played."""
    from app.gummy_game import service as gummy_life

    member = _require(db, pc_session)
    return {"caretaker": gummy_life.member_view(db, member.id)}


@router.get("/members/gummy-passport")
def member_gummy_passport(db: DbSession, runtime: Runtime, pc_session: SessionToken = None, pc_admin: AdminToken = None) -> dict[str, Any]:
    """The signed-in member's GUMMY section on the Passport (app/members/gummy_passport.py): caretaker record, GUMMY badges, today's
    game XP, GUMMY's profile link, the welcome card when it's on. {"visible": false} while GUMMY_PASSPORT_MODE hides it."""
    from app.members import gummy_passport

    member = _current(db, pc_session)
    if member is None:
        return {"visible": False}
    return gummy_passport.member_panel(db, runtime.settings, member, _admin_view(db, pc_admin))


@router.get("/members/baked-passport")
def member_baked_passport(db: DbSession, runtime: Runtime, pc_session: SessionToken = None, pc_admin: AdminToken = None) -> dict[str, Any]:
    """The same section for BAKED ({"visible": false} while BAKED_PASSPORT_MODE hides it)."""
    from app.gummy_game import characters
    from app.members import gummy_passport

    member = _current(db, pc_session)
    if member is None:
        return {"visible": False}
    with characters.use("baked"):
        return gummy_passport.member_panel(db, runtime.settings, member, _admin_view(db, pc_admin))


@router.post("/members/game-rewards/{who}/withdraw")
def game_rewards_withdraw(who: Literal["gummy", "baked"], db: DbSession, runtime: Runtime, pc_session: SessionToken = None) -> dict[str, Any]:
    """The member asks for their whole daily-goals balance (app/gummy_game/goals.py): sent to their verified wallet in the next daily batch."""
    from app.gummy_game import characters, goals

    member = _require(db, pc_session)
    with characters.use(who):
        ok, text = goals.request_withdraw(db, runtime.settings, member)
        if not ok:
            raise HTTPException(409, text)
        return {"message": text, "rewards": goals.member_view(db, runtime.settings, member)}


@router.get("/gummy-passport-admin/status")
def gummy_passport_status(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """GUMMY on the Passport: mode, his official account, game XP paid so far, caretaker numbers."""
    from app.members import gummy_passport

    return gummy_passport.admin_status(db, runtime.settings)


@router.post("/gummy-passport-admin/ensure")
def gummy_passport_ensure(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """Create GUMMY's official account, the XP rule, the badges and the missions now (idempotent). 409 while the mode is off."""
    from app.members import gummy_passport

    if gummy_passport.mode(runtime.settings) == "off":
        raise HTTPException(409, "GUMMY_PASSPORT_MODE is off.")
    gummy_passport.ensure(db, runtime.settings)
    db.commit()
    return gummy_passport.admin_status(db, runtime.settings)


@router.post("/gummy-life-admin/post")
async def gummy_life_post(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """Post the game message again in the community chat (the old one says where it went)."""
    from app.community.reconnect import community_ids
    from app.gummy_game import service as gummy_life
    from app.telegram.service import make_client

    if gummy_life.mode(runtime.settings) != "live":
        raise HTTPException(409, "GUMMY_LIFE_MODE isn't live.")
    chat = community_ids(db)[0]
    if not chat:
        raise HTTPException(409, "No community chat configured.")
    client = make_client(runtime.settings, runtime.telegram.transport)
    try:
        mid = await gummy_life.post(db, client, chat)
    finally:
        await client.aclose()
    return {"chat": chat, "message_id": mid}


@router.get("/gummy-life-admin/stats")
def gummy_life_stats(db: DbSession) -> dict[str, Any]:
    """Real participation in GUMMY Life Support: players, returning players, actions by type, Passport conversions (stored data only)."""
    from app.gummy_game import service as gummy_life

    return gummy_life.stats(db)
