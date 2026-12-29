"""GUMMY Welcome (owner, 2026-12-01): turn Price Chat's Telegram community into Kiwi Passport members with a one-time welcome reward
of 100 real GUMMY tokens (Solana SPL), and give existing Passport members the same one-time claim.

How it works
- The Telegram bot invites people who have NO Passport yet, only in context and rarely (see Prompts), with the owner's card:
  "Your Kiwi is waiting! +100 GUMMY ..." and one button that opens Passport registration (/join?via=telegram&offer=gummy).
- /kiwi and /passport answer anyone who asks: the card for people without a Passport, their reward status for members.
- On pricechat.live/earn a signed-in member sees the reward: what's missing, then "connect a Solana wallet" (they sign a message:
  ed25519, nothing moves), then "Claim". A claim is a reward_claims row (reward_key "gummy_welcome") that an admin approves and
  pays BY HAND from the treasury wallet, recording the transaction signature. Nothing here holds a key or sends tokens.

Gates (in order of strength)
1. GUMMY_WELCOME_MODE (env): off (default, nothing anywhere) | preview (owner/admins only; group prompts are logged as shadow,
   never posted) | live.
2. Distribution: claims stay closed in every mode until an admin ACTIVATES it, which needs a treasury address, a budget, the
   treasury's GUMMY balance read from Solana within the last 24 h and covering budget x amount. Amount, budget and treasury can't
   change while active. Approving a claim re-checks all of this and the budget.

Anti-farming
- One claim per Passport (unique member+reward), one per Solana wallet (unique index), one Passport per Telegram account
  (linked_identities is unique), one wallet per Passport and per wallet (sol_wallets).
- Eligible = an active Passport that is EITHER linked to a Telegram account with real community history (min_messages distinct
  meaningful messages on min_days different days in the authorised Price Chat chats, the first one at least min_age_days old) OR
  an existing member (Passport made before the campaign started) at Kiwi Rank existing_min_rank or above. XP-suspended or banned
  Passports and Telegram accounts with a permanent group-rule strike are not eligible.
- Every claim carries risk flags for the reviewer (new Telegram account, new Passport, wallet verified minutes before, strikes...).

Prompts (no unsolicited DMs, no repetitive group spam)
- Only people who would actually qualify are invited (community history above), who have no Passport, didn't opt out ("Not
  interested", or Kiwi Reconnect's "Don't tag me"), and haven't been invited in user_cooldown_days (max user_lifetime_prompts in
  the group, ever).
- Group: as a reply to that person's own meaningful message or bot command in the community chat, at most one per
  group_gap_hours and group_daily_cap a day, deleted after autodelete_minutes.
- Private chat: only under a reply to a command THEY just sent the bot, at most once per dm_cooldown_days. The bot never starts a
  private conversation.

Tracking: gw_events (prompts, cards, clicks, opt-outs, registrations attributed to a prompt within attribution_days, wallets,
claims, decisions). Normal XP is untouched: nothing here writes to the XP ledger.
"""

from __future__ import annotations

import base64
import io
import logging
import secrets
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.members import solana
from app.members.rewards import RewardError
from app.models.gummy_welcome import GwEvent, GwOptOut, SolWallet, SolWalletChallenge
from app.models.members import LinkedIdentity, Member
from app.models.rewards import RewardClaim

log = logging.getLogger(__name__)

KEY = "gummy_welcome"  # reward_claims.reward_key and the ex_settings key
MINT = "H7bTHGb5Cvo5fGe5jBDNDPUv8KykQnzyZA3qZ8sH7yxw"  # GUMMY (verified via its official links, see app/earn/gummy_market.py)
SITE = "https://pricechat.live"
API = "https://api.pricechat.live"
RPC = "https://api.mainnet-beta.solana.com"
EXPLORER = "https://solscan.io/tx/"
CALLBACK = "gw:"
START = "gw"  # t.me/<bot>?start=gw
BUTTON = "Claim my Passport & 100 GUMMY"
CHALLENGE_TTL = timedelta(minutes=10)
TREASURY_FRESH = timedelta(hours=24)
LIVE_CLAIMS = ("PENDING", "APPROVED", "FULFILLED")

DEFAULTS: dict[str, int | str] = {
    "amount": 100, "budget": 0, "treasury": "",
    "min_messages": 5, "min_days": 2, "min_age_days": 7, "existing_min_rank": 2,
    "group_gap_hours": 4, "group_daily_cap": 3, "user_cooldown_days": 30, "user_lifetime_prompts": 2, "dm_cooldown_days": 7,
    "autodelete_minutes": 10, "attribution_days": 14,
    # automatic payouts from the campaign wallet (owner, 2026-12-02: "I'll deposit GUMMY to this wallet and it will auto distribute")
    "auto_pay": 1, "auto_pay_daily_cap": 50, "hold_flags": "telegram_new,strikes",
}
BOUNDS: dict[str, tuple[int, int]] = {
    "amount": (1, 100_000), "budget": (0, 100_000), "min_messages": (1, 500), "min_days": (1, 90), "min_age_days": (0, 365),
    "existing_min_rank": (1, 12), "group_gap_hours": (1, 168), "group_daily_cap": (0, 24), "user_cooldown_days": (1, 365),
    "user_lifetime_prompts": (0, 10), "dm_cooldown_days": (1, 365), "autodelete_minutes": (0, 2880), "attribution_days": (1, 90),
    "auto_pay": (0, 1), "auto_pay_daily_cap": (0, 1000),
}
FLAGS = ("no_telegram", "telegram_new", "few_messages", "passport_new", "wallet_just_verified", "strikes")
LOCKED_WHILE_ACTIVE = ("amount", "budget", "treasury")


# --- settings -------------------------------------------------------------------------------------------------------------------


def mode(settings: Any = None) -> str:
    if settings is None:
        from app.config.settings import get_settings

        settings = get_settings()
    return str(getattr(settings, "gummy_welcome_mode", "off") or "off")


def _row(db: Session) -> Any:
    from app.models.exchange import ExSetting

    st = db.get(ExSetting, KEY)
    if st is None:
        st = ExSetting(key=KEY, value={"config": dict(DEFAULTS), "state": {"started_at": utcnow().isoformat()}}, updated_at=utcnow())
        db.add(st)
        db.flush()
    return st


def config(db: Session) -> dict[str, Any]:
    return {**DEFAULTS, **((_row(db).value or {}).get("config") or {})}


def state(db: Session) -> dict[str, Any]:
    return dict((_row(db).value or {}).get("state") or {})


def _save(db: Session, cfg: dict[str, Any] | None = None, st: dict[str, Any] | None = None) -> None:
    row = _row(db)
    v = dict(row.value or {})
    if cfg is not None:
        v["config"] = cfg
    if st is not None:
        v["state"] = st
    row.value, row.updated_at = v, utcnow()  # a new dict: JSON columns only save on reassignment
    db.flush()


def _aware(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def _iso(t: datetime | None) -> str | None:
    return _aware(t).isoformat() if t else None


def started_at(db: Session) -> datetime:
    """When the campaign was first set up: Passports made before it are "existing members"."""
    raw = state(db).get("started_at")
    try:
        return _aware(datetime.fromisoformat(raw)) if raw else utcnow()  # type: ignore[return-value]
    except ValueError:
        return utcnow()


def activated(db: Session) -> bool:
    return bool(state(db).get("activated"))


def event(db: Session, kind: str, tg_user_id: int | None = None, member_id: int | None = None, chat_id: int | None = None,
          source: str = "", **details: Any) -> GwEvent:
    e = GwEvent(at=utcnow(), kind=kind, tg_user_id=tg_user_id, member_id=member_id, chat_id=chat_id, source=source[:24], details=details)
    db.add(e)
    db.flush()
    return e


# --- who is who -----------------------------------------------------------------------------------------------------------------


def telegram_of(db: Session, member: Member) -> LinkedIdentity | None:
    return db.scalar(select(LinkedIdentity).where(LinkedIdentity.member_id == member.id, LinkedIdentity.platform == "telegram",
                                                  LinkedIdentity.status == "active"))


def member_of_tg(db: Session, tg_user_id: int) -> Member | None:
    li = db.scalar(select(LinkedIdentity).where(LinkedIdentity.platform == "telegram", LinkedIdentity.platform_user_id == str(tg_user_id)))
    return db.get(Member, li.member_id) if li else None


def is_owner_tg(db: Session, tg_user_id: int) -> bool:
    from app.alerts import owner_chat

    return (owner_chat(db) or "") == str(tg_user_id)


def community_history(db: Session, tg_user_id: int) -> dict[str, Any]:
    """The Telegram account's own messages in authorised Price Chat chats: distinct meaningful ones, on how many UTC days, and
    the first message's time. Same "meaningful" as XP (members.verified.meaningful): 15+ characters, own words, no commands."""
    from app.members.verified import _norm, meaningful
    from app.models.telegram import TelegramMessage, TelegramSource

    rows = db.execute(select(TelegramMessage.text, TelegramMessage.sent_at, TelegramMessage.forward_from)
                      .join(TelegramSource, TelegramSource.id == TelegramMessage.source_id)
                      .where(TelegramSource.enabled.is_(True), TelegramMessage.author_id == int(tg_user_id), TelegramMessage.author_is_bot.is_(False))
                      .order_by(TelegramMessage.sent_at).limit(5000)).all()
    seen: set[str] = set()
    days: set[str] = set()
    for text, at, fwd in rows:
        t = _norm(text or "")
        if meaningful(text or "", fwd) and t not in seen:
            seen.add(t)
            days.add(_aware(at).date().isoformat())  # type: ignore[union-attr]
    return {"messages": len(seen), "days": len(days), "first_at": _aware(rows[0][1]) if rows else None}


def _strikes(db: Session, tg_user_id: int) -> tuple[int, bool]:
    from app.models.telegram import TgStrike

    rows = db.scalars(select(TgStrike).where(TgStrike.user_id == int(tg_user_id))).all()
    return len(rows), any(r.permanent for r in rows)


def qualifies(db: Session, cfg: dict[str, Any], tg_user_id: int, now: datetime) -> tuple[bool, dict[str, Any]]:
    """Telegram community history good enough for the reward (used for prompts and for eligibility)."""
    h = community_history(db, tg_user_id)
    old_enough = h["first_at"] is not None and h["first_at"] <= now - timedelta(days=int(cfg["min_age_days"]))
    ok = h["messages"] >= int(cfg["min_messages"]) and h["days"] >= int(cfg["min_days"]) and old_enough
    _, permanent = _strikes(db, tg_user_id)
    return ok and not permanent, {**h, "old_enough": old_enough, "banned": permanent}


def eligibility(db: Session, member: Member, now: datetime | None = None) -> dict[str, Any]:
    from app.members.rewards import current_level

    now = now or utcnow()
    cfg = config(db)
    reasons: list[str] = []
    tg = telegram_of(db, member)
    existing = (_aware(member.created_at) or now) < started_at(db)
    level = current_level(db, member)
    progress: dict[str, Any] = {"messages": 0, "messages_needed": int(cfg["min_messages"]), "days": 0, "days_needed": int(cfg["min_days"]),
                                "linked_telegram": tg is not None}
    from app.members.gummy_passport import is_official

    if is_official(db, member):  # GUMMY himself: an official character never takes a reward meant for people
        return {"ok": False, "path": None, "reasons": ["Official characters can't claim rewards."], "progress": progress, "existing": existing,
                "history": None}
    if member.status != "active":
        return {"ok": False, "path": None, "reasons": ["This Passport is suspended."], "progress": progress, "existing": existing, "history": None}
    if member.xp_suspended:
        return {"ok": False, "path": None, "reasons": ["XP is suspended on this Passport, so it can't claim rewards."], "progress": progress,
                "existing": existing, "history": None}
    history = None
    if tg is not None:
        ok_tg, history = qualifies(db, cfg, int(tg.platform_user_id), now)
        progress.update(messages=history["messages"], days=history["days"])
        if ok_tg:
            return {"ok": True, "path": "telegram", "reasons": [], "progress": progress, "existing": existing, "history": history}
        if history["banned"]:
            return {"ok": False, "path": None, "reasons": ["This Telegram account broke the group rules, so it can't claim this reward."],
                    "progress": progress, "existing": existing, "history": history}
    if existing and level >= int(cfg["existing_min_rank"]):
        return {"ok": True, "path": "existing", "reasons": [], "progress": progress, "existing": existing, "history": history}
    if tg is None:
        reasons.append("Link your Telegram on your Passport: the welcome reward is for members of the Price Chat community.")
    else:
        need_m, need_d = int(cfg["min_messages"]), int(cfg["min_days"])
        if history["messages"] < need_m or history["days"] < need_d:
            reasons.append(f"Take part in the Price Chat group: {min(history['messages'], need_m)} of {need_m} messages "
                           f"on {min(history['days'], need_d)} of {need_d} different days so far.")
        if not history["old_enough"]:
            reasons.append(f"Your first message in the group needs to be at least {cfg['min_age_days']} days old.")
    return {"ok": False, "path": None, "reasons": reasons, "progress": progress, "existing": existing, "history": history}


# --- wallet ---------------------------------------------------------------------------------------------------------------------


def wallet_of(db: Session, member: Member) -> SolWallet | None:
    return db.scalar(select(SolWallet).where(SolWallet.member_id == member.id))


def claim_of(db: Session, member: Member) -> RewardClaim | None:
    return db.scalar(select(RewardClaim).where(RewardClaim.member_id == member.id, RewardClaim.reward_key == KEY))


def wallet_challenge(db: Session, member: Member, address: str) -> SolWalletChallenge:
    address = (address or "").strip()
    if not solana.is_address(address):
        raise RewardError("That isn't a Solana wallet address.")
    if claim_of(db, member) is not None:
        raise RewardError("Your claim is already in, so its wallet can't change.", 409)
    other = db.scalar(select(SolWallet).where(SolWallet.address == address, SolWallet.member_id != member.id))
    if other is not None:
        raise RewardError("This wallet is already linked to another Passport.", 409)
    now = utcnow()
    msg = (f"Price Chat Passport\nI own this Solana wallet and link it to my Passport for the GUMMY welcome reward.\n\n"
           f"Passport: @{member.username}\nWallet: {address}\nNonce: {secrets.token_hex(12)}\nIssued: {now:%Y-%m-%d %H:%M} UTC\n\n"
           "Signing is free and moves no funds.")
    ch = SolWalletChallenge(member_id=member.id, address=address, message=msg, expires_at=now + CHALLENGE_TTL)
    db.add(ch)
    db.commit()
    return ch


def wallet_verify(db: Session, member: Member, challenge_id: int, signature_b64: str) -> SolWallet:
    ch = db.get(SolWalletChallenge, challenge_id)
    now = utcnow()
    if ch is None or ch.member_id != member.id or ch.used_at is not None or (_aware(ch.expires_at) or now) < now:
        raise RewardError("This wallet check expired. Please try again.", 409)
    try:
        sig = base64.b64decode(signature_b64, validate=True)
    except (ValueError, TypeError):
        raise RewardError("The wallet's signature couldn't be read.") from None
    if not solana.verify(ch.address, ch.message, sig):
        raise RewardError("The signature doesn't match this wallet. Sign with the wallet you entered.")
    if claim_of(db, member) is not None:
        raise RewardError("Your claim is already in, so its wallet can't change.", 409)
    ch.used_at = now
    w = wallet_of(db, member)
    if w is None:
        w = SolWallet(member_id=member.id, address=ch.address, verified_at=now)
        db.add(w)
    else:
        w.address, w.verified_at = ch.address, now
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise RewardError("This wallet is already linked to another Passport.", 409) from None
    event(db, "wallet", member_id=member.id, source="earn")
    db.commit()
    return w


# --- the member's view ----------------------------------------------------------------------------------------------------------


def visible(settings: Any, admin_view: bool) -> bool:
    m = mode(settings)
    return m == "live" or (m == "preview" and admin_view)


def claims_open(db: Session, settings: Any, admin_view: bool) -> bool:
    return visible(settings, admin_view) and activated(db)


def _claim_out(c: RewardClaim | None) -> dict[str, Any] | None:
    if c is None:
        return None
    tx = c.fulfillment_ref if c.status == "FULFILLED" else None
    return {"id": c.public_id, "status": c.status, "created_at": _iso(c.created_at), "tx": tx, "explorer": EXPLORER + tx if tx else None}


CLAIM_STATE = {"PENDING": "pending", "APPROVED": "approved", "FULFILLED": "sent", "REJECTED": "rejected"}


def status(db: Session, settings: Any, member: Member | None, admin_view: bool = False) -> dict[str, Any]:
    cfg = config(db)
    out: dict[str, Any] = {"visible": visible(settings, admin_view), "mode": mode(settings), "amount": int(cfg["amount"]), "token": "GUMMY",
                           "mint": MINT, "claims_open": claims_open(db, settings, admin_view), "state": "sign_in", "reasons": [],
                           "progress": None, "wallet": None, "claim": None, "existing_member": False}
    if member is None:
        return out
    el = eligibility(db, member)
    w, c = wallet_of(db, member), claim_of(db, member)
    out.update(reasons=el["reasons"], progress=el["progress"], existing_member=el["existing"], claim=_claim_out(c),
               wallet={"address": w.address, "verified_at": _iso(w.verified_at)} if w else None)
    if c is not None:
        out["state"] = CLAIM_STATE.get(c.status, "pending")
    elif not el["ok"]:
        out["state"] = "ineligible"
    elif w is None:
        out["state"] = "need_wallet"
    else:
        out["state"] = "ready" if out["claims_open"] else "reserved"
    return out


def _flags(db: Session, member: Member, el: dict[str, Any], w: SolWallet, now: datetime) -> list[str]:
    flags: list[str] = []
    h = el.get("history")
    if el["path"] == "existing" and h is None:
        flags.append("no_telegram")
    if h and h.get("first_at") and h["first_at"] > now - timedelta(days=30):
        flags.append("telegram_new")
    if h and h["messages"] < 2 * int(config(db)["min_messages"]):
        flags.append("few_messages")
    if (_aware(member.created_at) or now) > now - timedelta(days=2):
        flags.append("passport_new")
    if (_aware(w.verified_at) or now) > now - timedelta(minutes=10):
        flags.append("wallet_just_verified")
    tg = telegram_of(db, member)
    if tg is not None and _strikes(db, int(tg.platform_user_id))[0]:
        flags.append("strikes")
    return flags


def claim(db: Session, settings: Any, member: Member, admin_view: bool = False) -> RewardClaim:
    from app.members.rewards import _new_claim, audit

    from app.members.gummy_passport import is_official

    if not visible(settings, admin_view) or is_official(db, member):
        raise RewardError("This reward isn't available.", 404)
    if not activated(db):
        raise RewardError("Your 100 GUMMY is reserved. Claims open soon.", 409)
    if claim_of(db, member) is not None:
        raise RewardError("You've already claimed your welcome GUMMY.", 409)
    el = eligibility(db, member)
    if not el["ok"]:
        raise RewardError(" ".join(el["reasons"]) or "This Passport isn't eligible.", 403)
    w = wallet_of(db, member)
    if w is None:
        raise RewardError("Connect and verify your Solana wallet first.", 409)
    if db.scalar(select(RewardClaim.id).where(RewardClaim.reward_key == KEY, RewardClaim.wallet == w.address)) is not None:
        raise RewardError("This wallet has already claimed.", 409)
    cfg = config(db)
    used = db.scalar(select(func.count()).select_from(RewardClaim).where(RewardClaim.reward_key == KEY, RewardClaim.status.in_(LIVE_CLAIMS))) or 0
    if used >= int(cfg["budget"]):
        raise RewardError("All welcome rewards for this round are taken. Keep an eye on the group for the next one.", 409)
    now = utcnow()
    flags = _flags(db, member, el, w, now)
    c = _new_claim(db, member, KEY, wallet=w.address)
    audit(db, f"member:{member.id}", "gummy_welcome_flags", member.id, c, flags=flags, path=el["path"])
    event(db, "claim", member_id=member.id, source=el["path"] or "", claim=c.public_id, existing=el["existing"], flags=flags)
    db.commit()
    return c


def check_decision(db: Session, member: Member, c: RewardClaim, to: str, reference: str | None) -> None:
    """Called by rewards.decide before a GUMMY welcome claim changes status. Raises RewardError."""
    if to == "APPROVED":
        if not activated(db):
            raise RewardError("Activate GUMMY welcome distribution (treasury, budget) before approving claims.", 409)
        cfg = config(db)
        used = db.scalar(select(func.count()).select_from(RewardClaim).where(
            RewardClaim.reward_key == KEY, RewardClaim.status.in_(("APPROVED", "FULFILLED")))) or 0
        if used >= int(cfg["budget"]):
            raise RewardError(f"The funded budget ({cfg['budget']} rewards) is used up. Raise it first.", 409)
        if not eligibility(db, member)["ok"]:
            raise RewardError("The member no longer meets the rules for this reward.", 409)
        w = wallet_of(db, member)
        if w is None or w.address != c.wallet:
            raise RewardError("The member's verified wallet changed since the claim. Reject it and let them claim again.", 409)
    if to == "FULFILLED" and not solana.is_tx_signature((reference or "").strip()):
        raise RewardError("Add the Solana transaction signature of the transfer (87-88 characters).")


# --- the Telegram side ----------------------------------------------------------------------------------------------------------


def card_text(amount: int) -> str:
    """The owner's exact wording (Telegram HTML)."""
    return ("🎁 <b>Your Passport is waiting!</b>\n\n"
            f"🟢 <b>+{amount} GUMMY</b>\n\n"
            "You've been part of Price Chat, but you haven't claimed your Passport yet.\n\n"
            f"Create your free Price Chat Passport and claim {amount} real GUMMY tokens.")


def button_text(amount: int) -> str:
    return BUTTON.replace("100", str(amount))


def join_url(src: str, ref: int | None = None) -> str:
    """A tracked link: counts the click (gw_events), then opens Passport registration with Telegram first."""
    return f"{API}/api/members/gw/go?src={src}" + (f"&e={ref}" if ref else "")


def landing_url(src: str) -> str:
    return f"{SITE}/join?via=telegram&offer=gummy&src={src}"


def buttons(amount: int, url: str, optout_for: int | None = None) -> list[list[dict[str, str]]]:
    rows = [[{"text": button_text(amount), "url": url}]]
    if optout_for is not None:
        rows.append([{"text": "Not interested", "callback_data": f"{CALLBACK}no:{optout_for}"}])
    return rows


ASSETS = Path(__file__).resolve().parents[1] / "newsdesk" / "assets"


@lru_cache(maxsize=4)
def card_png(amount: int) -> bytes:
    """The campaign picture: the original Kiwi mascot on clean Price Chat green, "+100 GUMMY". 1200 x 630, drawn at 2x."""
    from PIL import Image, ImageDraw, ImageFont

    s = 2
    w, h = 1200 * s, 630 * s
    img = Image.new("RGB", (w, h), (236, 252, 244))
    d = ImageDraw.Draw(img)
    for i in range(h):  # soft top-to-bottom mint gradient
        k = i / h
        d.line([(0, i), (w, i)], fill=(int(236 - 26 * k), int(252 - 12 * k), int(244 - 20 * k)))
    d.ellipse([w * 0.03, h * 0.12, w * 0.47, h * 1.02], fill=(198, 244, 222))  # a light disc behind the Kiwi
    kiwi = Image.open(ASSETS / "kiwi.webp").convert("RGBA")
    kw = int(w * 0.38)
    kiwi = kiwi.resize((kw, int(kiwi.height * kw / kiwi.width)), Image.LANCZOS)
    img.paste(kiwi, (int(w * 0.06), int(h * 0.62 - kiwi.height / 2)), kiwi)

    def f(size: int) -> Any:
        return ImageFont.load_default(size=size * s)

    x = w * 0.52
    ink, green, dark = (14, 30, 22), (0, 168, 104), (0, 120, 74)
    d.text((x, h * 0.16), "Price Chat Passport", fill=dark, font=f(30))
    d.text((x, h * 0.25), "Your Passport", fill=ink, font=f(76))
    d.text((x, h * 0.39), "is waiting!", fill=ink, font=f(76))
    pill = f"+{amount} GUMMY"
    pw = d.textlength(pill, font=f(54)) + 64 * s
    d.rounded_rectangle([x, h * 0.58, x + pw, h * 0.58 + 92 * s], radius=46 * s, fill=green)
    d.text((x + 32 * s, h * 0.58 + 46 * s), pill, fill=(255, 255, 255), font=f(54), anchor="lm")
    d.text((x, h * 0.80), "Free to create · pricechat.live", fill=dark, font=f(28))
    out = img.resize((1200, 630), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def opted_out(db: Session, tg_user_id: int) -> bool:
    from app.models.reconnect import KrOptOut

    if db.scalar(select(GwOptOut.id).where(GwOptOut.tg_user_id == int(tg_user_id))) is not None:
        return True
    kr = db.scalar(select(KrOptOut).where(KrOptOut.user_id == int(tg_user_id)))
    return bool(kr and kr.active)  # "Don't tag me" for Kiwi Reconnect is respected here too


PROMPT_KINDS = ("prompt_group", "prompt_dm", "prompt_shadow")


def _last(db: Session, kinds: tuple[str, ...], tg_user_id: int | None = None, chat_id: int | None = None) -> datetime | None:
    q = select(func.max(GwEvent.at)).where(GwEvent.kind.in_(kinds))
    if tg_user_id is not None:
        q = q.where(GwEvent.tg_user_id == int(tg_user_id))
    if chat_id is not None:
        q = q.where(GwEvent.chat_id == int(chat_id))
    return _aware(db.scalar(q))


def _kinds(settings: Any) -> tuple[str, ...]:
    """Which past prompts count for the limits: in preview the shadow ones (so preview numbers show what live would send)."""
    return ("prompt_shadow",) if mode(settings) == "preview" else ("prompt_group", "prompt_dm")


def may_prompt(db: Session, settings: Any, tg_user_id: int, where: str, chat_id: int | None, now: datetime) -> str | None:
    """None when an invite may go out; else why not (for tests and logs). `where`: group | dm."""
    if mode(settings) == "off":
        return "off"
    cfg = config(db)
    kinds = _kinds(settings)
    if where == "group":
        if int(cfg["group_daily_cap"]) <= 0:
            return "group prompts off"
        last_chat = _last(db, kinds, chat_id=chat_id)
        if last_chat and now - last_chat < timedelta(hours=int(cfg["group_gap_hours"])):
            return "group gap"
        today = db.scalar(select(func.count()).select_from(GwEvent).where(GwEvent.kind.in_(kinds), GwEvent.chat_id == int(chat_id or 0),
                                                                         GwEvent.at >= now - timedelta(hours=24))) or 0
        if today >= int(cfg["group_daily_cap"]):
            return "group daily cap"
    if member_of_tg(db, tg_user_id) is not None:
        return "has passport"
    if opted_out(db, tg_user_id):
        return "opted out"
    last_user = _last(db, (*kinds, "card"), tg_user_id=tg_user_id)  # seeing the card (/kiwi, start link) counts as being invited
    if where == "group":
        lifetime = db.scalar(select(func.count()).select_from(GwEvent).where(
            GwEvent.kind.in_(tuple(k for k in kinds if k != "prompt_dm")), GwEvent.tg_user_id == int(tg_user_id))) or 0
        if lifetime >= int(cfg["user_lifetime_prompts"]):
            return "lifetime cap"
        if last_user and now - last_user < timedelta(days=int(cfg["user_cooldown_days"])):
            return "user cooldown"
    else:
        last_dm = _last(db, (*(k for k in kinds if k != "prompt_group"), "card"), tg_user_id=tg_user_id)
        if last_dm and now - last_dm < timedelta(days=int(cfg["dm_cooldown_days"])):
            return "dm cooldown"
    ok, _ = qualifies(db, cfg, tg_user_id, now)
    if not ok:
        return "not a community member yet"
    return None


def _schedule_delete(db: Session, chat_id: int, message_id: int | None, minutes: int) -> None:
    if not message_id or minutes <= 0:
        return
    from app.models.tradingos import TsAutoDelete

    db.add(TsAutoDelete(chat_id=int(chat_id), message_id=int(message_id), delete_at=utcnow() + timedelta(minutes=minutes)))


async def _send_card(client: Any, chat_id: int, amount: int, url: str, reply_to: int | None, optout_for: int | None) -> dict[str, Any]:
    from app.tradingos import autodelete

    with autodelete.keep():  # our own clean-up time (autodelete_minutes), not the main chat's default
        return await client.send_photo(chat_id, card_png(amount), card_text(amount), buttons(amount, url, optout_for), reply_to=reply_to, html=True)


async def maybe_prompt(db: Session, client: Any, settings: Any, chat_id: int, tg_user_id: int, where: str, reply_to: int | None,
                       trigger: str, now: datetime | None = None) -> str | None:
    """After a meaningful interaction: invite this person if every rule allows it. `where` group (reply in the group) or dm (they
    just used the bot privately). Returns the event kind written, or None. Never raises."""
    now = now or utcnow()
    try:
        why = may_prompt(db, settings, tg_user_id, where, chat_id if where == "group" else None, now)
        if why is not None:
            return None
        cfg = config(db)
        amount = int(cfg["amount"])
        if mode(settings) == "preview":  # logged only: what live would have sent
            event(db, "prompt_shadow", tg_user_id=tg_user_id, chat_id=chat_id if where == "group" else None, source=where, trigger=trigger)
            db.commit()
            return "prompt_shadow"
        kind = "prompt_group" if where == "group" else "prompt_dm"
        e = event(db, kind, tg_user_id=tg_user_id, chat_id=chat_id if where == "group" else None, source=where, trigger=trigger)
        db.commit()
        sent = await _send_card(client, chat_id, amount, join_url(where, e.id), reply_to, tg_user_id if where == "group" else None)
        mid = (sent or {}).get("message_id") if isinstance(sent, dict) else None
        e.details = {**(e.details or {}), "message_id": mid}
        if where == "group":
            _schedule_delete(db, chat_id, mid, int(cfg["autodelete_minutes"]))
        db.commit()
        return kind
    except Exception as exc:  # noqa: BLE001 - an invite never breaks the bot
        db.rollback()
        log.warning("GUMMY welcome prompt not sent (%s)", type(exc).__name__)
        return None


async def on_group_message(db: Session, client: Any, settings: Any, chat_id: int, tg_user_id: int, message_id: int, text: str) -> str | None:
    """A message in a group: only a meaningful one in the community chat can lead to an invite."""
    if mode(settings) == "off" or not tg_user_id:
        return None
    from app.community.reconnect import community_ids
    from app.members.verified import meaningful

    if not meaningful(text or ""):
        return None
    _, chats = community_ids(db)
    if int(chat_id) not in chats:
        return None
    return await maybe_prompt(db, client, settings, chat_id, tg_user_id, "group", message_id, "message")


async def after_command(db: Session, client: Any, settings: Any, chat_id: int, tg_user_id: int, group: bool, reply_to: int | None,
                        cmd: str) -> str | None:
    """After the bot answered someone's command: in a private chat that's the only time a private invite can go out."""
    if mode(settings) == "off" or not tg_user_id or cmd in ("/kiwi", "/passport", "/start", "/help"):
        return None
    if group:
        from app.community.reconnect import community_ids

        if int(chat_id) not in community_ids(db)[1]:
            return None
    return await maybe_prompt(db, client, settings, chat_id, tg_user_id, "group" if group else "dm", reply_to, f"command {cmd}")


def kiwi_reply(db: Session, settings: Any, tg_user_id: int, source: str) -> tuple[str, list[list[dict[str, str]]] | None, bytes | None]:
    """/kiwi, /passport and t.me/<bot>?start=gw: (text, buttons, picture or None). The person asked, so no cooldown applies."""
    from app.members.rewards import current_level
    from app.members.xp import rank_for

    shown = visible(settings, is_owner_tg(db, tg_user_id))
    cfg = config(db)
    amount = int(cfg["amount"])
    member = member_of_tg(db, tg_user_id)
    if member is None:
        if not shown:
            return ("🪪 <b>Price Chat Passport</b>\nYour free Price Chat profile: rank, XP and rewards for taking part.",
                    [[{"text": "Create my Price Chat Passport", "url": f"{SITE}/join?via=telegram"}]], None)
        e = event(db, "card", tg_user_id=tg_user_id, source=source)
        db.commit()
        return card_text(amount), buttons(amount, join_url(source, e.id)), card_png(amount)
    rank = rank_for(db, member.rank_score)
    head = f"🪪 <b>@{member.username}</b> · Price Chat Rank {current_level(db, member)} {rank.name} · {member.xp_total:,} XP"
    btn = [[{"text": "Open my Passport", "url": f"{SITE}/passport"}]]
    if not shown:
        return head, btn, None
    st = status(db, settings, member, admin_view=True)
    line = {
        "ineligible": "Not available yet: " + (st["reasons"][0] if st["reasons"] else "see Earn."),
        "need_wallet": f"Your {amount} GUMMY welcome reward is waiting. Connect a Solana wallet on Earn to claim it.",
        "reserved": f"Your {amount} GUMMY is reserved. Claims open soon.",
        "ready": f"Your {amount} GUMMY is ready to claim on Earn.",
        "pending": "Your claim is in. The team reviews it soon.",
        "approved": "Your claim is approved. The GUMMY goes out soon.",
        "sent": f"Your {amount} GUMMY was sent. Thank you for being here!",
        "rejected": "Your welcome claim wasn't approved.",
    }.get(st["state"], "")
    event(db, "card", tg_user_id=tg_user_id, member_id=member.id, source=source, state=st["state"])
    db.commit()
    return f"{head}\n\n🟢 <b>+{amount} GUMMY</b> · {line}", [[{"text": "Open Earn", "url": f"{SITE}/earn#gummy-welcome"}]], None


async def send_kiwi(db: Session, client: Any, settings: Any, chat_id: int, tg_user_id: int, source: str, reply_to: int | None = None) -> None:
    text, btns, png = kiwi_reply(db, settings, tg_user_id, source)
    raw = getattr(client, "_c", client)  # no channel / referral footer under the card
    if png is not None:
        await raw.send_photo(chat_id, png, text, btns, reply_to=reply_to, html=True)
    else:
        await raw.send_message(chat_id, text, btns, html=True, reply_to=reply_to)


async def handle_callback(db: Session, client: Any, cq: dict[str, Any]) -> None:
    """"Not interested" under a group invite: only the invited person can press it; they are never invited again."""
    data = str(cq.get("data") or "")
    who = int(((cq.get("from") or {}).get("id")) or 0)
    try:
        target = int(data.rsplit(":", 1)[1])
    except (IndexError, ValueError):
        target = -1
    if who != target:
        await client.answer_callback(cq.get("id"), "This invite is for someone else.")
        return
    if db.scalar(select(GwOptOut.id).where(GwOptOut.tg_user_id == who)) is None:
        db.add(GwOptOut(tg_user_id=who, at=utcnow()))
        event(db, "optout", tg_user_id=who, source="button")
        db.commit()
    await client.answer_callback(cq.get("id"), "Got it. No more GUMMY invites.")
    msg = cq.get("message") or {}
    if msg.get("message_id") and (msg.get("chat") or {}).get("id") is not None:
        try:
            await client.delete_message(msg["chat"]["id"], msg["message_id"])
        except Exception:  # noqa: BLE001
            pass


def on_new_member(db: Session, member: Member, platform: str, uid: str) -> None:
    """A Passport was just created: attributed to the campaign when that Telegram account was invited, shown the card or clicked
    in the last attribution_days. Called by members.service.sign_in_with; never raises."""
    try:
        if platform != "telegram" or mode() == "off":
            return
        cfg = config(db)
        since = utcnow() - timedelta(days=int(cfg["attribution_days"]))
        touch = db.scalar(select(GwEvent).where(GwEvent.tg_user_id == int(uid), GwEvent.kind.in_(("prompt_group", "prompt_dm", "card", "click")),
                                                GwEvent.at >= since).order_by(GwEvent.at.desc()).limit(1))
        if touch is not None:
            event(db, "registered", tg_user_id=int(uid), member_id=member.id, source=touch.source, via=touch.kind)
    except Exception as exc:  # noqa: BLE001
        log.warning("GUMMY welcome attribution skipped (%s)", type(exc).__name__)


def click(db: Session, src: str, ref: int | None) -> str:
    """The tracked link was opened: count it (against the invite it came from) and return where to send the browser."""
    src = "".join(ch for ch in (src or "tg") if ch.isalnum() or ch in "_-")[:24] or "tg"
    target = db.get(GwEvent, ref) if ref else None
    event(db, "click", tg_user_id=target.tg_user_id if target else None, source=src, ref=ref if target else None)
    db.commit()
    return landing_url(src)


# --- admin ----------------------------------------------------------------------------------------------------------------------


def update_config(db: Session, values: dict[str, Any]) -> None:
    cfg = config(db)
    if activated(db) and any(k in values and values[k] != cfg.get(k) for k in LOCKED_WHILE_ACTIVE):
        raise RewardError("Deactivate distribution before changing the amount, budget or treasury.", 409)
    for k, v in values.items():
        if k == "hold_flags":
            parts = [f.strip() for f in str(v or "").split(",") if f.strip()]
            unknown = [f for f in parts if f not in FLAGS]
            if unknown:
                raise RewardError(f"Unknown flag {unknown[0]}: use {', '.join(FLAGS)}.")
            cfg[k] = ",".join(parts)
        elif k == "treasury":
            v = str(v or "").strip()
            if v and state(db).get("wallet_address") and v != state(db)["wallet_address"]:
                raise RewardError("Payouts come from the campaign wallet: the treasury is its address.", 409)
            if v and not solana.is_address(v):
                raise RewardError("The treasury must be a Solana wallet address.")
            if v != cfg.get("treasury"):
                st = state(db)
                st.update(treasury_balance=None, treasury_checked_at=None, treasury_error=None)
                _save(db, st=st)
            cfg[k] = v
        elif k in BOUNDS:
            lo, hi = BOUNDS[k]
            try:
                n = int(v)
            except (TypeError, ValueError):
                raise RewardError(f"{k} must be a whole number.") from None
            if not lo <= n <= hi:
                raise RewardError(f"{k} must be between {lo} and {hi}.")
            cfg[k] = n
        else:
            raise RewardError(f"Unknown setting {k}.")
    _save(db, cfg=cfg)
    from app.members.rewards import audit

    audit(db, "dashboard", "gummy_welcome_config", None, None, **{k: values[k] for k in values})
    db.commit()


def treasury_balance(address: str, transport: httpx.BaseTransport | None = None) -> float:
    """The wallet's GUMMY balance (all its token accounts for the mint), from Solana's public RPC. Raises on any failure."""
    body = {"jsonrpc": "2.0", "id": 1, "method": "getTokenAccountsByOwner",
            "params": [address, {"mint": MINT}, {"encoding": "jsonParsed", "commitment": "confirmed"}]}
    with httpx.Client(timeout=12.0, transport=transport) as h:
        r = h.post(RPC, json=body)
    r.raise_for_status()
    data = r.json()
    if "error" in data:
        raise ValueError(str((data["error"] or {}).get("message") or "RPC error")[:120])
    total = 0.0
    for acc in (data.get("result") or {}).get("value") or []:
        amt = (((acc.get("account") or {}).get("data") or {}).get("parsed") or {}).get("info", {}).get("tokenAmount") or {}
        total += float(amt.get("uiAmount") or 0.0)
    return total


def check_treasury(db: Session, transport: httpx.BaseTransport | None = None) -> None:
    cfg, st = config(db), state(db)
    st["treasury_checked_at"] = utcnow().isoformat()
    if not cfg["treasury"]:
        st.update(treasury_balance=None, treasury_error="No treasury address set.")
    else:
        try:
            st.update(treasury_balance=treasury_balance(str(cfg["treasury"]), transport), treasury_error=None)
            st["treasury_sol"] = rpc(transport).sol_balance(str(cfg["treasury"])) / 1e9
        except Exception as exc:  # noqa: BLE001
            st.update(treasury_balance=None, treasury_sol=None, treasury_error=f"Couldn't read the balance ({type(exc).__name__}).")
    _save(db, st=st)
    db.commit()


def checks(db: Session, settings: Any) -> list[dict[str, Any]]:
    cfg, st = config(db), state(db)
    needed = int(cfg["amount"]) * int(cfg["budget"])
    bal = st.get("treasury_balance")
    try:
        fresh = bool(st.get("treasury_checked_at")) and utcnow() - _aware(datetime.fromisoformat(st["treasury_checked_at"])) <= TREASURY_FRESH  # type: ignore[operator]
    except ValueError:
        fresh = False
    return [
        {"name": "Campaign mode", "ok": mode(settings) != "off", "detail": f"GUMMY_WELCOME_MODE is {mode(settings)} (set on Railway)"},
        {"name": "Budget", "ok": int(cfg["budget"]) > 0, "detail": f"{cfg['budget']} rewards × {cfg['amount']} GUMMY = {needed:,} GUMMY"},
        {"name": "Treasury address", "ok": solana.is_address(str(cfg["treasury"])), "detail": str(cfg["treasury"]) or "not set"},
        {"name": "Treasury funded", "ok": fresh and bal is not None and float(bal) >= needed > 0,
         "detail": (f"{float(bal):,.0f} GUMMY of {needed:,} needed" if bal is not None else (st.get("treasury_error") or "not checked yet"))
                   + ("" if fresh else " · check again (older than 24 h)")},
        {"name": "SOL for fees", "ok": not int(cfg["auto_pay"]) or (fresh and float(st.get("treasury_sol") or 0) >= sol_needed(cfg)),
         "detail": (f"{float(st.get('treasury_sol') or 0):.4f} SOL of {sol_needed(cfg):.4f} needed (new token accounts' rent + fees)"
                    if int(cfg["auto_pay"]) else "manual payouts: the fees are paid from your own wallet")},
        {"name": "Payout wallet", "ok": not int(cfg["auto_pay"]) or (bool(st.get("wallet_address")) and st.get("wallet_address") == cfg["treasury"]),
         "detail": ("automatic payouts from the campaign wallet " + str(st.get("wallet_address"))) if int(cfg["auto_pay"]) and st.get("wallet_address")
                   else ("create the campaign wallet first" if int(cfg["auto_pay"]) else "manual: you send each payout and record its signature")},
        {"name": "Eligibility rules", "ok": True, "detail": f"{cfg['min_messages']} messages on {cfg['min_days']} days, first one "
                                                            f"{cfg['min_age_days']}+ days old; existing members from Price Chat Rank {cfg['existing_min_rank']}"},
    ]


def activate(db: Session, settings: Any, actor: str, confirm: str) -> None:
    if confirm != "ACTIVATE":
        raise RewardError('Type ACTIVATE to confirm.')
    bad = [c["name"] for c in checks(db, settings) if not c["ok"]]
    if bad:
        raise RewardError("Not ready: " + ", ".join(bad) + ".", 409)
    st = state(db)
    st.update(activated=True, activated_at=utcnow().isoformat(), activated_by=actor[:64])
    _save(db, st=st)
    from app.members.rewards import audit

    audit(db, actor, "gummy_welcome_activated", None, None, config=config(db))
    db.commit()


def deactivate(db: Session, actor: str) -> None:
    st = state(db)
    st.update(activated=False)
    _save(db, st=st)
    from app.members.rewards import audit

    audit(db, actor, "gummy_welcome_deactivated", None, None)
    db.commit()


def funnel(db: Session, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()

    def n(kind: str) -> int:
        return db.scalar(select(func.count()).select_from(GwEvent).where(GwEvent.kind == kind)) or 0

    prompted = db.scalar(select(func.count(func.distinct(GwEvent.tg_user_id))).where(GwEvent.kind.in_(("prompt_group", "prompt_dm")))) or 0
    by_status = dict(db.execute(select(RewardClaim.status, func.count()).where(RewardClaim.reward_key == KEY).group_by(RewardClaim.status)).all())
    registered = n("registered")
    claims_ = sum(by_status.values())
    existing = sum(1 for e in db.scalars(select(GwEvent).where(GwEvent.kind == "claim")) if (e.details or {}).get("existing"))

    def retained(days: int) -> float | None:
        rows = db.execute(select(RewardClaim.created_at, Member.last_active_at).join(Member, Member.id == RewardClaim.member_id).where(
            RewardClaim.reward_key == KEY, RewardClaim.status != "REJECTED", RewardClaim.created_at <= now - timedelta(days=days))).all()
        if not rows:
            return None
        kept = sum(1 for at, last in rows if last and _aware(last) >= _aware(at) + timedelta(days=days))  # type: ignore[operator]
        return round(100 * kept / len(rows), 1)

    amount = int(config(db)["amount"])
    return {"prompted_users": prompted, "prompts_group": n("prompt_group"), "prompts_dm": n("prompt_dm"), "prompts_shadow": n("prompt_shadow"),
            "cards": n("card"), "clicks": n("click"), "registered": registered,
            "conversion_pct": round(100 * registered / prompted, 1) if prompted else None,
            "wallets": db.scalar(select(func.count()).select_from(SolWallet)) or 0, "claims": claims_,
            "approved": by_status.get("APPROVED", 0), "sent": by_status.get("FULFILLED", 0), "rejected": by_status.get("REJECTED", 0),
            "reserved_tokens": (by_status.get("PENDING", 0) + by_status.get("APPROVED", 0)) * amount,
            "retained_7d": retained(7), "retained_30d": retained(30), "existing_claims": existing, "new_claims": claims_ - existing,
            "optouts": db.scalar(select(func.count()).select_from(GwOptOut)) or 0}


def admin_claims(db: Session, limit_n: int = 300) -> list[dict[str, Any]]:
    from app.members.rewards import current_level

    meta = {(e.details or {}).get("claim"): e.details or {} for e in db.scalars(select(GwEvent).where(GwEvent.kind == "claim"))}
    rows = db.execute(select(RewardClaim, Member).join(Member, Member.id == RewardClaim.member_id).where(RewardClaim.reward_key == KEY)
                      .order_by(RewardClaim.created_at.desc()).limit(limit_n)).all()
    out = []
    for c, m in rows:
        info = meta.get(c.public_id, {})
        co = _claim_out(c) or {}
        out.append({"id": c.public_id, "status": c.status, "created_at": co.get("created_at"),
                    "member": {"id": m.public_id, "username": m.username, "rank_level": current_level(db, m)}, "wallet": c.wallet,
                    "existing_member": bool(info.get("existing")), "flags": list(info.get("flags") or []), "tx": c.fulfillment_ref,
                    "explorer": EXPLORER + c.fulfillment_ref if c.fulfillment_ref else None})
    return out


def overview(db: Session, settings: Any) -> dict[str, Any]:
    cfg, st = config(db), state(db)
    out = {"mode": mode(settings), "config": cfg,
           "activation": {"activated": bool(st.get("activated")), "activated_at": st.get("activated_at"), "activated_by": st.get("activated_by"),
                          "checks": checks(db, settings)},
           "treasury": {"address": cfg["treasury"], "balance": st.get("treasury_balance"), "needed": int(cfg["amount"]) * int(cfg["budget"]),
                        "checked_at": st.get("treasury_checked_at"), "error": st.get("treasury_error"), "sol": st.get("treasury_sol"),
                        "sol_needed": sol_needed(cfg), "campaign_wallet": st.get("wallet_address"),
                        "payouts": payout_summary(db)},
           "funnel": funnel(db), "claims": admin_claims(db)}
    db.commit()  # the settings row on first use
    return out


# --- automatic payouts (owner, 2026-12-02) --------------------------------------------------------------------------------------
# The campaign wallet is created ON THE SERVER: its key is generated here, stored encrypted (app.security.secrets.protect), never
# shown, never sent anywhere. The owner deposits GUMMY + a little SOL to its address. A claim is paid automatically when distribution
# is active, auto_pay is on, it carries none of hold_flags (those wait for a person in Admin) and today's auto_pay_daily_cap isn't used.
# A payout is recorded (its signature, the blockhash's last valid height) BEFORE it's sent, so a crash can never pay twice: an
# unconfirmed payout is only retried once its blockhash has expired with no trace of it on chain.

PER_RUN = 5


def sol_needed(cfg: dict[str, Any]) -> float:
    from app.members.solana_tx import ATA_RENT_LAMPORTS

    return round(int(cfg["budget"]) * (ATA_RENT_LAMPORTS + 15_000) / 1e9 + 0.01, 4)


def rpc(transport: httpx.BaseTransport | None = None) -> Any:
    from app.config.settings import get_settings
    from app.members.solana_tx import Rpc

    return Rpc(str(getattr(get_settings(), "gummy_welcome_rpc_url", "") or RPC), transport)


def create_wallet(db: Session, actor: str) -> str:
    from app.members.rewards import audit
    from app.members.solana_tx import address_of, new_seed
    from app.security.secrets import protect

    st = state(db)
    if st.get("wallet_address"):
        raise RewardError("The campaign wallet already exists.", 409)
    if activated(db):
        raise RewardError("Deactivate distribution first.", 409)
    seed = new_seed()
    addr = address_of(seed)
    st.update(wallet_address=addr, wallet_enc=base64.b64encode(protect(seed)).decode(), wallet_created_at=utcnow().isoformat(),
              treasury_balance=None, treasury_sol=None, treasury_checked_at=None)
    _save(db, st=st)
    cfg = config(db)
    cfg["treasury"] = addr
    _save(db, cfg=cfg)
    audit(db, actor, "gummy_welcome_wallet_created", None, None, address=addr)
    db.commit()
    return addr


def _seed(db: Session) -> bytes:
    from app.security.secrets import unprotect

    enc = state(db).get("wallet_enc")
    if not enc:
        raise RewardError("No campaign wallet yet.", 409)
    return unprotect(base64.b64decode(enc))


def _send_tokens(db: Session, client: Any, to: str, units: int, kind: str, **details: Any) -> tuple[str, int]:
    """Sign and send one GUMMY transfer from the campaign wallet; the event (signature + last valid height) is committed first."""
    from app.members.solana_tx import compile_message, payout_ixs, sign

    seed = _seed(db)
    me = state(db)["wallet_address"]
    program, decimals = client.mint_info(MINT)
    bh, lvbh = client.blockhash()
    wire, sig = sign(compile_message(me, payout_ixs(me, to, MINT, program, decimals, units), bh), seed)
    event(db, kind, source="auto", sig=sig, lvbh=lvbh, to=to, units=units, **details)
    db.commit()
    client.send(wire)
    return sig, lvbh


def _units(client: Any, amount: float) -> int:
    _, decimals = client.mint_info(MINT)
    return int(round(amount * 10**decimals))


def _last_send(db: Session, claim_id: str) -> GwEvent | None:
    rows = db.scalars(select(GwEvent).where(GwEvent.kind == "payout_sent").order_by(GwEvent.id.desc()).limit(500)).all()
    return next((e for e in rows if (e.details or {}).get("claim") == claim_id), None)


def payout_summary(db: Session) -> dict[str, Any]:
    day = utcnow() - timedelta(hours=24)
    return {"sent_24h": db.scalar(select(func.count()).select_from(GwEvent).where(GwEvent.kind == "payout_sent", GwEvent.at >= day)) or 0,
            "failed": db.scalar(select(func.count()).select_from(GwEvent).where(GwEvent.kind == "payout_failed")) or 0,
            "held": sum(1 for c in admin_claims(db) if c["status"] == "PENDING" and set(c["flags"]) & set(_hold(config(db))))}


def _hold(cfg: dict[str, Any]) -> list[str]:
    return [f for f in str(cfg.get("hold_flags") or "").split(",") if f]


def payouts(db: Session, settings: Any, client: Any = None, now: datetime | None = None) -> dict[str, Any]:
    """One pass of the payout job: confirm what was sent, approve clean claims, pay approved ones. Returns counts and any owner alerts
    (sent by the job). Blocking (Solana RPC): run it in a thread."""
    from app.members import rewards

    now = now or utcnow()
    cfg = config(db)
    out: dict[str, Any] = {"confirmed": 0, "approved": 0, "sent": 0, "retry": 0, "alerts": []}
    if mode(settings) == "off" or not activated(db) or not int(cfg["auto_pay"]) or not state(db).get("wallet_address"):
        return {**out, "skipped": "not active"}
    client = client or rpc()
    height = None
    # 1. what was sent: confirmed -> FULFILLED; failed or expired without a trace -> sent again later
    for c in db.scalars(select(RewardClaim).where(RewardClaim.reward_key == KEY, RewardClaim.status == "APPROVED",
                                                  RewardClaim.fulfillment_ref.is_not(None))).all():
        e = _last_send(db, c.public_id)
        st = client.status(c.fulfillment_ref)
        if st and st.get("err") is None and st.get("confirmationStatus") in ("confirmed", "finalized"):
            rewards.decide(db, c.public_id, "fulfill", "auto", reference=c.fulfillment_ref)
            out["confirmed"] += 1
        elif st and st.get("err") is not None:
            event(db, "payout_failed", member_id=c.member_id, source="auto", claim=c.public_id, sig=c.fulfillment_ref, err=str(st["err"])[:200])
            c.fulfillment_ref = None
            db.commit()
            out["alerts"].append(f"A GUMMY welcome payout failed on chain ({str(st['err'])[:80]}). It will be retried; check Admin if it repeats.")
        elif st is None:
            height = height if height is not None else client.block_height()
            if e is None or height > int((e.details or {}).get("lvbh") or 0):
                c.fulfillment_ref = None  # expired and never landed: safe to send again
                db.commit()
                out["retry"] += 1
    # 2. clean claims are approved automatically (flagged ones wait for a person)
    sent_today = db.scalar(select(func.count()).select_from(GwEvent).where(GwEvent.kind == "payout_sent", GwEvent.at >= now - timedelta(hours=24))) or 0
    room = max(0, int(cfg["auto_pay_daily_cap"]) - sent_today)
    hold = set(_hold(cfg))
    flags = {(e.details or {}).get("claim"): set((e.details or {}).get("flags") or []) for e in db.scalars(select(GwEvent).where(GwEvent.kind == "claim"))}
    for c in db.scalars(select(RewardClaim).where(RewardClaim.reward_key == KEY, RewardClaim.status == "PENDING").order_by(RewardClaim.created_at)).all():
        if flags.get(c.public_id, set()) & hold:
            continue
        try:
            rewards.decide(db, c.public_id, "approve", "auto")
            out["approved"] += 1
        except RewardError as exc:
            log.info("GUMMY welcome auto-approve skipped: %s", exc)
    # 3. pay approved claims (any approved by a person too), a few per run, within today's cap
    todo = db.scalars(select(RewardClaim).where(RewardClaim.reward_key == KEY, RewardClaim.status == "APPROVED",
                                                RewardClaim.fulfillment_ref.is_(None)).order_by(RewardClaim.reviewed_at)).all()[:min(PER_RUN, room)]
    if not todo:
        return out
    units = _units(client, float(cfg["amount"]))
    me = state(db)["wallet_address"]
    have = client.token_balance(me, MINT)
    sol = client.sol_balance(me) / 1e9
    for c in todo:
        if have < float(cfg["amount"]) or sol < 0.005:
            out["alerts"].append(f"GUMMY welcome payouts paused: the campaign wallet has {have:,.0f} GUMMY and {sol:.4f} SOL. "
                                 f"Top it up ({me}).")
            break
        try:
            sig, _ = _send_tokens(db, client, str(c.wallet), units, "payout_sent", claim=c.public_id, member=c.member_id)
        except Exception as exc:  # noqa: BLE001 - the event is already recorded: the next pass confirms or retries it
            log.warning("GUMMY welcome payout send error (%s)", type(exc).__name__)
            sig = (_last_send(db, c.public_id).details or {}).get("sig") if _last_send(db, c.public_id) else None
        if sig:
            c.fulfillment_ref = sig
            db.commit()
            out["sent"] += 1
            have -= float(cfg["amount"])
            sol -= 0.0021
    return out


def test_payout(db: Session, to: str, amount: float, confirm: str, client: Any = None) -> dict[str, Any]:
    """Admin: send a small amount to an address of the owner's to prove the wallet works end to end. Waits up to ~45 s."""
    import time

    from app.members.rewards import audit

    if confirm != "SEND":
        raise RewardError("Type SEND to confirm.")
    if not solana.is_address(to):
        raise RewardError("That isn't a Solana wallet address.")
    if not 0 < amount <= 1000:
        raise RewardError("A test payout is between 0 and 1,000 GUMMY.")
    client = client or rpc()
    try:
        sig, _ = _send_tokens(db, client, to, _units(client, amount), "payout_test", amount=amount)
    except RewardError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise RewardError(f"Not sent: {str(exc)[:160]}", 502) from None
    audit(db, "dashboard", "gummy_welcome_test_payout", None, None, to=to, amount=amount, sig=sig)
    db.commit()
    status_ = None
    for _ in range(15):
        st = client.status(sig)
        if st:
            status_ = "failed" if st.get("err") is not None else st.get("confirmationStatus")
            if status_ in ("confirmed", "finalized", "failed"):
                break
        time.sleep(3)
    return {"signature": sig, "explorer": EXPLORER + sig, "status": status_ or "sent, not confirmed yet"}


def sweep(db: Session, to: str, confirm: str, client: Any = None) -> dict[str, Any]:
    """Admin: send every GUMMY left in the campaign wallet to the owner's address (distribution must be off). SOL stays for fees."""
    from app.members.rewards import audit

    if confirm != "SWEEP":
        raise RewardError("Type SWEEP to confirm.")
    if activated(db):
        raise RewardError("Deactivate distribution first.", 409)
    if not solana.is_address(to):
        raise RewardError("That isn't a Solana wallet address.")
    client = client or rpc()
    have = client.token_balance(state(db)["wallet_address"], MINT)
    if have <= 0:
        raise RewardError("The campaign wallet holds no GUMMY.", 409)
    units = _units(client, have)
    sig, _ = _send_tokens(db, client, to, units, "payout_sweep", amount=have)
    audit(db, "dashboard", "gummy_welcome_sweep", None, None, to=to, amount=have, sig=sig)
    db.commit()
    return {"signature": sig, "explorer": EXPLORER + sig, "amount": have}
