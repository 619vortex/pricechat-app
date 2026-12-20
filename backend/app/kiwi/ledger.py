"""The shared Kiwi usage ledger, genuine-use days, allowances per tier, costs, and the real registered / active numbers.

Ledger (kiwi_usage): one row per finished or refused unit of work: member, service, units, cost, GPU seconds, outcome
(ok | limited | blocked | failed) and a small meta dict. Never the request's text: meta keys that could hold it are dropped.

Genuine use (kiwi_active_days): a member who got a finished result from a service on a UTC day (consume(..., "ok")). Kiwi VPN keeps
its own vpn_active_days (written by the 5-minute sync from real handshakes / bytes); the numbers here are the UNION of both, joined
at query time through vpn_accounts.member_id, so the VPN sync is unchanged and nothing is counted twice.

Allowances: TIERS ("member" is the only active one; "plus" and "pro" are defined, inactive, and would map to the entitlements
"kiwi_plus" / "kiwi_pro" through member_entitlements: no catalog row is created, nothing is granted automatically, no payments).
A limit and a period per service (day / week / month, UTC). Kiwi VPN's is the monthly cap in Admin › Kiwi VPN (vpn_settings).

Costs: set in Admin (ex_settings "kiwi_services".costs): $ per GPU-hour, $ per million tokens in / out, the VPN servers' monthly
price and included TB. Nothing is guessed: a cost that needs a price not set yet is stored as None ("not priced").
"""

from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import brand
from app.db.base import utcnow
from app.kiwi import registry
from app.models.kiwi import KiwiActiveDay, KiwiEvent, KiwiUsage
from app.models.members import Entitlement, Member, MemberEntitlement
from app.models.vpn import VpnAccount, VpnActiveDay

GB = 1024 ** 3
OUTCOMES = ("ok", "limited", "blocked", "failed")
PERIODS = ("day", "week", "month")
TIERS: dict[str, dict[str, Any]] = {
    "member": {"name": "Member", "active": True, "entitlement": None},
    "plus": {"name": brand.AI_PLUS, "active": False, "entitlement": "kiwi_plus"},  # prepared, not sold: payments are off
    "pro": {"name": brand.AI_PRO, "active": False, "entitlement": "kiwi_pro"},
}
# Conservative starting allowances (owner 2026-12-17); Admin can change them. Kiwi VPN's is its own monthly cap.
DEFAULT_ALLOWANCES: dict[str, dict[str, dict[str, Any]]] = {
    "member": {"ai": {"limit": 10, "period": "day"}, "sec": {"limit": 3, "period": "day"}, "images": {"limit": 3, "period": "day"},
               "audio": {"limit": 3, "period": "day"}, "video": {"limit": 1, "period": "week"}, "docs": {"limit": 2, "period": "day"},
               "stocks": {"limit": 3, "period": "day"}, "transcribe": {"limit": 5, "period": "day"}, "research": {"limit": 2, "period": "day"}},
    "plus": {},  # inactive: set when (and if) Kiwi Plus is launched
    "pro": {},
}
COST_KEYS = ("gpu_usd_per_hour", "usd_per_mtok_in", "usd_per_mtok_out", "vpn_server_usd_month", "vpn_included_tb",
             # the operating-cost ESTIMATE in Admin (app/kiwi/admin.py estimate()): unset = admin.ESTIMATE_DEFAULTS, shown as defaults
             "spark_load_watts", "spark_idle_watts", "usd_per_kwh")
NO_TEXT = {"prompt", "text", "question", "answer", "message", "content", "input", "output", "caption", "reply", "query", "body"}
META_WORDS = {"model", "kind", "reason", "format", "source", "lang", "error", "job"}  # the only keys whose short string values are kept
EVENT_KINDS = ("click", "view", "registered", "notify_on", "notify_off", "notify_sent", "limit", "plus_interest", "promo_post")


# --- events ------------------------------------------------------------------------------------------------------------


def event(db: Session, kind: str, tg_user_id: int | None = None, member_id: int | None = None, service: str = "", src: str = "",
          now: datetime | None = None) -> None:
    """One funnel event, in the caller's transaction."""
    if kind not in EVENT_KINDS:
        raise ValueError(kind)
    db.add(KiwiEvent(at=now or utcnow(), kind=kind, tg_user_id=tg_user_id, member_id=member_id, service=(service or "")[:16],
                     src=(src or "")[:24]))


def event_once(db: Session, kind: str, tg_user_id: int, member_id: int | None = None, service: str = "", src: str = "",
               now: datetime | None = None) -> bool:
    q = select(KiwiEvent.id).where(KiwiEvent.kind == kind, KiwiEvent.tg_user_id == tg_user_id, KiwiEvent.service == (service or "")[:16])
    if db.scalar(q.limit(1)) is not None:
        return False
    event(db, kind, tg_user_id, member_id, service, src, now)
    return True


# --- periods -----------------------------------------------------------------------------------------------------------


def period_start(now: datetime, period: str) -> datetime:
    d = now.astimezone(timezone.utc).date()
    if period == "week":
        d = d - timedelta(days=d.weekday())  # Monday
    elif period == "month":
        d = d.replace(day=1)
    return datetime.combine(d, time(0), tzinfo=timezone.utc)


def period_end(now: datetime, period: str) -> datetime:
    start = period_start(now, period)
    if period == "day":
        return start + timedelta(days=1)
    if period == "week":
        return start + timedelta(days=7)
    return (start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1))


# --- settings ----------------------------------------------------------------------------------------------------------


def allowances(db: Session, data: dict[str, Any] | None = None) -> dict[str, dict[str, dict[str, Any]]]:
    """Defaults with Admin's changes on top, per tier per service."""
    saved = (data if data is not None else registry.stored(db)).get("allowances") or {}
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for tier in TIERS:
        merged = {k: dict(v) for k, v in DEFAULT_ALLOWANCES.get(tier, {}).items()}
        for svc, v in (saved.get(tier) or {}).items():
            if svc in registry.TOOLS and svc != "vpn" and isinstance(v, dict):
                merged[svc] = {"limit": int(v.get("limit", 0)), "period": v.get("period", "day")}
        out[tier] = merged
    return out


def limit_text(db: Session, service: str, data: dict[str, Any] | None = None) -> str:
    """"10 a day" for a member; "" when the service has no allowance of this kind (Kiwi VPN's is its monthly cap)."""
    a = allowances(db, data)["member"].get(service)
    return f"{a['limit']} a {a['period']}" if a and a["limit"] else ""


def set_allowance(db: Session, tier: str, service: str, limit: int, period: str) -> None:
    if tier not in TIERS:
        raise ValueError(f"Unknown tier: {tier}.")
    if service == "vpn":
        raise ValueError("Vortex VPN's allowance is its monthly cap: Admin › Vortex VPN.")
    if service not in registry.TOOLS:
        raise ValueError(f"Unknown service: {service}.")
    if period not in PERIODS or not 0 <= int(limit) <= 100_000:
        raise ValueError("A limit of 0-100000 per day, week or month.")
    saved = dict(registry.stored(db).get("allowances") or {})
    saved[tier] = {**(saved.get(tier) or {}), service: {"limit": int(limit), "period": period}}
    registry.save(db, allowances=saved)


def prices(data: dict[str, Any]) -> dict[str, float | None]:
    """The planned $ a month per paid tier (Admin). Kept for the day payments are approved: nothing reads them to charge anyone."""
    saved = data.get("prices") or {}
    return {t: (float(saved[t]) if isinstance(saved.get(t), (int, float)) else None) for t in TIERS if t != "member"}


def set_prices(db: Session, values: dict[str, float | None]) -> None:
    for t, v in values.items():
        if t not in TIERS or t == "member":
            raise ValueError(f"No price for {t}: membership is included.")
        if v is not None and not 0 <= v <= 1000:
            raise ValueError("A price of $0-1000 a month.")
    registry.save(db, prices={**(registry.stored(db).get("prices") or {}), **values})


def costs(db: Session, data: dict[str, Any] | None = None) -> dict[str, float | None]:
    saved = (data if data is not None else registry.stored(db)).get("costs") or {}
    out: dict[str, float | None] = {}
    for k in COST_KEYS:
        v = saved.get(k)
        out[k] = float(v) if isinstance(v, (int, float)) and v >= 0 else None
    return out


def set_costs(db: Session, values: dict[str, float | None]) -> None:
    cur = dict(registry.stored(db).get("costs") or {})
    for k, v in values.items():
        if k not in COST_KEYS:
            raise ValueError(f"Unknown cost: {k}.")
        if v is not None and (not isinstance(v, (int, float)) or v < 0 or v > 1_000_000):
            raise ValueError(f"{k} must be 0 or more.")
        cur[k] = v
    registry.save(db, costs=cur)


def vpn_cost_per_gb(db: Session) -> float | None:
    """Server monthly price / included traffic. None until both are set in Admin."""
    c = costs(db)
    price, tb = c["vpn_server_usd_month"], c["vpn_included_tb"]
    return price / (tb * 1024) if price is not None and tb else None


def price(db: Session, gpu_seconds: float = 0.0, tokens_in: int = 0, tokens_out: int = 0) -> float | None:
    """$/GPU-hour × GPU seconds + token prices. None when a needed price isn't set (never a guess); 0.0 for free work."""
    c = costs(db)
    total = 0.0
    if gpu_seconds > 0:
        if c["gpu_usd_per_hour"] is None:
            return None
        total += c["gpu_usd_per_hour"] * gpu_seconds / 3600
    if tokens_in > 0:
        if c["usd_per_mtok_in"] is None:
            return None
        total += c["usd_per_mtok_in"] * tokens_in / 1_000_000
    if tokens_out > 0:
        if c["usd_per_mtok_out"] is None:
            return None
        total += c["usd_per_mtok_out"] * tokens_out / 1_000_000
    return round(total, 6)


# --- tiers -------------------------------------------------------------------------------------------------------------


def tier_of(db: Session, member: Member | None, now: datetime | None = None) -> str:
    """The member's tier: an ACTIVE tier whose entitlement the member holds (member_entitlements, unexpired, entitlement enabled),
    else "member". Plus and Pro are inactive today, so everyone is a Member."""
    if member is None:
        return "member"
    now = now or utcnow()
    for key in ("pro", "plus"):
        t = TIERS[key]
        if not t["active"] or not t["entitlement"]:
            continue
        row = db.execute(select(MemberEntitlement.expires_at).join(Entitlement, Entitlement.id == MemberEntitlement.entitlement_id)
                         .where(MemberEntitlement.member_id == member.id, Entitlement.key == t["entitlement"], Entitlement.enabled.is_(True))).first()
        if row is not None and (row[0] is None or _aware(row[0]) > now):
            return key
    return "member"


def plan_name(db: Session, member: Member | None) -> str:
    return TIERS[tier_of(db, member)]["name"]


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# --- check and consume -------------------------------------------------------------------------------------------------


def used(db: Session, member_id: int, service: str, since: datetime) -> float:
    return float(db.scalar(select(func.coalesce(func.sum(KiwiUsage.units), 0)).where(
        KiwiUsage.member_id == member_id, KiwiUsage.service == service, KiwiUsage.outcome == "ok", KiwiUsage.created_at >= since)) or 0)


def check(db: Session, member: Member, service: str, units: float = 1, now: datetime | None = None) -> dict[str, Any]:
    """May this member use `units` more of this service now? {"ok", "limit", "used", "remaining", "period", "reset_at", "tier"}.
    No allowance set for a service = not usable (ok False, limit None)."""
    now = now or utcnow()
    tier = tier_of(db, member, now)
    if service == "vpn":
        from app.vpn import service as vpn

        cap = vpn.settings(db).monthly_cap_gb
        acct = db.scalar(select(VpnAccount).where(VpnAccount.member_id == member.id))
        got = (vpn.account_usage(db, acct.id, now) / GB) if acct is not None else 0.0
        limit = cap if cap > 0 else None
        remaining = None if limit is None else max(0.0, limit - got)
        return {"ok": limit is None or got + units <= limit, "limit": limit, "used": round(got, 2),
                "remaining": None if remaining is None else round(remaining, 2), "period": "month",
                "reset_at": period_end(now, "month").isoformat(), "tier": tier, "unit": "GB"}
    rule = allowances(db)[tier].get(service) or (allowances(db)["member"].get(service) if tier != "member" else None)
    if not rule:
        return {"ok": False, "limit": None, "used": 0, "remaining": 0, "period": None, "reset_at": None, "tier": tier,
                "unit": registry.BY_KEY[service].unit}
    period = rule["period"]
    got = used(db, member.id, service, period_start(now, period))
    remaining = max(0.0, rule["limit"] - got)
    return {"ok": got + units <= rule["limit"], "limit": rule["limit"], "used": got, "remaining": remaining, "period": period,
            "reset_at": period_end(now, period).isoformat(), "tier": tier, "unit": registry.BY_KEY[service].unit}


def consume(db: Session, member: Member | None, service: str, units: float = 1, unit_kind: str = "", outcome: str = "ok", *,
            tg_user_id: int | None = None, gpu_seconds: float = 0.0, tokens_in: int = 0, tokens_out: int = 0,
            meta: dict[str, Any] | None = None, now: datetime | None = None, gpu_only: bool = False) -> KiwiUsage:
    """Write one ledger row (the caller commits). An "ok" row also marks the member genuinely active today for this service; a
    "limited" row is a limit hit. meta keeps short scalar facts only, never the request's text. gpu_only: work on our own GPU (the
    Spark): priced by $ per GPU-hour alone (token prices are for hosted models); the tokens are still recorded."""
    if service not in registry.TOOLS:
        raise ValueError(f"Unknown service: {service}.")
    if outcome not in OUTCOMES:
        raise ValueError(outcome)
    now = now or utcnow()
    clean = {k: v for k, v in (meta or {}).items() if k.lower() not in NO_TEXT
             and (isinstance(v, (int, float, bool)) or (k in META_WORDS and isinstance(v, str) and len(v) <= 40))}
    if tokens_in:
        clean["tokens_in"] = int(tokens_in)
    if tokens_out:
        clean["tokens_out"] = int(tokens_out)
    row = KiwiUsage(member_id=member.id if member is not None else None, tg_user_id=tg_user_id, service=service, units=float(units),
                    unit_kind=(unit_kind or "")[:16], cost_usd=price(db, gpu_seconds) if gpu_only else price(db, gpu_seconds, tokens_in, tokens_out), gpu_seconds=float(gpu_seconds),
                    outcome=outcome, created_at=now, meta=clean or None)
    db.add(row)
    if outcome == "ok" and member is not None:
        mark_active(db, member.id, service, now)
    if outcome == "limited":
        event(db, "limit", tg_user_id, member.id if member is not None else None, service, now=now)
    return row


def mark_active(db: Session, member_id: int, service: str, now: datetime | None = None) -> bool:
    day = (now or utcnow()).astimezone(timezone.utc).date()
    db.flush()  # rows added earlier in this transaction count (the session doesn't autoflush)
    if db.scalar(select(KiwiActiveDay.id).where(KiwiActiveDay.day == day, KiwiActiveDay.member_id == member_id,
                                                KiwiActiveDay.service == service).limit(1)) is not None:
        return False
    db.add(KiwiActiveDay(day=day, member_id=member_id, service=service))
    return True


# --- genuine-use numbers (Kiwi days ∪ VPN days) ------------------------------------------------------------------------


def _vpn_days(db: Session, since: date, member_ids: list[int] | None = None) -> list[tuple[date, int]]:
    q = (select(VpnActiveDay.day, VpnAccount.member_id).join(VpnAccount, VpnAccount.id == VpnActiveDay.account_id)
         .where(VpnActiveDay.day >= since, VpnAccount.member_id.is_not(None), VpnAccount.is_owner.is_(False)))
    if member_ids is not None:
        q = q.where(VpnAccount.member_id.in_(member_ids))
    return [(d, m) for d, m in db.execute(q).all()]


def active_rows(db: Session, since: date, member_ids: list[int] | None = None) -> list[tuple[date, int, str]]:
    """(day, member, service) of genuine use since a day: Kiwi services and Kiwi VPN. Without member_ids (the aggregate numbers) the
    owner, testers and review seats are left out (app/vpn/launch.py internal()); a named member's own history keeps everything."""
    q = select(KiwiActiveDay.day, KiwiActiveDay.member_id, KiwiActiveDay.service).where(KiwiActiveDay.day >= since)
    if member_ids is not None:
        q = q.where(KiwiActiveDay.member_id.in_(member_ids))
    rows = {(d, m, s) for d, m, s in db.execute(q).all()}
    rows |= {(d, m, "vpn") for d, m in _vpn_days(db, since, member_ids)}
    if member_ids is None:
        skip = _internal_members(db)
        rows = {r for r in rows if r[1] not in skip}
    return sorted(rows)


def _internal_members(db: Session) -> set[int]:
    from app.vpn import launch

    return launch.internal(db)["members"]


def active_members(db: Session, days: int, now: datetime | None = None, service: str | None = None) -> int:
    """Distinct members who genuinely used any Kiwi service (or this one) on the last `days` UTC days, today included."""
    today = (now or utcnow()).astimezone(timezone.utc).date()
    return len({m for _, m, s in active_rows(db, today - timedelta(days=days - 1)) if service is None or s == service})


def member_days(db: Session, member_id: int, days: int = 7, now: datetime | None = None) -> dict[str, int]:
    """{service: days used} for one member over the last `days` days."""
    today = (now or utcnow()).astimezone(timezone.utc).date()
    out: dict[str, int] = {}
    for _, _, s in active_rows(db, today - timedelta(days=days - 1), [member_id]):
        out[s] = out.get(s, 0) + 1
    return out


def member_history(db: Session, member_id: int, days: int = 7, now: datetime | None = None) -> list[tuple[date, list[str], int]]:
    """Per day (newest first): the services genuinely used and the finished jobs in the ledger."""
    today = (now or utcnow()).astimezone(timezone.utc).date()
    since = today - timedelta(days=days - 1)
    by_day: dict[date, set[str]] = {}
    for d, _, s in active_rows(db, since, [member_id]):
        by_day.setdefault(d, set()).add(s)
    jobs: dict[date, int] = {}
    start = datetime.combine(since, time(0), tzinfo=timezone.utc)
    for at in db.scalars(select(KiwiUsage.created_at).where(KiwiUsage.member_id == member_id, KiwiUsage.outcome == "ok",
                                                             KiwiUsage.created_at >= start)):
        d = _aware(at).date()
        jobs[d] = jobs.get(d, 0) + 1
    order = [k for k in registry.TOOLS]
    return [(today - timedelta(days=i), sorted(by_day.get(today - timedelta(days=i), set()), key=order.index),
             jobs.get(today - timedelta(days=i), 0)) for i in range(days)]


# --- registered --------------------------------------------------------------------------------------------------------


def registered_firsts(db: Session) -> dict[int, datetime]:
    """Member -> when they first had a Kiwi account: a Kiwi VPN account (not the owner's) or activation in the bot's Kiwi Services.
    The owner's own Passport, testers and review seats are left out (genuine members only)."""
    out: dict[int, datetime] = {}
    skip = _internal_members(db)
    for mid, at in db.execute(select(VpnAccount.member_id, VpnAccount.created_at).where(
            VpnAccount.member_id.is_not(None), VpnAccount.is_owner.is_(False), VpnAccount.status == "active")):
        out[mid] = min(out.get(mid, _aware(at)), _aware(at))
    for mid, at in db.execute(select(KiwiEvent.member_id, KiwiEvent.at).where(KiwiEvent.kind == "registered", KiwiEvent.member_id.is_not(None))):
        out[mid] = min(out.get(mid, _aware(at)), _aware(at))
    for mid in skip:
        out.pop(mid, None)
    return out


def registered(db: Session) -> dict[str, int]:
    """Kiwi accounts (members who activated in the bot or have Kiwi VPN), and of them the ones in the community group right now
    (the membership cache: no Telegram call)."""
    from app.vpn import community

    ids = list(registered_firsts(db))
    active = list(db.scalars(select(Member.id).where(Member.id.in_(ids), Member.status == "active"))) if ids else []
    st = community.standing(db, active) if active else {}
    return {"accounts": len(active), "eligible": sum(1 for v in st.values() if v == community.MEMBER)}
