"""Finance's automatic readings: what the server can read for itself, READ-ONLY, so the owner doesn't have to type it.

Each reading returns the same shape: status "ok" | "not_connected" (no token: says which env var to set) | "error" (the failure as
text). A failed reading is never fatal: the page shows the error and the manual cost item counts instead. Network readings are cached
CACHE_SECONDS (the page can ask for a fresh read); database readings are computed on every request (cheap, always current).

Sources:
  Hetzner Cloud API   servers, their type's monthly price at their location, primary IPv4 and floating IPs (HCLOUD_TOKEN)
  Railway GraphQL     estimatedUsage for the project (RAILWAY_API_TOKEN + RAILWAY_PROJECT_ID). Raw units only: Railway's API gives no
                      dollar figure for them, so the Railway bill stays the manual cost item (never a price computed by us)
  Vercel REST         /v1/billing/charges (FOCUS JSONL, BilledCost per day) (VERCEL_TOKEN, VERCEL_TEAM_ID)
  Solana public RPC   SOL (getBalance) and GUMMY (getTokenAccountsByOwner for the mint) per wallet (settings.solana_rpc_url)
  Coinbase            SOL/USD spot and the EUR→USD rate (public, no key)
  DEX Screener        GUMMY/USD, through app/earn/gummy_market (its own 30 s cache)
  database            ai_usage + cm_usage (AI spend), the X connector's per-day spend, Kiwi VPN payments, the Hyperliquid affiliate
                      snapshot, GUMMY welcome payouts
"""

from __future__ import annotations

import asyncio
import calendar
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.base import utcnow

log = logging.getLogger(__name__)

CACHE_SECONDS = 600
TIMEOUT = 12.0
HCLOUD = "https://api.hetzner.cloud/v1"
RAILWAY_GQL = "https://backboard.railway.com/graphql/v2"
VERCEL = "https://api.vercel.com"
COINBASE_SOL = "https://api.coinbase.com/v2/prices/SOL-USD/spot"
COINBASE_EUR = "https://api.coinbase.com/v2/exchange-rates?currency=EUR"
LAMPORTS = 1_000_000_000
RAILWAY_MEASUREMENTS = ("CPU_USAGE", "MEMORY_USAGE_GB", "NETWORK_TX_GB", "DISK_USAGE_GB")

# tests replace this with an httpx.MockTransport; None = the real network
TRANSPORT: httpx.AsyncBaseTransport | None = None
_cache: dict[str, tuple[float, Any]] = {}


def clear_cache() -> None:
    _cache.clear()


def _secret(value: Any) -> str:
    if value is None:
        return ""
    return str(value.get_secret_value() if hasattr(value, "get_secret_value") else value).strip()


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=TIMEOUT, transport=TRANSPORT, headers={"User-Agent": "PriceChat-Finance/1.0"})


def _f(v: Any) -> float | None:
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


def _err(exc: BaseException) -> str:
    """The failure as one plain line, never a token: HTTP status + the provider's short message, or the exception's type."""
    if isinstance(exc, httpx.HTTPStatusError):
        body = ""
        try:
            data = exc.response.json()
            body = str((data.get("error") or {}).get("message") if isinstance(data.get("error"), dict) else data.get("error") or data.get("message") or "")
        except Exception:  # noqa: BLE001
            body = ""
        return f"HTTP {exc.response.status_code}" + (f": {body[:160]}" if body else "")
    msg = str(exc)[:160]
    return f"{type(exc).__name__}" + (f": {msg}" if msg and isinstance(exc, ValueError) else "")


def result(key: str, label: str, status: str = "ok", **extra: Any) -> dict[str, Any]:
    return {"key": key, "label": label, "status": status, "read_at": utcnow().isoformat(), "error": None, "note": None,
            "this_month_usd": None, "last_month_usd": None, "monthly_usd": None, "basis": None, "details": {}, **extra}


def not_connected(key: str, label: str, note: str) -> dict[str, Any]:
    return result(key, label, "not_connected", note=note, read_at=None)


async def cached(name: str, fetch: Any, refresh: bool = False) -> Any:
    hit = _cache.get(name)
    if hit and not refresh and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    value = await fetch()
    _cache[name] = (time.time(), value)
    return value


# --- months -------------------------------------------------------------------------------------------------------------------


def month_starts(now: datetime | None = None) -> tuple[datetime, datetime]:
    """(start of this UTC month, start of last UTC month)."""
    now = (now or utcnow()).astimezone(timezone.utc)
    this = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    last = (this - timedelta(days=1)).replace(day=1)
    return this, last


def run_rate(this_month: float, last_month: float | None, now: datetime | None = None) -> tuple[float, str]:
    """A usage vendor's monthly figure: last month's actual when there is one, else this month so far projected to a full month."""
    if last_month and last_month > 0:
        return round(last_month, 2), "last month's actual"
    now = (now or utcnow()).astimezone(timezone.utc)
    days = calendar.monthrange(now.year, now.month)[1]
    elapsed = max(1.0, now.day - 1 + now.hour / 24)
    return round(this_month / elapsed * days, 2), "this month so far, projected to a full month"


# --- Hetzner ------------------------------------------------------------------------------------------------------------------


def _monthly_at(prices: list[dict[str, Any]], location: str) -> float | None:
    for p in prices or []:
        if p.get("location") == location:
            pm = p.get("price_monthly") or {}
            return _f(pm.get("gross")) if _f(pm.get("gross")) is not None else _f(pm.get("net"))
    return None


def _ip_price(entries: Any, ip_type: str, location: str) -> float | None:
    """/v1/pricing lists IP prices either as [{type, prices: [{location, price_monthly}]}] or as [{location, price_monthly}]."""
    for e in entries or []:
        if "prices" in e:
            if e.get("type", ip_type) == ip_type:
                got = _monthly_at(e.get("prices") or [], location)
                if got is not None:
                    return got
        elif e.get("location") == location:
            return _monthly_at([e], location)
    return None


async def _hget(c: httpx.AsyncClient, path: str, token: str, key: str | None = None) -> Any:
    out: list[Any] = []
    page = 1
    while True:
        r = await c.get(f"{HCLOUD}{path}", headers={"Authorization": f"Bearer {token}"}, params={"page": page, "per_page": 50} if key else None)
        r.raise_for_status()
        data = r.json()
        if key is None:
            return data
        out.extend(data.get(key) or [])
        nxt = (((data.get("meta") or {}).get("pagination") or {}).get("next_page"))
        if not nxt or page >= 20:
            return out
        page = int(nxt)


async def hetzner(settings: Any) -> dict[str, Any]:
    label = "Hetzner Cloud (Vortex VPN servers)"
    token = _secret(getattr(settings, "hcloud_token", None))
    if not token:
        return not_connected("hetzner", label, "Set HCLOUD_TOKEN on Railway (a Read-only Hetzner Cloud project token) to read the servers and their prices.")
    try:
        async with _client() as c:
            servers = await _hget(c, "/servers", token, "servers")
            fips = await _hget(c, "/floating_ips", token, "floating_ips")
            pricing = (await _hget(c, "/pricing", token)).get("pricing") or {}
    except Exception as exc:  # noqa: BLE001
        log.info("finance: Hetzner read failed (%s)", type(exc).__name__)
        return result("hetzner", label, "error", error=f"Couldn't read Hetzner ({_err(exc)}).", read_at=None)
    currency = str(pricing.get("currency") or "EUR").upper()
    rows, total, unknown = [], 0.0, []
    for s in servers:
        loc = str((s.get("location") or {}).get("name") or (((s.get("datacenter") or {}).get("location") or {}).get("name")) or "")
        stype = s.get("server_type") or {}
        price = _monthly_at(stype.get("prices") or [], loc)
        has_v4 = bool(((s.get("public_net") or {}).get("ipv4")))
        ipv4 = _ip_price(pricing.get("primary_ips"), "ipv4", loc) if has_v4 else 0.0
        line = None if price is None else round(price + (ipv4 or 0.0), 2)
        if line is None:
            unknown.append(str(s.get("name")))
        else:
            total += line
        rows.append({"name": s.get("name"), "type": stype.get("name"), "location": loc, "status": s.get("status"),
                     "server": price, "ipv4": ipv4 if has_v4 else None, "monthly": line})
    fip_rows = []
    for f in fips:
        loc = str((f.get("home_location") or {}).get("name") or "")
        price = _ip_price(pricing.get("floating_ips") or ([pricing["floating_ip"]] if pricing.get("floating_ip") else []), str(f.get("type") or "ipv4"), loc)
        if price is not None:
            total += price
        else:
            unknown.append(f"floating IP {f.get('name')}")
        fip_rows.append({"name": f.get("name"), "location": loc, "monthly": price})
    out = result("hetzner", label, currency=currency, monthly=round(total, 2),
                 details={"servers": rows, "floating_ips": fip_rows, "currency": currency, "unpriced": unknown},
                 basis="list price for each server's type at its location, plus IPv4 (Hetzner bills hourly up to this monthly cap)")
    if unknown:
        out["note"] = "No list price found for: " + ", ".join(unknown) + "."
    if currency == "USD":
        out["monthly_usd"] = round(total, 2)
    return out


# --- Railway ------------------------------------------------------------------------------------------------------------------


async def railway(settings: Any) -> dict[str, Any]:
    label = "Railway (backend hosting)"
    token = _secret(getattr(settings, "railway_api_token", None))
    project = str(getattr(settings, "railway_project_id", "") or "").strip()
    if not token:
        return not_connected("railway", label, "Set RAILWAY_API_TOKEN on Railway to read this cycle's estimated usage. The bill itself stays the manual Railway cost item.")
    if not project:
        return result("railway", label, "error", read_at=None, error="RAILWAY_PROJECT_ID isn't set (Railway sets it inside its own containers).")
    query = ("query($p: String!) { estimatedUsage(projectId: $p, measurements: [" + ", ".join(RAILWAY_MEASUREMENTS) + "]) "
             "{ measurement estimatedValue } }")
    try:
        async with _client() as c:
            r = await c.post(RAILWAY_GQL, json={"query": query, "variables": {"p": project}}, headers={"Authorization": f"Bearer {token}"})
            r.raise_for_status()
            data = r.json()
        if data.get("errors"):
            raise ValueError(str((data["errors"][0] or {}).get("message") or "GraphQL error"))
        rows = (data.get("data") or {}).get("estimatedUsage") or []
    except Exception as exc:  # noqa: BLE001
        log.info("finance: Railway read failed (%s)", type(exc).__name__)
        return result("railway", label, "error", read_at=None, error=f"Couldn't read Railway ({_err(exc)}).")
    usage = {str(x.get("measurement")): _f(x.get("estimatedValue")) for x in rows}
    return result("railway", label, details={"estimated_usage": usage},
                  note="Raw units for this billing cycle (Railway's API gives no dollar figure for them): the monthly amount is the Railway cost item.")


# --- Vercel -------------------------------------------------------------------------------------------------------------------


async def vercel(settings: Any, now: datetime | None = None) -> dict[str, Any]:
    label = "Vercel (website and admin)"
    token = _secret(getattr(settings, "vercel_token", None))
    if not token:
        return not_connected("vercel", label, "Set VERCEL_TOKEN (and VERCEL_TEAM_ID) on Railway to read Vercel's billed charges.")
    now = now or utcnow()
    this, last = month_starts(now)
    params = {"from": last.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "to": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")}
    team = str(getattr(settings, "vercel_team_id", "") or "").strip()
    if team:
        params["teamId"] = team
    try:
        async with _client() as c:
            r = await c.get(f"{VERCEL}/v1/billing/charges", params=params, headers={"Authorization": f"Bearer {token}"})
            if r.status_code == 404:  # "not enabled for this team, or no billing costs in the range"
                lines: list[str] = []
            else:
                r.raise_for_status()
                lines = r.text.splitlines()
    except Exception as exc:  # noqa: BLE001
        log.info("finance: Vercel read failed (%s)", type(exc).__name__)
        return result("vercel", label, "error", read_at=None, error=f"Couldn't read Vercel ({_err(exc)}).")
    this_m, last_m, by_service = 0.0, 0.0, {}
    this_key, last_key = this.strftime("%Y-%m"), last.strftime("%Y-%m")
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        cost = _f(row.get("BilledCost")) or 0.0
        month = str(row.get("ChargePeriodStart") or "")[:7]
        if month == this_key:
            this_m += cost
            name = str(row.get("ServiceName") or "Other")
            by_service[name] = round(by_service.get(name, 0.0) + cost, 4)
        elif month == last_key:
            last_m += cost
    monthly, basis = run_rate(this_m, last_m, now)
    return result("vercel", label, this_month_usd=round(this_m, 2), last_month_usd=round(last_m, 2), monthly_usd=monthly, basis=basis,
                  details={"this_month_by_service": dict(sorted(by_service.items(), key=lambda kv: -kv[1])[:8])},
                  note=None if lines else "Vercel reported no billed charges for these two months (a Hobby team has none).")


# --- prices -------------------------------------------------------------------------------------------------------------------


async def prices() -> dict[str, Any]:
    """USD prices for SOL and GUMMY and the EUR→USD rate. A price that couldn't be read is None (its value isn't counted, never guessed)."""
    out: dict[str, Any] = {"SOL": None, "GUMMY": None, "EUR": None, "USD": 1.0, "USDT": 1.0, "errors": []}
    async with _client() as c:
        async def sol() -> None:
            r = await c.get(COINBASE_SOL)
            r.raise_for_status()
            out["SOL"] = _f((r.json().get("data") or {}).get("amount"))

        async def eur() -> None:
            r = await c.get(COINBASE_EUR)
            r.raise_for_status()
            out["EUR"] = _f(((r.json().get("data") or {}).get("rates") or {}).get("USD"))

        for name, job in (("SOL/USD", sol), ("EUR/USD", eur)):
            try:
                await job()
            except Exception as exc:  # noqa: BLE001
                out["errors"].append(f"{name}: {_err(exc)}")
    try:
        from app.earn import gummy_market

        m = await gummy_market.market(TRANSPORT)
        out["GUMMY"] = _f(m.get("price_usd")) if m and not m.get("stale") else None
        if out["GUMMY"] is None:
            out["errors"].append("GUMMY/USD: no fresh DEX Screener price")
    except Exception as exc:  # noqa: BLE001
        out["errors"].append(f"GUMMY/USD: {_err(exc)}")
    out["read_at"] = utcnow().isoformat()
    return out


# --- Solana -------------------------------------------------------------------------------------------------------------------


async def _rpc(c: httpx.AsyncClient, url: str, method: str, params: list[Any]) -> Any:
    r = await c.post(url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    r.raise_for_status()
    data = r.json()
    if "error" in data:
        raise ValueError(str((data["error"] or {}).get("message") or "RPC error")[:120])
    return data.get("result")


async def wallet_balance(address: str, rpc_url: str) -> dict[str, Any]:
    """SOL and GUMMY held by one public address. Read-only: two JSON-RPC reads, no key involved."""
    from app.members.gummy_welcome import MINT

    try:
        async with _client() as c:
            lamports = await _rpc(c, rpc_url, "getBalance", [address, {"commitment": "confirmed"}])
            accounts = await _rpc(c, rpc_url, "getTokenAccountsByOwner", [address, {"mint": MINT}, {"encoding": "jsonParsed", "commitment": "confirmed"}])
    except Exception as exc:  # noqa: BLE001
        return {"sol": None, "gummy": None, "read_at": None, "error": f"Couldn't read the balance ({_err(exc)})."}
    sol = (_f((lamports or {}).get("value")) if isinstance(lamports, dict) else _f(lamports)) or 0.0
    gummy = 0.0
    for acc in (accounts or {}).get("value") or []:
        amt = ((((acc.get("account") or {}).get("data") or {}).get("parsed") or {}).get("info") or {}).get("tokenAmount") or {}
        gummy += _f(amt.get("uiAmount")) or 0.0
    return {"sol": round(sol / LAMPORTS, 9), "gummy": gummy, "read_at": utcnow().isoformat(), "error": None}


async def balances(addresses: list[str], rpc_url: str, refresh: bool = False) -> dict[str, dict[str, Any]]:
    async def one(a: str) -> tuple[str, dict[str, Any]]:
        return a, await cached(f"sol:{a}", lambda: wallet_balance(a, rpc_url), refresh)

    return dict(await asyncio.gather(*(one(a) for a in addresses)))


# --- database readings --------------------------------------------------------------------------------------------------------


def ai_spend(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """AI spend from the shared ledger (ai_usage: finished calls, done or failed, never open reservations) plus the Committee's own
    ledger (cm_usage). Call sites not yet routed through the ledger (app/intel/ledger.py TODO) aren't in it: the Anthropic console is
    the full bill."""
    from app.models.committee import CmUsage
    from app.models.intel import AiUsage

    this, last = month_starts(now)
    tk, lk = this.strftime("%Y-%m"), last.strftime("%Y-%m")

    def ledger(prefix: str) -> list[tuple[str, float]]:
        return [(str(p), float(c or 0)) for p, c in db.execute(
            select(AiUsage.purpose, func.sum(AiUsage.cost_usd)).where(AiUsage.day.like(f"{prefix}-%"), AiUsage.status != "reserved")
            .group_by(AiUsage.purpose)).all()]

    def committee(prefix: str) -> float:
        return float(db.scalar(select(func.sum(CmUsage.cost_usd)).where(CmUsage.day.like(f"{prefix}-%"))) or 0.0)

    this_rows, last_rows = ledger(tk), ledger(lk)
    cm_this, cm_last = committee(tk), committee(lk)
    by_purpose: dict[str, dict[str, float]] = {}
    for p, c in this_rows:
        by_purpose.setdefault(p, {"this_month": 0.0, "last_month": 0.0})["this_month"] = round(c, 4)
    for p, c in last_rows:
        by_purpose.setdefault(p, {"this_month": 0.0, "last_month": 0.0})["last_month"] = round(c, 4)
    if cm_this or cm_last:
        by_purpose["committee"] = {"this_month": round(cm_this, 4), "last_month": round(cm_last, 4)}
    t = sum(c for _, c in this_rows) + cm_this
    lm = sum(c for _, c in last_rows) + cm_last
    monthly, basis = run_rate(t, lm, now)
    return result("ai", "AI (Anthropic / OpenAI calls on the ledger)", this_month_usd=round(t, 2), last_month_usd=round(lm, 2),
                  monthly_usd=monthly, basis=basis,
                  details={"by_purpose": dict(sorted(by_purpose.items(), key=lambda kv: -kv[1]["this_month"]))},
                  note="Only calls recorded on the AI ledger (ai_usage) and the Committee's ledger; some writers aren't on it yet, so the provider console is the full bill.")


def x_spend(db: Session, settings: Any, now: datetime | None = None) -> dict[str, Any]:
    """X API spend: the per-day estimates the X connector records before every request (app/social/budget.py; 62 days kept)."""
    from app.models.social_intel import ConnectorState
    from app.models.enums import Platform

    state = db.scalar(select(ConnectorState).where(ConnectorState.platform == Platform.X))
    usage = {k: v for k, v in ((state.usage if state else None) or {}).items() if not str(k).startswith("_")}
    this, last = month_starts(now)
    tk, lk = this.strftime("%Y-%m"), last.strftime("%Y-%m")
    t = sum(float((v or {}).get("cost") or 0) for k, v in usage.items() if k.startswith(tk))
    lm = sum(float((v or {}).get("cost") or 0) for k, v in usage.items() if k.startswith(lk))
    w = sum(float((v or {}).get("write_cost") or 0) for k, v in usage.items() if k.startswith(tk))
    monthly, basis = run_rate(t, lm, now)
    return result("x", "X API (pay per use)", this_month_usd=round(t, 2), last_month_usd=round(lm, 2), monthly_usd=monthly, basis=basis,
                  details={"this_month_posting_usd": round(w, 2), "daily_cap_usd": getattr(settings, "x_daily_budget_usd", None),
                           "monthly_cap_usd": getattr(settings, "x_monthly_budget_usd", None)},
                  note="Price Chat's own estimate per request (X doesn't report charges through its API); the X console has the bill.")


def kiwi_revenue(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """Kiwi VPN payments credited (NOWPayments / Stripe rows), by the month they were credited. USDT paid by hand outside these
    providers isn't recorded here."""
    from app.models.vpn import VpnPayment

    this, last = month_starts(now)

    def total(start: datetime, end: datetime | None) -> tuple[float, int]:
        q = select(func.sum(VpnPayment.paid_usd), func.count()).where(VpnPayment.paid_usd > 0, VpnPayment.credited_at >= start)
        if end is not None:
            q = q.where(VpnPayment.credited_at < end)
        s, n = db.execute(q).one()
        return round(float(s or 0), 2), int(n or 0)

    t, tn = total(this, None)
    lm, ln = total(last, this)
    all_s, all_n = db.execute(select(func.sum(VpnPayment.paid_usd), func.count()).where(VpnPayment.paid_usd > 0)).one()
    return result("kiwi_revenue", "Vortex VPN payments received", this_month_usd=t, last_month_usd=lm,
                  details={"this_month_payments": tn, "last_month_payments": ln, "all_time_usd": round(float(all_s or 0), 2), "all_time_payments": int(all_n or 0)},
                  note="Payments recorded through NOWPayments or Stripe. USDT received by hand isn't recorded here: add it as a note.")


def affiliate(db: Session) -> dict[str, Any]:
    """The Hyperliquid referral wallet's latest hourly snapshot (tradingbot.affiliate job)."""
    from app.models.tradingbot import TbAffiliateSnapshot

    row = db.scalar(select(TbAffiliateSnapshot).order_by(TbAffiliateSnapshot.created_at.desc()).limit(1))
    if row is None:
        return not_connected("hyperliquid", "Hyperliquid referral rewards", "No affiliate snapshot yet (the tradingbot.affiliate job records one hourly).")
    d = row.data or {}
    return result("hyperliquid", "Hyperliquid referral rewards", read_at=row.created_at.isoformat(),
                  details={k: d.get(k) for k in ("code", "n_referrals", "volume", "rewarded_to_us", "claimed", "unclaimed")},
                  note="Rewards Hyperliquid reports for the referral wallet (USDC), cumulative.")


def gummy_payouts(db: Session) -> dict[str, Any]:
    """GUMMY welcome tokens marked sent (FULFILLED claims x the configured amount), plus those approved and waiting."""
    from app.models.exchange import ExSetting
    from app.models.rewards import RewardClaim

    st = db.get(ExSetting, "gummy_welcome")
    amount = float((((st.value or {}).get("config") or {}).get("amount") or 100) if st else 100)
    counts = dict(db.execute(select(RewardClaim.status, func.count()).where(RewardClaim.reward_key == "gummy_welcome")
                             .group_by(RewardClaim.status)).all())
    sent, approved = int(counts.get("FULFILLED", 0)), int(counts.get("APPROVED", 0))
    return result("gummy_welcome", "GUMMY welcome payouts", details={"sent_claims": sent, "sent_gummy": sent * amount,
                  "approved_claims": approved, "approved_gummy": approved * amount, "amount_each": amount},
                  note="Sent by hand from the treasury and recorded in Rank rewards › GUMMY welcome.")
