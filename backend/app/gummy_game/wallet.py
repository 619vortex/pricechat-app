"""GUMMY's own Solana wallet and his PAPER liquidity position (owner, 2026-12-02), behind GUMMY_WALLET_MODE (off | paper).

The wallet: a new keypair made ON THE SERVER, separate from the GUMMY Welcome treasury, its key stored encrypted
(app.security.secrets.protect; re-sealed on key rotation, app/security/rekey.JSON_SITES), never shown. This module has NO function that
signs or sends anything: in paper mode no transaction can leave. Its public address and real balances are shown on /earn/gummy.

The paper position: a simulated 50/50 liquidity position in GUMMY's main DEX pool (the most liquid pair DEX Screener lists), opened at the
first reading with `notional_usd`. Valued every hour from the real pool:
- value of a constant-product 50/50 position: V = V0 * sqrt(P / P0) (P in USD per GUMMY); "if he'd just held": H = V0 * (1 + P / P0) / 2;
  impermanent loss = V / H - 1;
- fees (an ESTIMATE: DEX Screener doesn't give the pool's fee tier): his share of the pool (V / liquidity) x the hour's volume x fee_rate.
Nothing is traded, so no volume is created. Real liquidity needs the owner's strategy and security approval first (docs/gummy/WALLET.md).
"""

from __future__ import annotations

import base64
import logging
import math
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.db.base import utcnow

log = logging.getLogger(__name__)
KEY = "gummy_wallet"
DEFAULTS = {"notional_usd": 1000.0, "fee_rate": 0.0025}
NOTE = ("Paper mode: GUMMY's liquidity position is simulated from the real pool. No transaction is sent and no volume is created. "
        "Fees are an estimate (the pool's fee tier isn't published by our data source).")
BALANCE_TTL = 600


def mode(settings: Any = None) -> str:
    from app.gummy_game import characters

    if characters.current().key != "gummy":
        return "off"  # only GUMMY has a wallet
    return str(characters.setting(settings, "wallet_mode", "off"))


def _row(db: Session) -> Any:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, KEY)
    if row is None:
        row = ExSetting(key=KEY, value={"state": {}}, updated_at=utcnow())
        db.add(row)
        db.flush()
    return row


def state(db: Session) -> dict[str, Any]:
    import copy

    return copy.deepcopy(dict((_row(db).value or {}).get("state") or {}))


def _save(db: Session, st: dict[str, Any]) -> None:
    row = _row(db)
    row.value, row.updated_at = {**(row.value or {}), "state": st}, utcnow()
    db.flush()


def ensure_wallet(db: Session) -> str:
    """GUMMY's address, creating his wallet the first time (key generated here, stored encrypted, never shown)."""
    from app.members.solana_tx import address_of, new_seed
    from app.security.secrets import protect

    st = state(db)
    if st.get("address"):
        return str(st["address"])
    seed = new_seed()
    st.update(address=address_of(seed), wallet_enc=base64.b64encode(protect(seed)).decode(), created_at=utcnow().isoformat())
    _save(db, st)
    db.commit()
    log.info("GUMMY's wallet created: %s", st["address"])
    return str(st["address"])


# --- paper liquidity ----------------------------------------------------------------------------------------------------------------


def paper_values(v0: float, p0: float, p: float) -> tuple[float, float]:
    """(position value, hold value) of a 50/50 constant-product position opened with v0 at price p0, now at price p."""
    r = p / p0
    return v0 * math.sqrt(r), v0 * (1 + r) / 2


def step(st: dict[str, Any], market: dict[str, Any], now: float) -> bool:
    """One hourly valuation from a DEX Screener reading (gummy_market.market()). True when something was recorded."""
    price, liq = market.get("price_usd"), market.get("liquidity_usd")
    vol_h = market.get("volume_1h_usd")
    if not price or not liq:
        return False
    p = st.setdefault("paper", {})
    if not p:
        p.update(opened_at=now, notional_usd=DEFAULTS["notional_usd"], fee_rate=DEFAULTS["fee_rate"], entry_price=float(price), fees_usd=0.0,
                 history=[], last_at=now)
    if now - float(p.get("last_at") or 0) < 3300 and p["history"]:
        return False
    value, hodl = paper_values(p["notional_usd"], p["entry_price"], float(price))
    hours = min(6.0, max(0.0, (now - float(p.get("last_at") or now)) / 3600)) or 1.0
    share = value / float(liq) if liq else 0.0
    p["fees_usd"] = round(float(p["fees_usd"]) + share * float(vol_h or 0) * hours * p["fee_rate"], 6)
    p["last_at"] = now
    p["history"] = (p["history"] + [[int(now), round(value, 2), round(hodl, 2), round(p["fees_usd"], 4)]])[-24 * 30:]
    p["pool"] = {"dex": market.get("dex") or "", "pair": market.get("main_pair") or "", "price_usd": price, "liquidity_usd": liq,
                 "volume_24h_usd": market.get("volume_24h_usd")}
    return True


def _iso(t: Any) -> Any:
    return datetime.fromtimestamp(float(t), timezone.utc).isoformat() if isinstance(t, (int, float)) else t


def paper_view(st: dict[str, Any]) -> dict[str, Any] | None:
    p = st.get("paper") or {}
    if not p.get("history"):
        return None
    price = float((p.get("pool") or {}).get("price_usd") or p["entry_price"])
    value, hodl = paper_values(p["notional_usd"], p["entry_price"], price)
    pnl = value + p["fees_usd"] - p["notional_usd"]
    liq = float((p.get("pool") or {}).get("liquidity_usd") or 0)
    return {"opened_at": _iso(p["opened_at"]),
            "notional_usd": p["notional_usd"], "entry_price": p["entry_price"], "price": price, "value_usd": round(value, 2), "hodl_usd": round(hodl, 2),
            "il_pct": round((value / hodl - 1) * 100, 2) if hodl else 0.0, "fees_usd": round(p["fees_usd"], 2), "pnl_usd": round(pnl, 2),
            "pnl_pct": round(pnl / p["notional_usd"] * 100, 2), "pool_share_pct": round(value / liq * 100, 4) if liq else 0.0,
            "fee_rate": p["fee_rate"], "history": p["history"]}


async def tick(db: Session, settings: Any = None) -> dict[str, Any]:
    """Hourly (from the GUMMY Life job): the paper valuation and, every BALANCE_TTL, the wallet's real balances."""
    if mode(settings) == "off":
        return {"mode": "off"}
    from app.earn import gummy_market

    addr = ensure_wallet(db)
    st = state(db)
    now = time.time()
    market = await gummy_market.market() or {}
    stepped = step(st, market, now)
    if now - float((st.get("balances") or {}).get("at") or 0) >= BALANCE_TTL:
        import asyncio

        from app.members.gummy_welcome import MINT, rpc

        try:
            r = rpc()
            sol = await asyncio.to_thread(r.sol_balance, addr)
            gum = await asyncio.to_thread(r.token_balance, addr, MINT)
            st["balances"] = {"sol": sol / 1e9, "gummy": gum, "at": now, "error": None}
        except Exception as exc:  # noqa: BLE001
            st["balances"] = {**(st.get("balances") or {}), "at": now, "error": f"couldn't read the balance ({type(exc).__name__})"}
    _save(db, st)
    db.commit()
    return {"paper_step": stepped}


def view(db: Session, settings: Any = None) -> dict[str, Any] | None:
    """For /api/earn/gummy/wallet. None when GUMMY_WALLET_MODE is off."""
    if mode(settings) == "off":
        return None
    st = state(db)
    if not st.get("address"):
        return None
    b = st.get("balances") or {}
    pool = (st.get("paper") or {}).get("pool")
    from app.earn.gummy_market import MINT

    return {"mode": "paper", "address": st["address"], "explorer": f"https://solscan.io/account/{st['address']}",
            "balances": {"sol": b.get("sol"), "gummy": b.get("gummy"),
                         "checked_at": _iso(b["at"]) if b.get("at") else None, "error": b.get("error")},
            "pool": ({**pool, "url": f"https://dexscreener.com/solana/{pool.get('pair') or MINT}"} if pool else None),
            "paper": paper_view(st), "report": st.get("report"), "note": NOTE}


def numbers_for_report(db: Session) -> dict[str, Any] | None:
    """The real (paper) figures GUMMY's 18:00 money report is written from."""
    p = paper_view(state(db))
    if not p:
        return None
    day_ago = [h for h in p["history"] if h[0] <= time.time() - 86000]
    prev = day_ago[-1] if day_ago else p["history"][0]
    return {"value_usd": p["value_usd"], "hodl_usd": p["hodl_usd"], "il_pct": p["il_pct"], "fees_usd": p["fees_usd"], "pnl_usd": p["pnl_usd"],
            "pnl_pct": p["pnl_pct"], "day_change_usd": round(p["value_usd"] + p["fees_usd"] - (prev[1] + prev[3]), 2)}
