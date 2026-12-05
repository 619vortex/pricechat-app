"""Free Kiwi VPN for verified Price Chat community members (owner, 2026-12-01: "free 50 GB monthly access for verified Price Chat
community members").

While Admin has both payments and the trial off (service.is_free) and VPN_FREE_SCOPE is "community" (the default), free access
goes only to a Passport whose linked Telegram account is in the community group (VPN_COMMUNITY_GROUP, default
PREDICTIONS_GROUP = @thepricechat). Owner, testers, the store reviewer, Royal Kiwis, paid time, trials and manual grants are
not affected: service.access checks them as before.

Privacy and cost:
- The only thing asked of Telegram is getChatMember(group, the member's own linked Telegram id). No member list of the group is
  read or stored. The answer is kept as one yes/no and its time on the member's `pred_tg_users` row, the same cache
  Predictions already uses for "is this voter in the group" (no new table).
- The server sync never calls Telegram: it reads that cache for all its members in one query (service.rules). The cache is
  refreshed by the `vpn.community` job and on demand when the member opens the VPN page, the apps' state, or adds a device.
- Telegram unreachable or failing: the last known answer stays. A member never checked yet is "checking", which is not access.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.db.base import utcnow
from app.models.members import LinkedIdentity
from app.models.predictions import PredTgUser
from app.models.vpn import VpnAccount, VpnBrowser, VpnDevice

logger = logging.getLogger(__name__)

CHECK_EVERY = timedelta(hours=6)  # a "yes" is re-checked this often, so leaving the group ends free access within about this long
RECHECK_NO = timedelta(minutes=1)  # a "no" (or never answered) may be re-asked this soon on demand: joining then reloading works
JOB_BATCH = 200  # Telegram calls per job run at most
MEMBER, NOT_MEMBER, CHECKING, NO_TELEGRAM = "member", "not_member", "checking", "no_telegram"
IN_GROUP = ("member", "administrator", "creator")
# Telegram's answers for a user id that has never been in the group: a definite "no", not an outage
NOT_FOUND = ("user not found", "participant_id_invalid", "member not found", "user_not_participant")


def scope() -> str:
    return str(getattr(get_settings(), "vpn_free_scope", "community") or "community")


def group() -> str:
    s = get_settings()
    return (str(getattr(s, "vpn_community_group", "") or "").strip() or str(s.predictions_group or "").strip())


def join_url() -> str | None:
    g = group()
    return f"https://t.me/{g[1:]}" if g.startswith("@") and len(g) > 1 else None


def in_group(info: dict[str, Any]) -> bool:
    """A getChatMember answer: in the group. "restricted" counts only while the user is still a member (Telegram's is_member)."""
    st = str(info.get("status") or "")
    return st in IN_GROUP or (st == "restricted" and bool(info.get("is_member")))


def telegram_ids(db: Session, member_ids: list[int]) -> dict[int, int]:
    """member id -> the Telegram id linked to that Passport (active link only), for many members in one query."""
    if not member_ids:
        return {}
    out: dict[int, int] = {}
    for mid, uid in db.execute(select(LinkedIdentity.member_id, LinkedIdentity.platform_user_id).where(
            LinkedIdentity.member_id.in_(member_ids), LinkedIdentity.platform == "telegram", LinkedIdentity.status == "active")):
        if str(uid).lstrip("-").isdigit():
            out[int(mid)] = int(uid)
    return out


def standing(db: Session, member_ids: list[int]) -> dict[int, str]:
    """member id -> member | not_member | checking | no_telegram, from the cache only (two queries, no Telegram call)."""
    tg = telegram_ids(db, member_ids)
    rows = {t.tg_user_id: t for t in db.scalars(select(PredTgUser).where(PredTgUser.tg_user_id.in_(list(tg.values()))))} if tg else {}
    out: dict[int, str] = {}
    for mid in member_ids:
        uid = tg.get(mid)
        if uid is None:
            out[mid] = NO_TELEGRAM
            continue
        row = rows.get(uid)
        out[mid] = CHECKING if row is None or row.in_group is None else MEMBER if row.in_group else NOT_MEMBER
    return out


def _aware(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def _stale(row: PredTgUser | None, now: datetime, on_demand: bool) -> bool:
    if row is None or row.in_group is None or row.group_checked_at is None:
        return True
    age = now - _aware(row.group_checked_at)  # type: ignore[operator]
    return age >= (RECHECK_NO if on_demand and not row.in_group else CHECK_EVERY)


def needs_check(db: Session, member_id: int, now: datetime | None = None) -> bool:
    """Should opening the page ask Telegram again for this member? Never without a linked Telegram account."""
    uid = telegram_ids(db, [member_id]).get(member_id)
    if uid is None:
        return False
    return _stale(db.scalar(select(PredTgUser).where(PredTgUser.tg_user_id == uid)), now or utcnow(), on_demand=True)


def _row(db: Session, member_id: int, uid: int) -> PredTgUser:
    row = db.scalar(select(PredTgUser).where(PredTgUser.tg_user_id == uid))
    if row is None:  # the same row Predictions makes for a Telegram user; nothing but the id, the link and the answer
        row = PredTgUser(tg_user_id=uid, first_name="", note=f"linked:{member_id}")
        db.add(row)
        db.flush()
    return row


async def check(db: Session, client: Any, pairs: list[tuple[int, int]], now: datetime | None = None) -> dict[str, int]:
    """Asks Telegram about each (member id, Telegram id) and stores the yes/no. Any failure but "no such member" keeps the last answer."""
    from app.telegram.errors import TelegramRequestError

    now = now or utcnow()
    out = {"checked": 0, "in": 0, "out": 0, "errors": 0}
    chat = group()
    for member_id, uid in pairs:
        try:
            info = await client.get_chat_member(chat, uid)
            yes = in_group(info if isinstance(info, dict) else {})
        except TelegramRequestError as e:
            if not any(k in str(e).lower() for k in NOT_FOUND):
                out["errors"] += 1
                logger.info("vpn community: check failed, last answer kept (%s)", type(e).__name__)
                continue
            yes = False
        except Exception as e:  # noqa: BLE001 - Telegram down, rate limited, not configured: the last answer stays
            out["errors"] += 1
            logger.info("vpn community: check failed, last answer kept (%s)", type(e).__name__)
            continue
        row = _row(db, member_id, uid)
        row.in_group, row.group_checked_at = yes, now
        out["checked"] += 1
        out["in" if yes else "out"] += 1
    db.commit()
    return out


def due(db: Session, now: datetime | None = None, limit: int = JOB_BATCH) -> list[tuple[int, int]]:
    """(member id, Telegram id) of Passports with Kiwi VPN devices or browsers whose answer is missing or older than CHECK_EVERY.
    Those are the ones the sync switches on or off; anyone else is checked when they open the page."""
    now = now or utcnow()
    ids = set(db.scalars(select(VpnDevice.account_id))) | set(db.scalars(select(VpnBrowser.account_id)))
    if not ids:
        return []
    members = sorted(m for m in db.scalars(select(VpnAccount.member_id).where(VpnAccount.id.in_(ids), VpnAccount.member_id.is_not(None))) if m)
    tg = telegram_ids(db, members)
    rows = {t.tg_user_id: t for t in db.scalars(select(PredTgUser).where(PredTgUser.tg_user_id.in_(list(tg.values()))))} if tg else {}
    stale = [(mid, uid) for mid, uid in tg.items() if _stale(rows.get(uid), now, on_demand=False)]
    never = datetime(1970, 1, 1, tzinfo=timezone.utc)
    stale.sort(key=lambda p: _aware(rows[p[1]].group_checked_at) if p[1] in rows and rows[p[1]].group_checked_at else never)  # never asked first
    return stale[:limit]


async def refresh_member(member_id: int) -> None:
    """On demand, after the response: its own session and bot client, so the member's page never waits on Telegram."""
    from app.db.session import SessionLocal
    from app.telegram.service import make_client

    s = get_settings()
    if not s.telegram_configured:
        return
    try:
        with SessionLocal() as db:
            uid = telegram_ids(db, [member_id]).get(member_id)
            if uid is None or not needs_check(db, member_id):
                return
            client = make_client(s)
            try:
                await check(db, client, [(member_id, uid)])
            finally:
                await client.aclose()
    except Exception as exc:  # noqa: BLE001 - a background check can never fail the page; the job tries again
        logger.warning("vpn community: on-demand check failed (%s)", type(exc).__name__)
