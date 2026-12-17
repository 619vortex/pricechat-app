"""Kiwi VPN's Telegram launch, measured (owner, 2026-12-17): who really uses the VPN, and the bot's funnel.

- Active users are accounts the 5-minute sync saw in use (new bytes or a fresh handshake on one of their devices or browser
  logins) on a UTC day: one `vpn_active_days` row per account per day. Daily / weekly / monthly active = distinct accounts over
  1 / 7 / 30 days. Opening the bot, the website or an app never counts.
- "Connected now" is the existing live rule: a handshake (or browser use) in the last 10 minutes.
- The funnel (`vpn_tg_events`): click (with where it came from), view, registered, setup_link, first_setup, first_connect,
  promo_post. A Telegram user id and/or an account; never a message.
Everything here is best effort: a metric that fails is logged and never stops the sync or a member's screen.
"""

import logging
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.members import Member
from app.models.vpn import VpnAccount, VpnActiveDay, VpnBrowser, VpnDevice, VpnServer, VpnTgEvent

logger = logging.getLogger(__name__)

KINDS = ("click", "view", "registered", "setup_link", "first_setup", "first_connect", "promo_post")
DAYS = 14  # the registrations chart


def record(db: Session, kind: str, tg_user_id: int | None = None, member_id: int | None = None, account_id: int | None = None,
           src: str = "", now: datetime | None = None) -> None:
    """One funnel event, added to the caller's transaction (the caller commits)."""
    if kind not in KINDS:
        raise ValueError(kind)
    db.add(VpnTgEvent(at=now or utcnow(), kind=kind, tg_user_id=tg_user_id, member_id=member_id, account_id=account_id, src=(src or "")[:24]))


def has(db: Session, kind: str, tg_user_id: int | None = None, account_id: int | None = None) -> bool:
    q = select(VpnTgEvent.id).where(VpnTgEvent.kind == kind)
    q = q.where(VpnTgEvent.tg_user_id == tg_user_id) if tg_user_id is not None else q.where(VpnTgEvent.account_id == account_id)
    return db.scalar(q.limit(1)) is not None


def record_once(db: Session, kind: str, tg_user_id: int | None = None, member_id: int | None = None, account_id: int | None = None,
                src: str = "", now: datetime | None = None) -> bool:
    """registered / first_setup / first_connect: once per Telegram user (or account). True when it was new."""
    if has(db, kind, tg_user_id, None if tg_user_id is not None else account_id):
        return False
    record(db, kind, tg_user_id, member_id, account_id, src, now)
    return True


def mark_active(db: Session, account_ids: set[int], now: datetime | None = None) -> int:
    """The sync saw these accounts really using the VPN today: a row each (once a day). The first row ever of an account that
    registered through the bot is its first_connect. Never raises; returns the rows added."""
    now = now or utcnow()
    day = now.date()
    try:
        have = set(db.scalars(select(VpnActiveDay.account_id).where(VpnActiveDay.day == day, VpnActiveDay.account_id.in_(account_ids))))
        new = sorted(account_ids - have)
        if not new:
            return 0
        seen_before = set(db.scalars(select(VpnActiveDay.account_id).where(VpnActiveDay.account_id.in_(new)).distinct()))
        for acct_id in new:
            db.add(VpnActiveDay(day=day, account_id=acct_id))
        via_bot = {a: (t, m) for a, t, m in db.execute(select(VpnTgEvent.account_id, VpnTgEvent.tg_user_id, VpnTgEvent.member_id)
                                                     .where(VpnTgEvent.kind == "registered", VpnTgEvent.account_id.in_(new)))}
        for acct_id in new:
            if acct_id not in seen_before and acct_id in via_bot and not has(db, "first_connect", account_id=acct_id):
                tg, member = via_bot[acct_id]
                record(db, "first_connect", tg, member, acct_id, now=now)
        db.flush()
        return len(new)
    except Exception as exc:  # noqa: BLE001 - metrics never break the sync
        logger.warning("vpn launch: active days not recorded (%s)", type(exc).__name__)
        return 0


def active_users(db: Session, days: int, now: datetime | None = None) -> int:
    """Distinct accounts that really used the VPN on the last `days` UTC days, today included."""
    today = (now or utcnow()).date()
    return int(db.scalar(select(func.count(func.distinct(VpnActiveDay.account_id))).where(VpnActiveDay.day > today - timedelta(days=days))) or 0)


def connected_now(db: Session, now: datetime | None = None) -> int:
    from app.vpn.service import LIVE_WINDOW

    since = (now or utcnow()) - LIVE_WINDOW
    return len(set(db.scalars(select(VpnDevice.account_id).where(VpnDevice.last_handshake >= since)))
               | set(db.scalars(select(VpnBrowser.account_id).where(VpnBrowser.last_active >= since))))


def registered(db: Session) -> dict[str, int]:
    """Kiwi VPN accounts of Passport members (not the owner's, not anonymous keys), and of them the ones whose Telegram is in the
    community group right now (the cache: no Telegram call)."""
    from app.vpn import community

    ids = [m for m in db.scalars(select(VpnAccount.member_id).where(VpnAccount.member_id.is_not(None), VpnAccount.is_owner.is_(False),
                                                                    VpnAccount.status == "active")) if m]
    active_ids = list(db.scalars(select(Member.id).where(Member.id.in_(ids), Member.status == "active"))) if ids else []
    st = community.standing(db, active_ids) if active_ids else {}
    return {"accounts": len(ids), "eligible": sum(1 for v in st.values() if v == community.MEMBER)}


def _day(at: Any) -> str:
    return at.date().isoformat() if isinstance(at, datetime) else str(at)[:10]


def admin_report(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """GET /api/vpn/admin/telegram: everything the launch is judged on, from what the server really recorded."""
    from app.config.settings import get_settings
    from app.vpn import health
    from app.vpn import service as vpn

    now = now or utcnow()
    s = vpn.settings(db)
    today: date = now.date()
    start = today - timedelta(days=DAYS - 1)
    # registrations: new member VPN accounts per day, and the ones that came through the bot
    created = [_day(c) for c in db.scalars(select(VpnAccount.created_at).where(VpnAccount.member_id.is_not(None), VpnAccount.is_owner.is_(False),
                                                                             VpnAccount.created_at >= datetime(start.year, start.month, start.day)))]
    events = list(db.execute(select(VpnTgEvent.kind, VpnTgEvent.at, VpnTgEvent.tg_user_id, VpnTgEvent.src)))
    via_bot = [_day(at) for kind, at, _, _ in events if kind == "registered"]
    per_day = [{"day": (start + timedelta(days=i)).isoformat(), "registrations": created.count((start + timedelta(days=i)).isoformat()),
                "via_bot": via_bot.count((start + timedelta(days=i)).isoformat())} for i in range(DAYS)]
    active_days = [_day(d) for d in db.scalars(select(VpnActiveDay.day).where(VpnActiveDay.day >= start))]
    for row in per_day:
        row["active"] = active_days.count(row["day"])
    # bandwidth this month, per server, against each provider allowance
    traffic = vpn.server_traffic(db, now)
    servers = list(db.scalars(select(VpnServer).order_by(VpnServer.name, VpnServer.id)))
    rows = health.server_rows(db, now)
    by_id = {r["id"]: r for r in rows}
    out_servers = []
    for v in servers:
        h = by_id.get(v.id, {})
        used = traffic.get(v.id, 0)
        out_servers.append({"id": v.id, "name": v.name, "country_code": v.country_code, "enabled": v.enabled, "public": v.enabled and not v.testers_only,
                            "online": v.online, "status": h.get("status"), "devices": h.get("devices"), "capacity": v.capacity,
                            "live": h.get("live_now"), "load": h.get("load"), "uptime_24h": h.get("uptime_24h"), "reasons": h.get("reasons", []),
                            "traffic_month_bytes": used, "traffic_projected_gb": h.get("traffic_projected_gb"),
                            "traffic_included_gb": v.traffic_included_gb,
                            "traffic_share": round(used / (v.traffic_included_gb * vpn.GB), 4) if v.traffic_included_gb else None})
    # the funnel: distinct Telegram users at each step
    users: dict[str, set[int]] = {k: set() for k in KINDS}
    clicks: dict[str, int] = {}
    promo_posts = 0
    for kind, _, uid, src in events:
        if kind == "click":
            clicks[src or "other"] = clicks.get(src or "other", 0) + 1
        if kind == "promo_post":
            promo_posts += 1
        if uid is not None:
            users[kind].add(int(uid))
    clicked = users["click"]
    reg_after_click = users["registered"] & clicked
    connected_after_click = users["first_connect"] & reg_after_click
    rate = lambda a, b: round(a / b, 4) if b else None  # noqa: E731
    reg = registered(db)
    mode = str(getattr(get_settings(), "vpn_telegram_mode", "off") or "off")
    out = {
        "generated_at": now.isoformat(), "mode": mode,
        "cap": {"monthly_cap_gb": s.monthly_cap_gb, "cap_set": s.monthly_cap_gb > 0,
                "warning": None if s.monthly_cap_gb > 0 else "Monthly data cap not set (Admin › Kiwi VPN): members have no limit. The bot shows 50 GB."},
        "open": s.enabled, "community_free": vpn.is_free(s) and vpn.community_only(),
        "registered": {"total": reg["accounts"], "eligible": reg["eligible"], "via_bot": len(users["registered"]), "per_day": per_day},
        "active": {"dau": active_users(db, 1, now), "wau": active_users(db, 7, now), "mau": active_users(db, 30, now), "connected_now": connected_now(db, now)},
        "bandwidth": {"month": now.strftime("%Y-%m"), "total_bytes": sum(traffic.values()), "servers": out_servers},
        "fleet": health.fleet(rows),
        "promo": {"posts": promo_posts, "last_day": _promo_last(db)},
        "clicks": {"total": sum(clicks.values()), "by_src": dict(sorted(clicks.items(), key=lambda kv: -kv[1]))},
        "funnel": {"clicked": len(clicked), "registered": len(reg_after_click), "first_setup": len(users["first_setup"] & reg_after_click),
                   "first_connect": len(connected_after_click), "click_to_registered": rate(len(reg_after_click), len(clicked)),
                   "registered_to_connected": rate(len(connected_after_click), len(reg_after_click))},
    }
    db.commit()
    return out


def _promo_last(db: Session) -> str | None:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, "vpn_promo")
    return (row.value or {}).get("day") if row is not None else None
