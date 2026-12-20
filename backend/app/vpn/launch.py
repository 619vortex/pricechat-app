"""Kiwi VPN's Telegram launch, measured (owner, 2026-12-17): who really uses the VPN, and the bot's funnel.

- Active users are accounts the 5-minute sync saw in use (new bytes or a fresh handshake on one of their devices or browser
  logins) on a UTC day: one `vpn_active_days` row per account per day. Daily / weekly / monthly active = distinct accounts over
  1 / 7 / 30 days. Opening the bot, the website or an app never counts.
- "Connected now" is the existing live rule: a handshake (or browser use) in the last 10 minutes.
- Never counted as genuine (internal(), 2026-12-18): the owner's Admin account (is_owner), the owner's own Passport (the Telegram id in
  Admin › Settings › Owner alerts), current VPN testers and store-review seats. Their rows are still written (the owner's own test
  shows up in the readiness checks); every aggregate here, in the Kiwi Services numbers and in the public promo leaves them out.
  The owner's personal WireGuard (wg0 / client1 on Helsinki) is never seen at all: the agent reads wg1 only.
- Retention: of the accounts whose first genuine day was D0, the share active again on D0+1 (D1) and D0+7 (D7).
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

KINDS = ("click", "view", "registered", "setup_link", "link_open", "first_setup", "first_connect", "promo_post")
# The conversion funnel (owner 2026-12-18), kept apart from the genuine active-user numbers: (stage, event kind, words).
FUNNEL = (("opened", "view", "Opened /vpn"), ("registered", "registered", "Registered"), ("link", "setup_link", "Asked for a setup link"),
          ("page", "link_open", "Opened the setup page"), ("configured", "first_setup", "Got a config (device made)"),
          ("connected", "first_connect", "Connected (first real handshake)"))
TRAFFIC_KEY = "vpn_traffic_days"  # ex_settings: {server id: {UTC day: bytes this month so far, at the last sync of that day}}
TRAFFIC_KEEP_DAYS = 40
DEFAULT_ALLOWANCE_GB = 20000  # Hetzner cloud servers include 20 TB a month; used when Admin has no allowance set (shown as assumed)
SAFE_DEVICES = 150  # devices per 1-vCPU server at launch (docs/kiwi/VPN_GO_LIVE.md)
SAFE_CONCURRENT = 60  # tunnels in use at once per 1-vCPU server (a conservative WireGuard estimate; see the same doc)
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


def internal(db: Session, now: datetime | None = None) -> dict[str, set[int]]:
    """{"accounts", "members", "tg"}: the owner's, testers' and store reviewers' VPN accounts, Passports and Telegram ids. Never
    counted as genuine users anywhere (admin numbers, Kiwi Services numbers, the public promo). Never raises."""
    from app.models.members import LinkedIdentity

    now = now or utcnow()
    out: dict[str, set[int]] = {"accounts": set(), "members": set(), "tg": set()}
    try:
        from app.alerts import owner_chat

        chat = (owner_chat(db) or "").strip()
        if chat.lstrip("-").isdigit() and not chat.startswith("-"):  # a private chat id is the owner's Telegram user id
            out["tg"].add(int(chat))
        if out["tg"]:
            out["members"] |= set(db.scalars(select(LinkedIdentity.member_id).where(
                LinkedIdentity.platform == "telegram", LinkedIdentity.platform_user_id.in_([str(x) for x in out["tg"]]))))
        out["members"] |= set(db.scalars(select(Member.id).where(Member.review_seat.is_(True))))
        for aid, mid, owner, tester in db.execute(select(VpnAccount.id, VpnAccount.member_id, VpnAccount.is_owner, VpnAccount.tester_until)):
            until = tester.replace(tzinfo=now.tzinfo) if tester is not None and tester.tzinfo is None else tester
            if owner or (until is not None and until > now):
                out["accounts"].add(int(aid))
                if mid is not None:
                    out["members"].add(int(mid))
        if out["members"]:
            out["accounts"] |= set(db.scalars(select(VpnAccount.id).where(VpnAccount.member_id.in_(out["members"]))))
            from app.vpn import community

            out["tg"] |= set(community.telegram_ids(db, sorted(out["members"])).values())
    except Exception as exc:  # noqa: BLE001 - metrics never break a screen
        logger.warning("vpn launch: internal accounts not resolved (%s)", type(exc).__name__)
    return out


def mark_active(db: Session, account_ids: set[int], now: datetime | None = None) -> int:
    """The sync saw these accounts really using the VPN today: a row each (once a day). The first row ever of an account that
    registered through the bot is its first_connect. Never raises; returns the rows added. In a SAVEPOINT: a clash (another
    process wrote the same day first) is rolled back on its own and never leaves the sync's session unusable."""
    now = now or utcnow()
    day = now.date()
    try:
        with db.begin_nested():
            return _mark_active(db, account_ids, now, day)
    except Exception as exc:  # noqa: BLE001 - metrics never break the sync
        logger.warning("vpn launch: active days not recorded (%s)", type(exc).__name__)
        return 0


def _mark_active(db: Session, account_ids: set[int], now: datetime, day: date) -> int:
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


def _skip(db: Session, exclude: set[int] | None, now: datetime | None = None) -> set[int]:
    return internal(db, now)["accounts"] if exclude is None else exclude


def active_users(db: Session, days: int, now: datetime | None = None, exclude: set[int] | None = None) -> int:
    """Distinct genuine accounts (not internal()) that really used the VPN on the last `days` UTC days, today included."""
    today = (now or utcnow()).date()
    skip = _skip(db, exclude, now)
    ids = set(db.scalars(select(VpnActiveDay.account_id).where(VpnActiveDay.day > today - timedelta(days=days)).distinct()))
    return len(ids - skip)


def connected_now(db: Session, now: datetime | None = None, exclude: set[int] | None = None) -> int:
    """Genuine accounts with a handshake (or browser use) in the last 10 minutes: an account once, however many devices or servers."""
    from app.vpn.service import LIVE_WINDOW

    since = (now or utcnow()) - LIVE_WINDOW
    return len((set(db.scalars(select(VpnDevice.account_id).where(VpnDevice.last_handshake >= since)))
                | set(db.scalars(select(VpnBrowser.account_id).where(VpnBrowser.last_active >= since)))) - _skip(db, exclude, now))


def retention(db: Session, now: datetime | None = None, exclude: set[int] | None = None, lookback: int = 60) -> dict[str, Any]:
    """D1 / D7: of the genuine accounts whose FIRST active day was D0 (in the last `lookback` days, early enough to be measured),
    how many were active again exactly on D0+1 / D0+7. {"d1": {"cohort", "retained", "rate"}, "d7": ...}; rate None with no cohort."""
    today = (now or utcnow()).date()
    skip = _skip(db, exclude, now)
    days: dict[int, set[date]] = {}
    for d, a in db.execute(select(VpnActiveDay.day, VpnActiveDay.account_id)):
        if a not in skip:
            days.setdefault(int(a), set()).add(d)
    out: dict[str, Any] = {}
    for key, n in (("d1", 1), ("d7", 7)):
        cohort = retained = 0
        for seen in days.values():
            first = min(seen)
            if first + timedelta(days=n) > today or first < today - timedelta(days=lookback):
                continue
            cohort += 1
            retained += (first + timedelta(days=n)) in seen
        out[key] = {"cohort": cohort, "retained": retained, "rate": round(retained / cohort, 4) if cohort else None}
    return out


def cohorts(db: Session, now: datetime | None = None, exclude: set[int] | None = None, days: int = 30) -> dict[str, Any]:
    """Retention by registration day (owner 2026-12-18): genuine member accounts registered on day R come back on R+1, R+7, R+30
    (a vpn_active_days row on exactly that day). Per day for the last `days` registration days, and totals over the last 120 days.
    A return that can't be measured yet (R+N is in the future) is None, never 0."""
    today = (now or utcnow()).date()
    skip = _skip(db, exclude, now)
    regs = {int(a): (c.date() if isinstance(c, datetime) else c) for a, c in db.execute(select(VpnAccount.id, VpnAccount.created_at).where(
        VpnAccount.member_id.is_not(None), VpnAccount.is_owner.is_(False))) if a not in skip and c is not None}
    seen: dict[int, set[date]] = {}
    for d, a in db.execute(select(VpnActiveDay.day, VpnActiveDay.account_id)):
        if a in regs:
            seen.setdefault(int(a), set()).add(d)
    totals: dict[str, Any] = {}
    for n in (1, 7, 30):
        cohort = [a for a, r in regs.items() if r + timedelta(days=n) <= today and r >= today - timedelta(days=120)]
        back = sum(1 for a in cohort if regs[a] + timedelta(days=n) in seen.get(a, set()))
        totals[f"d{n}"] = {"cohort": len(cohort), "returned": back, "rate": round(back / len(cohort), 4) if cohort else None}
    rows = []
    for i in range(days - 1, -1, -1):
        r = today - timedelta(days=i)
        ids = [a for a, x in regs.items() if x == r]
        row: dict[str, Any] = {"day": r.isoformat(), "registered": len(ids), "connected": sum(1 for a in ids if seen.get(a))}
        for n in (1, 7, 30):
            row[f"d{n}"] = None if r + timedelta(days=n) > today else sum(1 for a in ids if r + timedelta(days=n) in seen.get(a, set()))
        rows.append(row)
    return {**totals, "cohorts": rows}


def conversion(db: Session, now: datetime | None = None, skip: dict[str, set[int]] | None = None, days: int = DAYS) -> dict[str, Any]:
    """The bot's conversion funnel from vpn_tg_events, genuine people only: distinct Telegram users (or accounts, where an event has
    no Telegram id) at each stage, all time and per UTC day. Separate from the active-user numbers: opening /vpn is never usage."""
    today = (now or utcnow()).date()
    skip = skip if skip is not None else internal(db, now)
    kinds = {k for _, k, _ in FUNNEL}
    who: dict[str, set[str]] = {k: set() for k in kinds}
    by_day: dict[str, dict[str, set[str]]] = {}
    acct_tg: dict[int, int] = {}
    rows = list(db.execute(select(VpnTgEvent.kind, VpnTgEvent.at, VpnTgEvent.tg_user_id, VpnTgEvent.account_id).where(VpnTgEvent.kind.in_(kinds))))
    for kind, _, uid, acct in rows:
        if uid is not None and acct is not None:
            acct_tg[int(acct)] = int(uid)
    for kind, at, uid, acct in rows:
        if (uid is not None and int(uid) in skip["tg"]) or (acct is not None and int(acct) in skip["accounts"]):
            continue
        uid = uid if uid is not None else acct_tg.get(int(acct)) if acct is not None else None
        key = f"t{uid}" if uid is not None else f"a{acct}" if acct is not None else None
        if key is None:
            continue
        who[kind].add(key)
        d = _day(at)
        if d >= (today - timedelta(days=days - 1)).isoformat():
            by_day.setdefault(d, {k: set() for k in kinds})[kind].add(key)
    stages = []
    prev = None
    for stage, kind, words in FUNNEL:
        n = len(who[kind])
        stages.append({"stage": stage, "label": words, "people": n, "from_previous": round(n / prev, 4) if prev else None})
        prev = n
    per_day = []
    for i in range(days - 1, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        got = by_day.get(d, {})
        per_day.append({"day": d, **{stage: len(got.get(kind, set())) for stage, kind, _ in FUNNEL}})
    return {"stages": stages, "per_day": per_day}


def record_traffic(db: Session, now: datetime | None = None) -> None:
    """After each sync: each server's bytes this month so far, kept per UTC day, so Admin can show the bytes carried per day (the
    difference between two days). Best effort: never raises."""
    from app.models.exchange import ExSetting
    from app.vpn import service as vpn

    now = now or utcnow()
    try:
        with db.begin_nested():
            row = db.get(ExSetting, TRAFFIC_KEY)
            if row is None:
                row = ExSetting(key=TRAFFIC_KEY, value={}, updated_at=now)
                db.add(row)
            data = {k: dict(v) for k, v in (row.value or {}).items()}
            keep = (now.date() - timedelta(days=TRAFFIC_KEEP_DAYS)).isoformat()
            for sid, n in vpn.server_traffic(db, now).items():
                days = {d: b for d, b in data.get(str(sid), {}).items() if d >= keep}
                days[now.date().isoformat()] = int(n)
                data[str(sid)] = days
            row.value, row.updated_at = data, now
            db.flush()
    except Exception as exc:  # noqa: BLE001
        logger.warning("vpn launch: traffic per day not recorded (%s)", type(exc).__name__)


def traffic_days(db: Session, server_id: int, now: datetime | None = None, days: int = DAYS) -> list[dict[str, Any]]:
    """[{"day", "bytes"}]: bytes carried on each UTC day (None where the day or the day before wasn't recorded mid-month)."""
    from app.models.exchange import ExSetting

    today = (now or utcnow()).date()
    row = db.get(ExSetting, TRAFFIC_KEY)
    mtd = {d: int(b) for d, b in ((row.value or {}).get(str(server_id), {}) if row is not None else {}).items()}
    out = []
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        cur = mtd.get(d.isoformat())
        if cur is None:
            n = None
        elif d.day == 1:
            n = cur
        else:
            before = mtd.get((d - timedelta(days=1)).isoformat())
            n = None if before is None else max(0, cur - before)
        out.append({"day": d.isoformat(), "bytes": n})
    return out


def server_metrics(db: Session, now: datetime | None = None, exclude: set[int] | None = None) -> list[dict[str, Any]]:
    """Per server: genuine accounts active today (a handshake or browser use on this server today) and connected now, all devices
    and live tunnels (load), the safe launch capacity and what's left of it, and bandwidth per day / this month against the
    provider's included traffic. An account active on two servers is counted on each server (that's load), once in the totals."""
    from app.vpn import service as vpn

    now = now or utcnow()
    skip = _skip(db, exclude, now)
    day0 = datetime(now.year, now.month, now.day, tzinfo=now.tzinfo)
    since = now - vpn.LIVE_WINDOW
    today: dict[int, set[int]] = {}
    live_acct: dict[int, set[int]] = {}
    live_all: dict[int, int] = {}
    for model, col in ((VpnDevice, VpnDevice.last_handshake), (VpnBrowser, VpnBrowser.last_active)):
        for sid, aid, at in db.execute(select(model.server_id, model.account_id, col).where(col >= day0)):
            if sid is None:
                continue
            at = at.replace(tzinfo=now.tzinfo) if at.tzinfo is None else at
            if at >= since:
                live_all[sid] = live_all.get(sid, 0) + 1
                if aid not in skip:
                    live_acct.setdefault(sid, set()).add(aid)
            if aid not in skip:
                today.setdefault(sid, set()).add(aid)
    counts = vpn.device_counts(db)
    traffic = vpn.server_traffic(db, now)
    out = []
    for v in db.scalars(select(VpnServer).order_by(VpnServer.id)):
        safe = min(v.capacity, SAFE_DEVICES) if v.capacity else SAFE_DEVICES
        allowance = v.traffic_included_gb or DEFAULT_ALLOWANCE_GB
        per_day = traffic_days(db, v.id, now)
        used = traffic.get(v.id, 0)
        out.append({"id": v.id, "name": v.name, "country_code": (v.country_code or "").upper(), "public": v.enabled and not v.testers_only,
                    "online": v.online, "active_today": len(today.get(v.id, set())), "connected_now": len(live_acct.get(v.id, set())),
                    "live_tunnels": live_all.get(v.id, 0), "devices": counts.get(v.id, 0), "capacity": v.capacity,
                    "safe_devices": safe, "devices_left": max(0, safe - counts.get(v.id, 0)),
                    "safe_concurrent": SAFE_CONCURRENT, "concurrent_left": max(0, SAFE_CONCURRENT - live_all.get(v.id, 0)),
                    "bytes_today": per_day[-1]["bytes"], "bytes_month": used, "per_day": per_day,
                    "allowance_gb": allowance, "allowance_assumed": not v.traffic_included_gb,
                    "allowance_share": round(used / (allowance * 1e9), 4)})
    return out


def registered(db: Session, exclude_members: set[int] | None = None) -> dict[str, int]:
    """Kiwi VPN accounts of Passport members (not internal(): owner, testers, review seats; not anonymous keys), and of them the
    ones whose Telegram is in the community group right now (the cache: no Telegram call)."""
    from app.vpn import community

    skip = internal(db)["members"] if exclude_members is None else exclude_members
    ids = [m for m in db.scalars(select(VpnAccount.member_id).where(VpnAccount.member_id.is_not(None), VpnAccount.is_owner.is_(False),
                                                                    VpnAccount.status == "active")) if m and m not in skip]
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
    skip = internal(db, now)  # the owner, testers and review seats: never in any number below (they are listed under "internal")
    # registrations: new member VPN accounts per day, and the ones that came through the bot
    created = [_day(c) for i, c in db.execute(select(VpnAccount.id, VpnAccount.created_at).where(
        VpnAccount.member_id.is_not(None), VpnAccount.is_owner.is_(False), VpnAccount.created_at >= datetime(start.year, start.month, start.day)))
        if i not in skip["accounts"]]
    events = [e for e in db.execute(select(VpnTgEvent.kind, VpnTgEvent.at, VpnTgEvent.tg_user_id, VpnTgEvent.src, VpnTgEvent.account_id))
              if e[0] == "promo_post" or not ((e[2] is not None and int(e[2]) in skip["tg"]) or (e[4] is not None and int(e[4]) in skip["accounts"]))]
    via_bot = [_day(at) for kind, at, _, _, _ in events if kind == "registered"]
    per_day = [{"day": (start + timedelta(days=i)).isoformat(), "registrations": created.count((start + timedelta(days=i)).isoformat()),
                "via_bot": via_bot.count((start + timedelta(days=i)).isoformat())} for i in range(DAYS)]
    active_days = [_day(d) for d, a in db.execute(select(VpnActiveDay.day, VpnActiveDay.account_id).where(VpnActiveDay.day >= start))
                   if a not in skip["accounts"]]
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
    for kind, _, uid, src, _ in events:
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
    reg = registered(db, skip["members"])
    mode = str(getattr(get_settings(), "vpn_telegram_mode", "off") or "off")
    genuine_bytes = _genuine_bytes(db, now, skip["accounts"])
    active = {"dau": active_users(db, 1, now, skip["accounts"]), "wau": active_users(db, 7, now, skip["accounts"]),
              "mau": active_users(db, 30, now, skip["accounts"]), "connected_now": connected_now(db, now, skip["accounts"])}
    out = {
        "generated_at": now.isoformat(), "mode": mode,
        "cap": {"monthly_cap_gb": s.monthly_cap_gb, "cap_set": s.monthly_cap_gb > 0,
                "warning": None if s.monthly_cap_gb > 0 else "Monthly data cap not set (Admin › Vortex VPN): members have no limit. The bot shows 50 GB."},
        "open": s.enabled, "community_free": vpn.members_free(s) or (vpn.is_free(s) and vpn.community_only()),
        "registered": {"total": reg["accounts"], "eligible": reg["eligible"], "via_bot": len(users["registered"]), "per_day": per_day},
        "active": active,
        "retention": cohorts(db, now, skip["accounts"]),
        "retention_first_use": retention(db, now, skip["accounts"]),
        "conversion": conversion(db, now, skip),
        "server_metrics": server_metrics(db, now, skip["accounts"]),
        "internal": {"accounts": len(skip["accounts"]), "owner_telegram_known": bool(skip["tg"]),
                     "active_today": len(set(db.scalars(select(VpnActiveDay.account_id).where(VpnActiveDay.day == today))) & skip["accounts"])},
        "bandwidth": {"month": now.strftime("%Y-%m"), "total_bytes": sum(traffic.values()), "genuine_bytes": genuine_bytes, "servers": out_servers},
        "fleet": health.fleet(rows),
        "promo": {"posts": promo_posts, "last_day": _promo_last(db)},
        "clicks": {"total": sum(clicks.values()), "by_src": dict(sorted(clicks.items(), key=lambda kv: -kv[1]))},
        "funnel": {"clicked": len(clicked), "registered": len(reg_after_click), "first_setup": len(users["first_setup"] & reg_after_click),
                   "first_connect": len(connected_after_click), "click_to_registered": rate(len(reg_after_click), len(clicked)),
                   "registered_to_connected": rate(len(connected_after_click), len(reg_after_click))},
    }
    from app.vpn import readiness

    out["readiness"] = readiness.checks(db, now, report=out)
    db.commit()
    return out


def _genuine_bytes(db: Session, now: datetime, skip: set[int]) -> int:
    """This month's bytes of genuine accounts (devices and browser logins). The server totals above include everyone: they are load."""
    month = now.strftime("%Y-%m")
    total = 0
    for model in (VpnDevice, VpnBrowser):
        for aid, n in db.execute(select(model.account_id, func.sum(model.rx_bytes + model.tx_bytes)).where(model.usage_month == month)
                                 .group_by(model.account_id)):
            if aid not in skip:
                total += int(n or 0)
    return total


def _promo_last(db: Session) -> str | None:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, "vpn_promo")
    return (row.value or {}).get("day") if row is not None else None
