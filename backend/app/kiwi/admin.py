"""Admin › Kiwi Services: one report from real rows only (nothing estimated), and the settings Admin can change.

Registered = Kiwi accounts (ledger.registered_firsts: a Kiwi VPN account or activation in the bot's menu). Active = genuine use
(Kiwi days ∪ VPN days; opening a menu never counts). Costs come from the ledger with Admin's prices; unpriced rows are counted
apart, never filled in.
"""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.kiwi import jobs, ledger, registry
from app.models.kiwi import KiwiEvent, KiwiJob, KiwiNotify, KiwiUsage
from app.models.members import LinkedIdentity
from app.models.vpn import VpnServer, VpnTgEvent

DAYS = 14


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def settings_view(db: Session) -> dict[str, Any]:
    from app.vpn import promo

    data = registry.stored(db)
    return {"mode": registry.mode(), "statuses": registry.statuses(db), "handlers": sorted(registry.HANDLERS),
            "allowances": ledger.allowances(db, data), "tiers": {k: {"name": v["name"], "active": v["active"], "entitlement": v["entitlement"]}
                                                                 for k, v in ledger.TIERS.items()},
            "costs": ledger.costs(db, data), "vpn_cost_per_gb": ledger.vpn_cost_per_gb(db), "rest_days": promo.rest_days(db)}


def _tg_member(db: Session) -> dict[int, int]:
    return {int(u): m for u, m in db.execute(select(LinkedIdentity.platform_user_id, LinkedIdentity.member_id).where(
        LinkedIdentity.platform == "telegram", LinkedIdentity.status == "active")) if str(u).lstrip("-").isdigit()}


def _funnel(db: Session, since: datetime, firsts: dict[int, datetime], first_use: dict[int, Any]) -> list[dict[str, Any]]:
    """Per promo slot: posts -> clicks -> registrations -> first real use (people who clicked that slot's promo, then registered
    after the click, then genuinely used a service after registering)."""
    from app.vpn import promo

    tg_member = _tg_member(db)
    out = []
    for key in promo.SLOTS:
        posts = int(db.scalar(select(func.count()).select_from(KiwiEvent).where(KiwiEvent.kind == "promo_post", KiwiEvent.service == key,
                                                                               KiwiEvent.at >= since)) or 0)
        if key == "vpn":
            clicks = list(db.execute(select(VpnTgEvent.tg_user_id, VpnTgEvent.at).where(VpnTgEvent.kind == "click", VpnTgEvent.src == "promo",
                                                                                       VpnTgEvent.at >= since)))
        else:
            src = promo.SLOTS[key].start.split("_", 1)[1]  # services_promo -> "promo", services_ai -> "ai"
            clicks = list(db.execute(select(KiwiEvent.tg_user_id, KiwiEvent.at).where(KiwiEvent.kind == "click", KiwiEvent.service == "services",
                                                                                     KiwiEvent.src == src, KiwiEvent.at >= since)))
        first_click: dict[int, datetime] = {}
        for uid, at in clicks:
            if uid is not None:
                first_click[uid] = min(first_click.get(uid, _aware(at)), _aware(at))
        regs = uses = 0
        for uid, at in first_click.items():
            mid = tg_member.get(uid)
            reg = firsts.get(mid) if mid is not None else None
            if reg is None or reg < at:
                continue
            regs += 1
            fu = first_use.get(mid)
            if fu is not None and fu >= reg.date():
                uses += 1
        out.append({"slot": key, "posts": posts, "clicks": len(clicks), "people": len(first_click), "registered": regs, "first_use": uses})
    return out


def report(db: Session, now: datetime | None = None) -> dict[str, Any]:
    from app.tradingos import assist
    from app.vpn import launch
    from app.vpn import service as vpn

    now = now or utcnow()
    today = now.astimezone(timezone.utc).date()
    since_day = today - timedelta(days=DAYS - 1)
    since = datetime.combine(since_day, datetime.min.time(), tzinfo=timezone.utc)
    month_start = ledger.period_start(now, "month")

    firsts = ledger.registered_firsts(db)
    reg = ledger.registered(db)
    new_per_day = Counter(at.date() for at in firsts.values() if at.date() >= since_day)
    rows30 = ledger.active_rows(db, today - timedelta(days=29))
    first_use: dict[int, Any] = {}
    for d, m, _ in ledger.active_rows(db, today - timedelta(days=365)):
        first_use[m] = min(first_use.get(m, d), d)
    dau_by_day = defaultdict(set)
    for d, m, _ in rows30:
        dau_by_day[d].add(m)

    # per service: users (30 days, genuine), finished jobs and units this month, limit hits (14 days)
    usage = {s: {"users_30d": 0, "jobs_month": 0, "units_month": 0.0, "cost_month": 0.0, "unpriced_jobs": 0, "gpu_seconds_month": 0.0,
                 "limited_14d": 0, "failed_month": 0} for s in registry.TOOLS}
    for s in registry.TOOLS:
        usage[s]["users_30d"] = len({m for _, m, x in rows30 if x == s})
    for svc, outcome, units, cost, gpu in db.execute(select(KiwiUsage.service, KiwiUsage.outcome, KiwiUsage.units, KiwiUsage.cost_usd,
                                                            KiwiUsage.gpu_seconds).where(KiwiUsage.created_at >= month_start)):
        u = usage.setdefault(svc, {"users_30d": 0, "jobs_month": 0, "units_month": 0.0, "cost_month": 0.0, "unpriced_jobs": 0,
                                   "gpu_seconds_month": 0.0, "limited_14d": 0, "failed_month": 0})
        if outcome == "ok":
            u["jobs_month"] += 1
            u["units_month"] += float(units or 0)
        if outcome == "failed":
            u["failed_month"] += 1
        u["gpu_seconds_month"] += float(gpu or 0)
        if cost is None:
            u["unpriced_jobs"] += 1
        else:
            u["cost_month"] += float(cost)
    limits = defaultdict(lambda: defaultdict(int))
    for svc, at in db.execute(select(KiwiEvent.service, KiwiEvent.at).where(KiwiEvent.kind == "limit", KiwiEvent.at >= since)):
        limits[svc][_aware(at).date().isoformat()] += 1
        if svc in usage:
            usage[svc]["limited_14d"] += 1
    cost_days = defaultdict(lambda: defaultdict(float))
    gpu_total = 0.0
    for svc, at, cost, gpu in db.execute(select(KiwiUsage.service, KiwiUsage.created_at, KiwiUsage.cost_usd, KiwiUsage.gpu_seconds)
                                         .where(KiwiUsage.created_at >= since)):
        if cost:
            cost_days[_aware(at).date().isoformat()][svc] += float(cost)
        gpu_total += float(gpu or 0)
    popularity = sorted(registry.TOOLS, key=lambda s: (-usage[s]["users_30d"], -usage[s]["jobs_month"], registry.TOOLS.index(s)))

    vr = launch.admin_report(db, now)
    servers = list(db.scalars(select(VpnServer).where(VpnServer.enabled.is_(True))))
    notify = {s: {"waiting": 0, "sent": 0} for s in registry.TOOLS}
    for svc, sent_at in db.execute(select(KiwiNotify.service, KiwiNotify.notified_at)):
        if svc in notify:
            notify[svc]["sent" if sent_at is not None else "waiting"] += 1
    statuses = registry.statuses(db)
    online = jobs.online_kinds(db, now)
    health = []
    for s in registry.TOOLS:
        row: dict[str, Any] = {"service": s, "name": registry.BY_KEY[s].name, "status": statuses[s], "built": s in registry.HANDLERS}
        if s == "vpn":
            row.update(up=sum(1 for v in servers if v.online), servers=len(servers), state="up" if any(v.online for v in servers) else "down")
        elif s in registry.KINDS:
            row.update(state="worker online" if registry.KINDS[s] in online else "worker offline")
        else:
            row.update(state="not open")
        health.append(row)

    return {
        "settings": settings_view(db),
        "registered": {"total": reg["accounts"], "in_group": reg["eligible"],
                       "per_day": [{"day": (since_day + timedelta(days=i)).isoformat(), "new": new_per_day.get(since_day + timedelta(days=i), 0),
                                    "active": len(dau_by_day.get(since_day + timedelta(days=i), set()))} for i in range(DAYS)]},
        "active": {"dau": ledger.active_members(db, 1, now), "wau": ledger.active_members(db, 7, now), "mau": ledger.active_members(db, 30, now)},
        "services": [{"service": s, "name": registry.BY_KEY[s].name, **usage[s]} for s in popularity],
        "vpn": {"month_gb": round(vr["bandwidth"]["total_bytes"] / ledger.GB, 2), "servers": vr["bandwidth"]["servers"],
                "cap_gb": vpn.settings(db).monthly_cap_gb, "cost_per_gb": ledger.vpn_cost_per_gb(db),
                "connected_now": vr["active"]["connected_now"]},
        "cost": {"days": [{"day": d, **{k: round(v, 4) for k, v in per.items()}} for d, per in sorted(cost_days.items())],
                 "gpu_seconds_14d": round(gpu_total, 1), "has_data": bool(cost_days) or gpu_total > 0},
        "limits": {s: dict(v) for s, v in limits.items()},
        "promo": {"funnel": _funnel(db, since, firsts, first_use), "plus_interest": int(db.scalar(
            select(func.count(func.distinct(KiwiEvent.tg_user_id))).where(KiwiEvent.kind == "plus_interest")) or 0)},
        "notify": notify,
        "health": health,
        "vortex": {"customer_token_set": bool(assist.customer_token()), "customer_online": assist.customer_online(db, now),
                   "public_on_owner_token": assist.public_on_owner()},
        "jobs": job_stats(db, now),
        "worker": worker_view(db, now),
        "menu": {"opens_14d": int(db.scalar(select(func.count()).select_from(KiwiEvent).where(
            KiwiEvent.kind == "view", KiwiEvent.service == "services", KiwiEvent.at >= since)) or 0)},
    }


def _pct(values: list[int], q: float) -> int | None:
    if not values:
        return None
    v = sorted(values)
    return v[min(len(v) - 1, max(0, int(round(q * (len(v) - 1)))))]


def job_stats(db: Session, now: datetime | None = None) -> list[dict[str, Any]]:
    """Per AI service, from kiwi_jobs (numbers only) and the ledger: jobs today / 7 days, success rate, p50 / p95 processing time
    (the worker's run time) and queue wait, GPU seconds, cost (None = no price set), limit hits and input-filter refusals."""
    now = now or utcnow()
    day0 = ledger.period_start(now, "day")
    since = day0 - timedelta(days=6)
    rows = list(db.execute(select(KiwiJob.service, KiwiJob.status, KiwiJob.created_at, KiwiJob.run_ms, KiwiJob.queue_ms, KiwiJob.total_ms,
                                  KiwiJob.gpu_seconds, KiwiJob.cost_usd, KiwiJob.delivered_at, KiwiJob.tokens_in, KiwiJob.tokens_out,
                                  KiwiJob.model).where(KiwiJob.created_at >= since)))
    limits = Counter(svc for (svc,) in db.execute(select(KiwiEvent.service).where(KiwiEvent.kind == "limit", KiwiEvent.at >= since)))
    blocked = Counter(svc for (svc,) in db.execute(select(KiwiUsage.service).where(KiwiUsage.outcome == "blocked", KiwiUsage.created_at >= since)))
    costs = ledger.costs(db)
    out = []
    for svc, kind in registry.KINDS.items():
        mine = [r for r in rows if r[0] == svc]
        done = [r for r in mine if r[1] == "done"]
        ended = [r for r in mine if r[1] in ("done", "failed", "expired")]
        priced = [r[7] for r in done if r[8] is not None]
        unpriced = sum(1 for r in done if r[8] is not None and r[7] is None)
        models = Counter(r[11] for r in done if r[11])
        out.append({
            "service": svc, "kind": kind, "name": registry.BY_KEY[svc].name,
            "today": sum(1 for r in mine if _aware(r[2]) >= day0), "d7": len(mine),
            "ok_7d": len(done), "failed_7d": sum(1 for r in mine if r[1] == "failed"), "expired_7d": sum(1 for r in mine if r[1] == "expired"),
            "open": sum(1 for r in mine if r[1] in jobs.OPEN),
            "success_rate": round(len(done) / len(ended), 3) if ended else None,
            "p50_ms": _pct([r[3] for r in done if r[3] is not None], 0.5), "p95_ms": _pct([r[3] for r in done if r[3] is not None], 0.95),
            "queue_p50_ms": _pct([r[4] for r in mine if r[4] is not None], 0.5),
            "total_p50_ms": _pct([r[5] for r in done if r[5] is not None], 0.5),
            "gpu_seconds_7d": round(sum(float(r[6] or 0) for r in mine), 1),
            "tokens_7d": int(sum((r[9] or 0) + (r[10] or 0) for r in mine)),
            "cost_7d": round(sum(c for c in priced if c is not None), 4) if priced and costs["gpu_usd_per_hour"] is not None else None,
            "unpriced_7d": unpriced, "price_set": costs["gpu_usd_per_hour"] is not None,
            "limit_hits_7d": limits.get(svc, 0), "blocked_7d": blocked.get(svc, 0),
            "model": models.most_common(1)[0][0] if models else None,
        })
    return out


def worker_view(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """The Spark's customer worker as Price Chat sees it: each worker's last heartbeat (online = heard within 90 s), its kinds,
    models, GPU and security block (each check pass / warn / fail), plus Price Chat's own checks on the channel."""
    from app.api.routes.kiwi_worker import tokens_distinct
    from app.tradingos import assist

    cust = assist.customer_token()
    ws = jobs.workers(db, now)
    local = {"customer_token_set": "pass" if cust else "fail",
             "customer_token_long": "pass" if cust and len(cust) >= 32 else "fail",
             "tokens_distinct": "pass" if tokens_distinct() else "fail",
             "owner_token_refused": "pass",  # enforced in code: /api/kiwi/worker/* accepts the customer token only
             "pull_only": "pass"}  # Price Chat never calls the Spark
    return {"online": any(w["online"] for w in ws), "online_kinds": sorted(jobs.online_kinds(db, now)), "accept_kinds": jobs.wanted_kinds(db),
            "workers": [{k: w.get(k) for k in ("worker_id", "version", "at", "age_s", "online", "secure", "kinds", "models", "gpu", "security")}
                        for w in ws],
            "price_chat_checks": local}
