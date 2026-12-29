"""Hyperliquid in Admin › Partners: read from the hourly snapshots the existing tradingbot.affiliate job already stores
(tb_affiliate_snapshots). No second poller and no new call to Hyperliquid.

Hyperliquid's referral program reports referred accounts, their volume and fees rewarded to us; it has no sale / pending / approved
commission model, so those fields are left None (not 0) for Hyperliquid.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.tradingbot import TbAffiliateSnapshot


def _totals(row: TbAffiliateSnapshot | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = row.data or {}
    t = d.get("totals") if isinstance(d.get("totals"), dict) else d
    m = d.get("master") if isinstance(d.get("master"), dict) else {}

    def num(*keys: str) -> float | None:
        for src in (t, m, d):
            for k in keys:
                v = src.get(k) if isinstance(src, dict) else None
                if isinstance(v, (int, float)):
                    return float(v)
        return None

    return {"at": row.created_at.isoformat(), "referrals": num("referrals", "n_referrals"), "volume": num("volume"),
            "rewarded": num("rewarded_to_us"), "unclaimed": num("unclaimed"), "claimed": num("claimed")}


def summary(db: Session, now: datetime) -> dict[str, Any] | None:
    """Latest snapshot and the change over 24 h / 7 d (None when no snapshot was ever taken)."""
    latest = db.scalar(select(TbAffiliateSnapshot).order_by(TbAffiliateSnapshot.created_at.desc()).limit(1))
    if latest is None:
        return None
    out = _totals(latest) or {}
    for key, span in (("d1", timedelta(days=1)), ("d7", timedelta(days=7))):
        old = _totals(db.scalar(select(TbAffiliateSnapshot).where(TbAffiliateSnapshot.created_at <= now - span)
                                .order_by(TbAffiliateSnapshot.created_at.desc()).limit(1)))
        out[key] = ({k: (out[k] - old[k]) if out.get(k) is not None and old.get(k) is not None else None
                     for k in ("referrals", "volume", "rewarded")} if old else None)
    return out
