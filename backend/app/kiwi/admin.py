"""Admin › Kiwi Services: one report from real rows only, and the settings Admin can change. The one estimate (operating cost,
estimate()) shows its formula and says which inputs are defaults.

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
from app.kiwi import jobs, launch, ledger, registry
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
            "ai_services": sorted(registry.KINDS),  # run on the customer worker: Preview first, then public with confirmation
            "allowances": ledger.allowances(db, data), "tiers": {k: {"name": v["name"], "active": v["active"], "entitlement": v["entitlement"]}
                                                                 for k, v in ledger.TIERS.items()},
            "costs": ledger.costs(db, data), "vpn_cost_per_gb": ledger.vpn_cost_per_gb(db), "rest_days": promo.rest_days(db),
            "promo_every_days": promo.every_days(db), "promo_mode": promo.mode(), "launch": launch.progress(db),
            "prices": ledger.prices(data), "charging": False}  # prices are a plan on paper: nothing in Kiwi Services can charge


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


def promo_log(db: Session, since: datetime) -> list[dict[str, Any]]:
    """Every promotion that really went out (the event is written after Telegram accepted it), newest first, with what followed in the
    24 hours after it: people who opened Kiwi Services from a promotion, and members who activated an account. The owner, testers and
    review seats are not counted."""
    from app.vpn import launch

    skip = {int(x) for x in launch.internal(db)["tg"]}
    posts = list(db.execute(select(KiwiEvent.at, KiwiEvent.service, KiwiEvent.src).where(KiwiEvent.kind == "promo_post", KiwiEvent.at >= since)
                            .order_by(KiwiEvent.at.desc())))
    rows = [(k, _aware(at), int(u)) for k, at, u, src in db.execute(select(KiwiEvent.kind, KiwiEvent.at, KiwiEvent.tg_user_id, KiwiEvent.src).where(
        KiwiEvent.kind.in_(("click", "registered")), KiwiEvent.at >= since, KiwiEvent.tg_user_id.is_not(None)))
        if int(u) not in skip and (k == "registered" or src in ("promo", "ai"))]
    out = []
    for at, slot, mode in posts:
        a = _aware(at)
        after = [(k, u) for k, t, u in rows if a <= t < a + timedelta(days=1)]
        out.append({"at": a.isoformat(), "slot": slot, "mode": mode, "opened": len({u for k, u in after if k == "click"}),
                    "activated": len({u for k, u in after if k == "registered"})})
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
        "promo": {"posts": promo_log(db, since), "funnel": _funnel(db, since, firsts, first_use), "plus_interest": int(db.scalar(
            select(func.count(func.distinct(KiwiEvent.tg_user_id))).where(KiwiEvent.kind == "plus_interest")) or 0)},
        "notify": notify,
        "health": health,
        "vortex": {"customer_token_set": bool(assist.customer_token()), "customer_online": assist.customer_online(db, now),
                   "public_on_owner_token": assist.public_on_owner()},
        "jobs": job_stats(db, now),
        "worker": worker_view(db, now),
        "ops": ops(db, now),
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
            "canceled_7d": sum(1 for r in mine if r[1] == "canceled"),  # the person cancelled while queued: not a failure
            "open": sum(1 for r in mine if r[1] in jobs.OPEN),
            "success_rate": round(len(done) / len(ended), 3) if ended else None,
            "p50_ms": _pct([r[3] for r in done if r[3] is not None], 0.5), "p95_ms": _pct([r[3] for r in done if r[3] is not None], 0.95),
            "queue_p50_ms": _pct([r[4] for r in mine if r[4] is not None], 0.5),
            "total_p50_ms": _pct([r[5] for r in done if r[5] is not None], 0.5),
            "total_p95_ms": _pct([r[5] for r in done if r[5] is not None], 0.95),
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
            "workers": [{k: w.get(k) for k in ("worker_id", "version", "at", "age_s", "online", "secure", "kinds", "models", "gpu", "security", "resources")}
                        for w in ws],
            "price_chat_checks": local}


# --- operations: demand, queue, failures, timings, GPU, cost estimate, KiwiVPN usage ------------------------------------------------

OPS_DAYS = 14
FAIL_DAYS = 7
OPEN_LIST = 50
RECENT_FAILURES = 10
REFUSED = ("limited", "blocked")  # refused at the door (allowance / input filter): a request, but no job was made
# The operating-cost estimate's inputs when Admin hasn't set them (ledger.COST_KEYS). ASSUMPTIONS, always shown as "default":
ESTIMATE_DEFAULTS: dict[str, float] = {
    "spark_load_watts": 200.0,  # the DGX Spark's draw while a job runs (its power adapter is rated 240 W)
    "spark_idle_watts": 40.0,  # its draw when idle, around the clock (shared with the owner's own Vortex work)
    "usd_per_kwh": 0.15,  # electricity price
}
HOURS_PER_MONTH = 730.0  # 365 × 24 / 12


def _day_key(v: Any) -> str:
    """func.date(...) is a date on Postgres and a 'YYYY-MM-DD' string on SQLite."""
    return v.isoformat() if hasattr(v, "isoformat") else str(v)[:10]


def _vpn_servers_month(db: Session) -> dict[str, Any]:
    """The VPN servers' monthly cost, never invented: Admin's own figure here (costs.vpn_server_usd_month) if set, else the active
    USD monthly "VPN servers" items in Admin › Finance, else the Hetzner list prices the repo records (Finance's seeds)."""
    from app.finance import service as finance
    from app.models.finance import FinCost

    c = ledger.costs(db)
    if c["vpn_server_usd_month"] is not None:
        return {"usd": round(c["vpn_server_usd_month"], 2), "source": "your figure (Vortex AI Services settings)", "default": False, "items": []}
    rows = list(db.execute(select(FinCost.vendor, FinCost.amount, FinCost.currency).where(
        FinCost.category == "vpn_servers", FinCost.status == "active", FinCost.cadence == "monthly", FinCost.amount.is_not(None))))
    usd = [(v, float(a)) for v, a, cur in rows if cur in ("USD", "USDT")]
    if usd:
        skipped = len(rows) - len(usd)
        return {"usd": round(sum(a for _, a in usd), 2), "default": False, "items": [{"name": v, "usd": a} for v, a in usd],
                "source": "Admin › Finance (VPN servers)" + (f"; {skipped} non-USD item(s) not counted" if skipped else "")}
    seeds = [(s[1], float(s[4])) for s in finance.SEEDS if s[2] == "vpn_servers" and s[4] is not None and s[5] == "USD"]
    return {"usd": round(sum(a for _, a in seeds), 2), "default": True, "items": [{"name": v, "usd": a} for v, a in seeds],
            "source": f"default: Hetzner list prices recorded in the repo ({finance.SRC_HETZNER}); hel1 also carries your personal VPN"}


def estimate(db: Session, gpu_seconds_month: float, done_month: int, now: datetime) -> dict[str, Any]:
    """Estimated operating cost this month, formula shown:
    GPU work = GPU-seconds this month (as the worker reported) × load watts ÷ 3,600,000 (→ kWh) × $ per kWh
    Spark baseline = idle watts × 730 h ÷ 1000 × $ per kWh (a full month)
    VPN servers = monthly price (Admin figure / Finance / repo default)
    total = GPU work + Spark baseline + VPN servers. Each input says whether it is Admin's value or a default."""
    c = ledger.costs(db)
    inputs = {k: {"value": c[k] if c[k] is not None else d, "default": c[k] is None} for k, d in ESTIMATE_DEFAULTS.items()}
    w_load, w_idle, kwh = (inputs[k]["value"] for k in ("spark_load_watts", "spark_idle_watts", "usd_per_kwh"))
    gpu_kwh = gpu_seconds_month * w_load / 3_600_000
    gpu_usd = gpu_kwh * kwh
    base_kwh = w_idle * HOURS_PER_MONTH / 1000
    base_usd = base_kwh * kwh
    vpn = _vpn_servers_month(db)
    total = gpu_usd + base_usd + vpn["usd"]
    return {
        "month": now.strftime("%Y-%m"), "inputs": inputs, "uses_defaults": any(v["default"] for v in inputs.values()) or vpn["default"],
        "lines": [
            {"key": "gpu", "label": "GPU work (this month so far)", "usd": round(gpu_usd, 4),
             "formula": f"{gpu_seconds_month:,.1f} GPU-s × {w_load:g} W ÷ 3,600,000 = {gpu_kwh:.4f} kWh × ${kwh:g}/kWh"},
            {"key": "spark_baseline", "label": "Spark baseline (full month)", "usd": round(base_usd, 2),
             "formula": f"{w_idle:g} W × {HOURS_PER_MONTH:g} h ÷ 1000 = {base_kwh:.1f} kWh × ${kwh:g}/kWh"},
            {"key": "vpn_servers", "label": "VPN servers (full month)", "usd": vpn["usd"], "formula": vpn["source"], "default": vpn["default"],
             "items": vpn["items"]},
        ],
        "total_usd": round(total, 2),
        "gpu_usd_per_job": round(gpu_usd / done_month, 5) if done_month else None,
    }


def _vpn_usage(db: Session, now: datetime) -> dict[str, Any]:
    """KiwiVPN as customers use it: registered accounts, accounts active by real traffic (vpn_active_days: written by the sync from
    handshakes / bytes), and this month's GB per account against the monthly allowance (Admin's cap, else the 50 GB the bot states)."""
    from app.models.vpn import VpnAccount, VpnBrowser, VpnDevice
    from app.vpn import launch
    from app.vpn import service as vpn
    from app.vpn import tg as vtg

    month = vpn._month(now)  # noqa: SLF001 - the VPN's own month key
    skip = launch.internal(db, now)["accounts"]  # the owner, testers and review seats: not customers
    per: dict[int, int] = defaultdict(int)
    for model in (VpnDevice, VpnBrowser):
        q = (select(model.account_id, func.sum(model.rx_bytes + model.tx_bytes)).join(VpnAccount, VpnAccount.id == model.account_id)
             .where(model.usage_month == month, VpnAccount.is_owner.is_(False), VpnAccount.member_id.is_not(None)).group_by(model.account_id))
        for aid, n in db.execute(q):
            if int(aid) not in skip:
                per[int(aid)] += int(n or 0)
    cap = vpn.settings(db).monthly_cap_gb
    allowance = cap if cap > 0 else vtg.DEFAULT_CAP_GB
    gbs = sorted((b / ledger.GB for b in per.values() if b > 0), reverse=True)
    return {
        "registered": launch.registered(db)["accounts"],
        "active": {"d1": launch.active_users(db, 1, now), "d7": launch.active_users(db, 7, now), "d30": launch.active_users(db, 30, now)},
        "connected_now": launch.connected_now(db, now),
        "month": month, "month_gb": round(sum(per.values()) / ledger.GB, 2), "allowance_gb": allowance, "cap_set": cap > 0,
        "accounts_with_traffic": len(gbs), "median_gb": round(gbs[len(gbs) // 2], 2) if gbs else None,
        "top_gb": [round(g, 2) for g in gbs[:5]],
        "over_80pct": sum(1 for g in gbs if g >= 0.8 * allowance), "at_allowance": sum(1 for g in gbs if g >= allowance),
    }


def ops(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """Everything Admin needs to run the AI services, each number from stored rows (definitions in the keys' comments):
    active: distinct members with genuine use (a finished result, or real VPN traffic) on the last 1 / 7 / 30 UTC days, also split
            into AI services and KiwiVPN. Opening a menu never counts.
    requests: per service per UTC day = jobs submitted (kiwi_jobs, any outcome) + requests refused at the door (ledger outcome
            limited / blocked: no job was made).
    queue: every open job (queued / paused for the owner / leased) with its age.
    failures (7 days): failed (the worker answered not-ok, or the lease was lost twice) and expired (no worker claimed it in 5 min),
            by reason; rate = (failed + expired) / (done + failed + expired). Cancellations (the person cancelled a queued job) are
            not failures: counted on their own ("canceled") and left out of the rate.
    timings (7 days, finished jobs): p50 / p95 of the worker's run time and of the end-to-end time (request -> result).
    gpu: GPU-seconds the worker reported per job; memory = the worker's heartbeats (latest, and the daily peak).
    estimate: see estimate()."""
    now = now or utcnow()
    today = now.astimezone(timezone.utc).date()
    day0 = ledger.period_start(now, "day")
    since14 = day0 - timedelta(days=OPS_DAYS - 1)
    since7 = day0 - timedelta(days=FAIL_DAYS - 1)
    month0 = ledger.period_start(now, "month")
    days = [(since14 + timedelta(days=i)).date().isoformat() for i in range(OPS_DAYS)]

    # active users, one pass over 30 days of genuine-use rows
    act: dict[str, dict[str, set[int]]] = {w: {"any": set(), "ai": set(), "vpn": set()} for w in ("d1", "d7", "d30")}
    for d, m, s in ledger.active_rows(db, today - timedelta(days=29)):
        age = (today - d).days
        for w, n in (("d1", 1), ("d7", 7), ("d30", 30)):
            if age < n:
                act[w]["any"].add(m)
                act[w]["vpn" if s == "vpn" else "ai"].add(m)
    active = {w: {k: len(v) for k, v in per.items()} for w, per in act.items()}

    # requests per service per day (SQL GROUP BY)
    req: dict[str, dict[str, dict[str, int]]] = defaultdict(lambda: defaultdict(lambda: {"jobs": 0, "refused": 0}))
    jday = func.date(KiwiJob.created_at)
    for svc, d, n in db.execute(select(KiwiJob.service, jday, func.count()).where(KiwiJob.created_at >= since14).group_by(KiwiJob.service, jday)):
        req[svc][_day_key(d)]["jobs"] += int(n)
    uday = func.date(KiwiUsage.created_at)
    for svc, d, n in db.execute(select(KiwiUsage.service, uday, func.count()).where(KiwiUsage.created_at >= since14, KiwiUsage.outcome.in_(REFUSED))
                                .group_by(KiwiUsage.service, uday)):
        req[svc][_day_key(d)]["refused"] += int(n)
    services = [s for s in registry.TOOLS if s in registry.KINDS or s in req]
    requests = []
    for s in services:
        per = [req[s][d]["jobs"] + req[s][d]["refused"] for d in days] if s in req else [0] * OPS_DAYS
        requests.append({"service": s, "name": registry.BY_KEY[s].name, "per_day": per, "total": sum(per), "today": per[-1],
                         "refused": sum(req[s][d]["refused"] for d in days) if s in req else 0})
    requests.sort(key=lambda r: (-r["total"], registry.TOOLS.index(r["service"])))

    # the queue: open jobs with their age
    counts = {st: int(n) for st, n in db.execute(select(KiwiJob.status, func.count()).where(KiwiJob.status.in_(jobs.OPEN)).group_by(KiwiJob.status))}
    open_rows = []
    for jid, svc, st, created, leased, until, att, wid in db.execute(
            select(KiwiJob.id, KiwiJob.service, KiwiJob.status, KiwiJob.created_at, KiwiJob.leased_at, KiwiJob.lease_until, KiwiJob.attempts,
                   KiwiJob.worker_id).where(KiwiJob.status.in_(jobs.OPEN)).order_by(KiwiJob.created_at).limit(OPEN_LIST)):
        open_rows.append({"id": jid[:8], "service": svc, "status": st, "age_s": round((now - _aware(created)).total_seconds()),
                          "running_s": round((now - _aware(leased)).total_seconds()) if st == "leased" and leased else None,
                          "lease_left_s": round((_aware(until) - now).total_seconds()) if until else None, "attempts": att, "worker_id": wid})
    queue = {"queued": counts.get("queued", 0), "paused": counts.get("paused", 0), "running": counts.get("leased", 0), "jobs": open_rows,
             "oldest_queued_s": max((r["age_s"] for r in open_rows if r["status"] == "queued"), default=None),
             "oldest_running_s": max((r["running_s"] or 0 for r in open_rows if r["status"] == "leased"), default=None)}

    # failures (7 days)
    by_status: dict[str, int] = defaultdict(int)
    for st, n in db.execute(select(KiwiJob.status, func.count()).where(KiwiJob.created_at >= since7).group_by(KiwiJob.status)):
        by_status[st] += int(n)
    reasons = [{"service": svc, "status": st, "error": err or "unknown", "count": int(n)} for svc, st, err, n in db.execute(
        select(KiwiJob.service, KiwiJob.status, KiwiJob.error, func.count()).where(KiwiJob.created_at >= since7, KiwiJob.status.in_(("failed", "expired")))
        .group_by(KiwiJob.service, KiwiJob.status, KiwiJob.error))]
    reasons.sort(key=lambda r: -r["count"])
    recent = [{"at": _aware(fin or cr).isoformat(), "service": svc, "status": st, "error": err or "unknown", "attempts": att, "worker_id": wid}
              for svc, st, err, fin, cr, att, wid in db.execute(
                  select(KiwiJob.service, KiwiJob.status, KiwiJob.error, KiwiJob.finished_at, KiwiJob.created_at, KiwiJob.attempts, KiwiJob.worker_id)
                  .where(KiwiJob.status.in_(("failed", "expired"))).order_by(KiwiJob.created_at.desc()).limit(RECENT_FAILURES))]
    ended = by_status["done"] + by_status["failed"] + by_status["expired"]
    failures = {"days": FAIL_DAYS, "done": by_status["done"], "failed": by_status["failed"], "expired": by_status["expired"],
                "canceled": by_status["canceled"],  # not a failure: shown on its own, outside the rate
                "other": {k: v for k, v in by_status.items() if k not in ("done", "failed", "expired", "canceled", *jobs.OPEN)},
                "rate": round((by_status["failed"] + by_status["expired"]) / ended, 4) if ended else None, "reasons": reasons, "recent": recent}

    # processing time (7 days, finished jobs)
    run_ms, total_ms = [], []
    for r, t in db.execute(select(KiwiJob.run_ms, KiwiJob.total_ms).where(KiwiJob.status == "done", KiwiJob.created_at >= since7)):
        if r is not None:
            run_ms.append(r)
        if t is not None:
            total_ms.append(t)
    timings = {"done": by_status["done"], "run_p50_ms": _pct(run_ms, 0.5), "run_p95_ms": _pct(run_ms, 0.95),
               "total_p50_ms": _pct(total_ms, 0.5), "total_p95_ms": _pct(total_ms, 0.95)}

    # GPU, as the worker reported it
    def gsum(since: datetime) -> float:
        return float(db.scalar(select(func.coalesce(func.sum(KiwiJob.gpu_seconds), 0)).where(KiwiJob.created_at >= since)) or 0)

    gpu_per_day = {_day_key(d): float(v or 0) for d, v in db.execute(select(jday, func.sum(KiwiJob.gpu_seconds)).where(KiwiJob.created_at >= since14)
                                                                      .group_by(jday))}
    rep = {bool(k): int(n) for k, n in db.execute(select(KiwiJob.gpu_seconds > 0, func.count()).where(
        KiwiJob.status == "done", KiwiJob.created_at >= month0).group_by(KiwiJob.gpu_seconds > 0))}
    done_month = rep.get(True, 0) + rep.get(False, 0)
    ws = jobs.workers(db, now)
    latest = next((w.get("gpu") for w in ws if isinstance(w.get("gpu"), dict)), None) or {}
    peaks = jobs.mem_peaks(db)
    gpu_month = gsum(month0)
    gpu = {"today_s": round(gsum(day0), 1), "d7_s": round(gsum(since7), 1), "month_s": round(gpu_month, 1),
           "per_day": [round(gpu_per_day.get(d, 0.0), 1) for d in days],
           "jobs_reported": rep.get(True, 0), "jobs_not_reported": rep.get(False, 0),
           "name": latest.get("name"), "mem_used_mb": latest.get("mem_used_mb"), "mem_total_mb": latest.get("mem_total_mb") or None,
           "util_pct": latest.get("util_pct"),
           "mem_peak_today_mb": peaks.get(today.isoformat()),
           "mem_peak_7d_mb": max((v for d, v in peaks.items() if d >= since7.date().isoformat()), default=None)}

    hb = ws[0] if ws else None
    return {
        "generated_at": now.isoformat(), "days": days,
        "active": active, "requests": requests, "queue": queue, "failures": failures, "timings": timings, "gpu": gpu,
        "estimate": estimate(db, gpu_month, done_month, now),
        "vpn": _vpn_usage(db, now),
        "worker": {"ever": hb is not None, "last_at": hb.get("at") if hb else None, "age_s": hb.get("age_s") if hb else None,
                   "online": bool(hb and hb["online"]), "secure": bool(hb and hb["secure"]), "kinds_online": sorted(jobs.online_kinds(db, now))},
    }
