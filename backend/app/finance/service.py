"""Finance: cost items, tracked wallets and the summary the Admin page opens on.

Cost items are what the owner pays for, kept by hand (add / edit / cancel). The first visit adds the services the repo itself records
(SEEDS), with the amounts the repo's docs state and amount None where they state none: the page then says "set the amount". A price is
never guessed. Each seed has a seed_key, so a seed the owner deletes never comes back.

The monthly run-rate normalises each active item to a month (yearly / 12, usage = the owner's typical month, one-off not counted).
When an item's automatic reading works (Hetzner servers, Vercel charges, AI and X spend), that reading's figure counts instead of the
items it covers, once: nothing is counted twice. Amounts in EUR, SOL or GUMMY count at the live rate; without a rate the item is
listed as "not counted" rather than converted at a made-up one."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.finance import readings as rd
from app.members import solana
from app.models.exchange import ExSetting
from app.models.finance import FinCost, FinWallet

CATEGORIES = {"hosting": "Hosting", "vpn_servers": "VPN servers", "ai": "AI", "apis": "APIs", "subscriptions": "Subscriptions",
              "domains": "Domains", "app_stores": "App stores", "crypto": "Crypto", "other": "Other"}
PROJECTS = {"price_chat": "Price Chat", "kiwi_vpn": "Vortex VPN", "gummy": "GUMMY", "shared": "Shared"}
CURRENCIES = ("USD", "EUR", "USDT", "SOL", "GUMMY")
CADENCES = {"monthly": "Monthly", "yearly": "Yearly", "one_off": "One-off", "usage": "Usage"}
STATUSES = ("active", "cancelled")
READINGS = {"": "None", "hetzner": "Hetzner Cloud API", "railway": "Railway API", "vercel": "Vercel billing API", "ai": "AI ledger",
            "x": "X spend ledger", "gummy_welcome": "GUMMY welcome payouts"}
# readings that replace the items they cover in the run-rate (railway gives raw units only; gummy_welcome is a payout count)
RUN_RATE_READINGS = ("hetzner", "vercel", "ai", "x")
# where a live reading is counted when no active item names it any more
READING_HOME = {"hetzner": ("kiwi_vpn", "vpn_servers"), "vercel": ("price_chat", "hosting"), "ai": ("shared", "ai"), "x": ("price_chat", "apis")}
SEEDED_KEY = "finance.seeded"
RENEWAL_DAYS = 30

SRC_HETZNER = "docs/hardening/SECOND-PROVIDER.md §2 (Hetzner API, 2026-11-14)"

# (seed_key, vendor, category, project, amount, currency, cadence, reading, billing_url, notes). Amounts only where the repo states one.
SEEDS: tuple[tuple[str, str, str, str, float | None, str, str, str, str, str], ...] = (
    ("railway", "Railway", "hosting", "price_chat", None, "USD", "usage", "railway", "https://railway.com/account/billing",
     "Backend service \"api\", its database and the private backup bucket. Set the amount from the Railway bill."),
    ("vercel", "Vercel", "hosting", "price_chat", None, "USD", "monthly", "vercel", "https://vercel.com/account/billing",
     "Frontend project \"pricechat\" (website + Admin); DNS for pricechat.live and vpn.pricechat.live."),
    ("hetzner_hel1", "Hetzner Cloud: hel1 (ubuntu-2gb-hel1-1)", "vpn_servers", "kiwi_vpn", 15.09, "USD", "monthly", "hetzner",
     "https://console.hetzner.cloud/", f"cpx12 $10.99 + IPv4 $0.60 + floating IPv4 $3.50. Also the owner's personal VPN (wg0). Source: {SRC_HETZNER}."),
    ("hetzner_fsn1", "Hetzner Cloud: fsn1 (ubuntu-1gb-fsn1-1)", "vpn_servers", "kiwi_vpn", 8.09, "USD", "monthly", "hetzner",
     "https://console.hetzner.cloud/", f"cpx02 $7.49 + IPv4 $0.60. Source: {SRC_HETZNER}."),
    ("hetzner_ash1", "Hetzner Cloud: ash1 (kiwi-ash1)", "vpn_servers", "kiwi_vpn", 21.09, "USD", "monthly", "hetzner",
     "https://console.hetzner.cloud/", f"cpx11 $20.49 + IPv4 $0.60. Source: {SRC_HETZNER}."),
    ("anthropic", "Anthropic (Claude API)", "ai", "shared", None, "USD", "usage", "ai", "https://console.anthropic.com/settings/billing",
     "News Desk, Terminal, Intelligence, Committee. Hard cap $3/day on the AI ledger (INTEL_DAILY_USD_CAP). The ledger misses some writers: the console is the full bill."),
    ("openai", "OpenAI API", "ai", "shared", None, "USD", "usage", "", "https://platform.openai.com/settings/organization/billing",
     "Only if OPENAI_API_KEY is set (Committee backend, cloud voice). Cancel this item if it isn't used."),
    ("x_api", "X API (pay per use)", "apis", "price_chat", None, "USD", "usage", "x", "https://console.x.com/",
     "Owner's caps: $5 a day and $30 a month across all X activity, never raised (docs/intel-radar/README.md)."),
    ("github", "GitHub Pro", "subscriptions", "shared", None, "USD", "monthly", "", "https://github.com/settings/billing",
     "Private repos 619vortex/pricechat-app and 619vortex/KIWIVPN (Actions: CI, Vortex VPN Windows builds)."),
    ("apple", "Apple Developer Program", "app_stores", "kiwi_vpn", None, "USD", "yearly", "", "https://developer.apple.com/account",
     "Vortex VPN iPhone app (ios-client). Set the amount and the renewal date."),
    ("google_play", "Google Play Console", "app_stores", "kiwi_vpn", None, "USD", "one_off", "", "https://play.google.com/console",
     "Vortex VPN Android app (android-client)."),
    ("chrome_store", "Chrome Web Store developer account", "app_stores", "kiwi_vpn", None, "USD", "one_off", "",
     "https://chrome.google.com/webstore/devconsole", "Vortex VPN Chrome extension listing."),
    ("codemagic", "Codemagic", "subscriptions", "kiwi_vpn", None, "USD", "usage", "", "https://codemagic.io/teams",
     "iPhone builds in the cloud (ios-client/docs/CLOUD-BUILD.md)."),
    ("sslcom", "SSL.com eSigner code signing", "subscriptions", "kiwi_vpn", None, "USD", "yearly", "", "https://secure.ssl.com/",
     "Signs the Vortex VPN Windows installer (windows-client/docs/SIGNING.md). Check the plan's monthly signing limit."),
    ("domain", "Domain pricechat.live", "domains", "shared", None, "USD", "yearly", "", "",
     "DNS is on Vercel (also vpn.pricechat.live). The registrar isn't recorded in the repo: add its billing link and renewal date."),
    ("resend", "Resend (email sign-in codes)", "apis", "price_chat", None, "USD", "monthly", "", "https://resend.com/settings/billing",
     "Passwordless email sign-in (RESEND_API_KEY). Cancel this item if it's on the free plan."),
    ("nowpayments", "NOWPayments (Vortex VPN crypto payments)", "apis", "kiwi_vpn", None, "USD", "usage", "", "https://account.nowpayments.io/",
     "Fees on Vortex VPN crypto payments. Payments are still in test mode."),
    ("stripe", "Stripe (Vortex VPN card payments)", "apis", "kiwi_vpn", None, "USD", "usage", "", "https://dashboard.stripe.com/settings/billing",
     "Fees on Vortex VPN card payments, if Stripe is switched on."),
    ("combot", "Combot API", "apis", "price_chat", None, "USD", "monthly", "", "https://combot.org/",
     "Legacy Telegram reputation sync (COMBOT_API_KEY). Cancel this item if the plan is free."),
    ("pumpportal", "PumpPortal data key", "crypto", "price_chat", 0.02, "SOL", "one_off", "", "https://pumpportal.fun/",
     "Optional Lunch Bot feed: a key funded with 0.02 SOL (app/config/settings.py). Only if PUMPPORTAL_API_KEY is set."),
    ("gummy_welcome", "GUMMY welcome payouts", "crypto", "gummy", None, "GUMMY", "usage", "gummy_welcome", "",
     "100 GUMMY per claim, sent by hand from the treasury. The reading counts what was marked sent."),
)


class FinanceError(ValueError):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


# --- seeding ------------------------------------------------------------------------------------------------------------------


def ensure_seeded(db: Session) -> None:
    """Add the repo's known services once. Runs on the first Finance visit; a marker row means it never runs again."""
    if db.get(ExSetting, SEEDED_KEY) is not None:
        return
    have = set(db.scalars(select(FinCost.seed_key).where(FinCost.seed_key.is_not(None))))
    for key, vendor, cat, proj, amount, cur, cad, reading, url, notes in SEEDS:
        if key not in have:
            db.add(FinCost(vendor=vendor, category=cat, project=proj, amount=amount, currency=cur, cadence=cad, reading=reading,
                           billing_url=url, notes=notes, status="active", seed_key=key))
    db.add(ExSetting(key=SEEDED_KEY, value={"at": utcnow().isoformat(), "count": len(SEEDS)}, updated_at=utcnow()))
    db.commit()


# --- cost items ---------------------------------------------------------------------------------------------------------------

FIELDS = ("vendor", "category", "project", "amount", "currency", "cadence", "next_renewal", "status", "notes", "billing_url", "reading")


def _check(values: dict[str, Any]) -> None:
    if "vendor" in values and not str(values["vendor"] or "").strip():
        raise FinanceError("Name the vendor.")
    for key, allowed in (("category", CATEGORIES), ("project", PROJECTS), ("currency", CURRENCIES), ("cadence", CADENCES),
                         ("status", STATUSES), ("reading", READINGS)):
        if key in values and values[key] not in allowed:
            raise FinanceError(f"Unknown {key}: {values[key]}.")
    url = values.get("billing_url")
    if url and not str(url).startswith("https://"):
        raise FinanceError("The billing link must start with https://.")
    amount = values.get("amount")
    if amount is not None and (amount < 0 or amount > 1e9):
        raise FinanceError("The amount must be between 0 and 1,000,000,000.")


def add_cost(db: Session, values: dict[str, Any]) -> FinCost:
    values = {k: v for k, v in values.items() if k in FIELDS}
    values.setdefault("currency", "USD")
    values.setdefault("status", "active")
    _check(values)
    row = FinCost(**{"notes": "", "billing_url": "", "reading": "", **values})
    row.vendor = row.vendor.strip()
    db.add(row)
    db.commit()
    return row


def update_cost(db: Session, cost_id: int, values: dict[str, Any]) -> FinCost:
    row = db.get(FinCost, cost_id)
    if row is None:
        raise FinanceError("No such cost item.", 404)
    values = {k: v for k, v in values.items() if k in FIELDS}
    _check(values)
    for k, v in values.items():
        setattr(row, k, (v.strip() if isinstance(v, str) and k == "vendor" else ("" if v is None and k in ("notes", "billing_url", "reading") else v)))
    db.commit()
    return row


def delete_cost(db: Session, cost_id: int) -> None:
    row = db.get(FinCost, cost_id)
    if row is None:
        raise FinanceError("No such cost item.", 404)
    db.delete(row)
    db.commit()


# --- wallets ------------------------------------------------------------------------------------------------------------------


def add_wallet(db: Session, label: str, address: str, purpose: str = "") -> FinWallet:
    address, label = address.strip(), label.strip()
    if not label:
        raise FinanceError("Give the wallet a name.")
    if not solana.is_address(address):
        raise FinanceError("That isn't a Solana wallet address.")
    if db.scalar(select(FinWallet.id).where(FinWallet.address == address)) is not None:
        raise FinanceError("That wallet is already tracked.", 409)
    row = FinWallet(label=label, chain="solana", address=address, purpose=purpose.strip())
    db.add(row)
    db.commit()
    return row


def delete_wallet(db: Session, wallet_id: int) -> None:
    row = db.get(FinWallet, wallet_id)
    if row is None:
        raise FinanceError("No such wallet.", 404)
    db.delete(row)
    db.commit()


def treasury_address(db: Session) -> str:
    """The GUMMY welcome treasury from its own settings (read without creating them)."""
    st = db.get(ExSetting, "gummy_welcome")
    addr = str(((st.value or {}).get("config") or {}).get("treasury") or "") if st else ""
    return addr if solana.is_address(addr) else ""


def wallet_list(db: Session) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    treasury = treasury_address(db)
    rows = list(db.scalars(select(FinWallet).order_by(FinWallet.id)))
    if treasury and treasury not in {r.address for r in rows}:
        out.append({"id": None, "label": "GUMMY welcome treasury", "chain": "solana", "address": treasury, "source": "gummy_welcome",
                    "purpose": "Pays the GUMMY welcome reward by hand. Set in Rank rewards › GUMMY welcome."})
    out += [{"id": r.id, "label": r.label, "chain": r.chain, "address": r.address, "source": "added", "purpose": r.purpose} for r in rows]
    return out


# --- summary ------------------------------------------------------------------------------------------------------------------


def _usd(amount: float | None, currency: str, prices: dict[str, Any]) -> float | None:
    if amount is None:
        return None
    rate = prices.get(currency)
    return None if rate is None else round(amount * float(rate), 2)


def _monthly(c: FinCost) -> float | None:
    if c.amount is None:
        return None
    return {"monthly": c.amount, "yearly": c.amount / 12, "usage": c.amount, "one_off": 0.0}[c.cadence]


def cost_out(c: FinCost) -> dict[str, Any]:
    return {"id": c.id, "vendor": c.vendor, "category": c.category, "project": c.project, "amount": c.amount, "currency": c.currency,
            "cadence": c.cadence, "next_renewal": c.next_renewal.isoformat() if c.next_renewal else None, "status": c.status,
            "notes": c.notes, "billing_url": c.billing_url, "reading": c.reading, "seeded": c.seed_key is not None}


def summarise(costs: list[FinCost], live: dict[str, dict[str, Any]], prices: dict[str, Any], today: date | None = None) -> dict[str, Any]:
    """The run-rate and its breakdowns, plus each item's monthly USD figure and how it was counted."""
    today = today or utcnow().date()
    reading_usd: dict[str, float] = {}
    for key in RUN_RATE_READINGS:
        r = live.get(key) or {}
        if r.get("status") != "ok":
            continue
        usd = r.get("monthly_usd")
        if usd is None and r.get("monthly") is not None:  # Hetzner in the account's currency
            usd = _usd(r["monthly"], str(r.get("currency") or "EUR"), prices)
        if usd is not None:
            reading_usd[key] = float(usd)

    rows, total, by_project, by_category = [], 0.0, {}, {}
    missing, unpriced, one_off = [], [], []
    homes: dict[str, tuple[str, str]] = {}

    def add(project: str, category: str, usd: float) -> None:
        nonlocal total
        if usd <= 0:  # a measured $0 (no AI calls yet) isn't a line in the breakdowns
            return
        total += usd
        by_project[project] = round(by_project.get(project, 0.0) + usd, 2)
        by_category[category] = round(by_category.get(category, 0.0) + usd, 2)

    for c in costs:
        out = cost_out(c)
        if c.status != "active":
            out.update(monthly_usd=None, counted="cancelled")
        elif c.reading in reading_usd:
            homes.setdefault(c.reading, (c.project, c.category))
            out.update(monthly_usd=None, counted="live")
        elif c.cadence == "one_off":
            out.update(monthly_usd=None, counted="one_off")
            one_off.append(c.vendor)
        elif c.amount is None and c.reading == "gummy_welcome":  # paid in GUMMY from the treasury: the payout reading is the record
            out.update(monthly_usd=None, counted="see_reading")
        elif c.amount is None:
            out.update(monthly_usd=None, counted="unknown")
            missing.append(c.vendor)
        else:
            usd = _usd(_monthly(c), c.currency, prices)
            if usd is None:
                out.update(monthly_usd=None, counted="no_price")
                unpriced.append(c.vendor)
            else:
                out.update(monthly_usd=usd, counted="amount")
                add(c.project, c.category, usd)
        rows.append(out)
    for key, usd in reading_usd.items():
        project, category = homes.get(key) or READING_HOME[key]
        add(project, category, usd)

    renewals = []
    for c in costs:
        if c.status == "active" and c.next_renewal and c.next_renewal <= today + timedelta(days=RENEWAL_DAYS):
            renewals.append({"id": c.id, "vendor": c.vendor, "date": c.next_renewal.isoformat(), "amount": c.amount, "currency": c.currency,
                             "days": (c.next_renewal - today).days, "overdue": c.next_renewal < today})
    renewals.sort(key=lambda r: r["date"])
    return {"run_rate_usd": round(total, 2), "by_project": dict(sorted(by_project.items(), key=lambda kv: -kv[1])),
            "by_category": dict(sorted(by_category.items(), key=lambda kv: -kv[1])), "live_usd": {k: round(v, 2) for k, v in reading_usd.items()},
            "missing_amount": missing, "not_counted_no_price": unpriced, "one_off": one_off, "renewals": renewals, "costs": rows}


async def overview(db: Session, settings: Any, refresh: bool = False) -> dict[str, Any]:
    """Everything the Finance page shows, in one read. Network readings are cached (refresh=True reads again)."""
    ensure_seeded(db)
    costs = list(db.scalars(select(FinCost).order_by(FinCost.status, FinCost.project, FinCost.vendor)))
    wallets = wallet_list(db)
    rpc = str(getattr(settings, "solana_rpc_url", "") or "https://api.mainnet-beta.solana.com")

    hz, rw, vc, px, bal = await asyncio.gather(
        rd.cached("hetzner", lambda: rd.hetzner(settings), refresh),
        rd.cached("railway", lambda: rd.railway(settings), refresh),
        rd.cached("vercel", lambda: rd.vercel(settings), refresh),
        rd.cached("prices", rd.prices, refresh),
        rd.balances([w["address"] for w in wallets], rpc, refresh),
    )
    ai, x = rd.ai_spend(db), rd.x_spend(db, settings)
    live = {"hetzner": hz, "railway": rw, "vercel": vc, "ai": ai, "x": x}
    s = summarise(costs, live, px)

    wallet_rows, wallets_usd, wallets_unpriced = [], 0.0, False
    for w in wallets:
        b = bal.get(w["address"]) or {}
        sol_usd = _usd(b.get("sol"), "SOL", px)
        gummy_usd = _usd(b.get("gummy"), "GUMMY", px)
        known = [v for v in (sol_usd, gummy_usd) if v is not None]
        if (b.get("sol") is not None and sol_usd is None) or (b.get("gummy") and gummy_usd is None):
            wallets_unpriced = True
        wallets_usd += sum(known)
        wallet_rows.append({**w, **b, "sol_usd": sol_usd, "gummy_usd": gummy_usd, "total_usd": round(sum(known), 2) if known else None,
                            "explorer": f"https://solscan.io/account/{w['address']}"})

    measured_this = sum(float(r.get("this_month_usd") or 0) for r in (vc, ai, x) if r.get("status") == "ok")
    measured_last = sum(float(r.get("last_month_usd") or 0) for r in (vc, ai, x) if r.get("status") == "ok")
    costs_out = s.pop("costs")
    return {
        "summary": {**s, "wallets_usd": round(wallets_usd, 2), "wallets_partly_unpriced": wallets_unpriced,
                    "months": {"this_month_measured_usd": round(measured_this, 2), "last_month_measured_usd": round(measured_last, 2)}},
        "costs": costs_out,
        "wallets": wallet_rows,
        "readings": [hz, rw, vc, ai, x],
        "revenue": [rd.kiwi_revenue(db), rd.affiliate(db), rd.gummy_payouts(db)],
        "prices": px,
        "options": {"categories": CATEGORIES, "projects": PROJECTS, "currencies": list(CURRENCIES), "cadences": CADENCES,
                    "readings": READINGS, "statuses": list(STATUSES)},
        "generated_at": utcnow().isoformat(),
    }
