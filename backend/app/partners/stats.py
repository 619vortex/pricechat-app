"""Admin › Partners numbers and the executive report line.

Only what is measured: clicks are ours (pt_clicks); conversions and commissions are what the partner's API reports (pt_conversions).
A partner that isn't connected shows "not connected" (None), never 0. A conversion rate is shown only where both sides are measured:
the partner is connected AND the offer passes our click id / placement (or the partner reports its own clicks).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.partners import PtClick, PtConversion, PtPromoPost
from app.partners import clicks as pclicks
from app.partners import registry, sync

SPANS = {"24h": timedelta(days=1), "7d": timedelta(days=7), "30d": timedelta(days=30)}


def _money(rows: list[PtConversion], statuses: tuple[str, ...]) -> float | None:
    vals = [c.payout for c in rows if c.status in statuses and c.payout is not None]
    return round(sum(vals), 2) if vals else (0.0 if not [c for c in rows if c.status in statuses] else None)


def _when(c: PtConversion) -> datetime:
    return c.converted_at or c.first_seen_at


def partner_numbers(db: Session, now: datetime) -> list[dict[str, Any]]:
    status = registry.state(db, sync.STATE).value or {}
    out = []
    ck = pclicks.counts(db, now)
    by_offer_clicks = {r["offer"]: r for r in ck["offers"]}
    for p in registry.partners(db):
        offers = [o for o in registry.offers(db, enabled_only=False) if o.partner_id == p.id]
        conn = sync.connected(db, p)
        entry: dict[str, Any] = {"slug": p.slug, "name": p.name, "provider": p.provider, "enabled": p.enabled, "connected": conn,
                                 "sync": status.get(p.slug), "offers": []}
        rows = list(db.scalars(select(PtConversion).where(PtConversion.partner_id == p.id))) if p.provider == "tune" else []
        for o in offers:
            c = by_offer_clicks.get(o.slug) or {k: 0 for k in SPANS}
            orows = [r for r in rows if r.offer_id == o.id]
            conv = {k: len([r for r in orows if _when(r) >= now - s and r.status != "rejected"]) for k, s in SPANS.items()} \
                if conn and p.provider == "tune" else None
            measurable = conn and p.provider == "tune" and o.provider_offer_id is not None
            entry["offers"].append({
                "slug": o.slug, "name": o.name, "enabled": o.enabled, "tracking": o.tracking, "url": o.url,
                "use_referral_setting": o.use_referral_setting, "provider_offer_id": o.provider_offer_id,
                "working_link": registry.target(db, o) is not None,
                "clicks": {k: c.get(k, 0) for k in SPANS},
                "conversions": conv if measurable else None,
                "conversion_rate_30d": (round(100 * conv["30d"] / c["30d"], 2) if measurable and conv and c.get("30d") else None),
            })
        if p.provider == "tune":
            if conn:
                by_status = {s: len([r for r in rows if r.status == s]) for s in ("pending", "approved", "rejected", "reversed")}
                entry.update({
                    "conversions_by_status": by_status,
                    "commission": {"pending": _money(rows, ("pending",)), "approved": _money(rows, ("approved",)),
                                   "reversed": _money(rows, ("reversed",))},
                    "sales_amount": (round(sum(r.sale_amount for r in rows if r.sale_amount is not None and r.status in ("pending", "approved")), 2)
                                     if any(r.sale_amount is not None for r in rows) else None),
                    "currency": next((r.currency for r in rows if r.currency), None),
                    "unmatched_offer": len([r for r in rows if r.offer_id is None]),
                })
            else:
                entry.update({"conversions_by_status": None, "commission": None, "sales_amount": None, "currency": None})
        elif p.provider == "hyperliquid":
            from app.partners.providers import hyperliquid

            entry["hyperliquid"] = hyperliquid.summary(db, now)
        out.append(entry)
    return out


def revenue_series(db: Session, now: datetime, days: int = 30) -> dict[str, Any] | None:
    """Commission by day (pending + approved, reversed taken out), and weekly / monthly totals. None when no TUNE partner is connected."""
    if not any(sync.connected(db, p) for p in registry.partners(db) if p.provider == "tune"):
        return None
    rows = list(db.scalars(select(PtConversion).where(PtConversion.status.in_(("pending", "approved")))))
    day0 = (now - timedelta(days=days - 1)).date()
    daily: dict[str, dict[str, float]] = {(day0 + timedelta(days=i)).isoformat(): {"pending": 0.0, "approved": 0.0} for i in range(days)}
    unreported = 0
    for r in rows:
        d = _when(r).date().isoformat()
        if d in daily:
            if r.payout is None:
                unreported += 1
                continue
            daily[d][r.status] = round(daily[d][r.status] + r.payout, 2)

    def total(span: timedelta, status: tuple[str, ...]) -> float:
        return round(sum(r.payout or 0 for r in rows if r.status in status and _when(r) >= now - span), 2)

    return {"daily": [{"day": k, **v} for k, v in daily.items()],
            "totals": {k: {"approved": total(s, ("approved",)), "pending": total(s, ("pending",))} for k, s in
                       (("day", timedelta(days=1)), ("week", timedelta(days=7)), ("month", timedelta(days=30)))},
            "payout_not_reported": unreported}


def promo_performance(db: Session, now: datetime) -> list[dict[str, Any]]:
    posts = list(db.scalars(select(PtPromoPost).where(PtPromoPost.mode == "live")))
    out: dict[str, dict[str, Any]] = {}
    for p in posts:
        e = out.setdefault(p.variant, {"variant": p.variant, "posts": 0, "clicks": 0, "conversions": 0, "last": None})
        e["posts"] += 1
        place = f"promo_{p.id}"
        e["clicks"] += int(db.scalar(select(func.count(PtClick.id)).where(PtClick.placement == place)) or 0)
        e["conversions"] += int(db.scalar(select(func.count(PtConversion.id)).where(PtConversion.placement == place,
                                                                                   PtConversion.status != "rejected")) or 0)
        e["last"] = max(e["last"] or p.sent_at.isoformat(), p.sent_at.isoformat())
    for e in out.values():
        e["clicks_per_post"] = round(e["clicks"] / e["posts"], 2) if e["posts"] else None
    return sorted(out.values(), key=lambda e: e["variant"])


def overview(db: Session, now: datetime) -> dict[str, Any]:
    return {"at": now.isoformat(), "modes": {"telegram": registry.telegram_mode(), "welcome": registry.welcome_mode()},
            "partners": partner_numbers(db, now), "clicks": pclicks.counts(db, now), "revenue": revenue_series(db, now),
            "promo": promo_performance(db, now)}


def executive(db: Session, now: datetime) -> dict[str, Any] | None:
    """For the daily executive report: None when no partner reporting conversions is connected (rendered "not connected")."""
    tune = [p for p in registry.partners(db) if p.provider == "tune" and p.enabled]
    if not any(sync.connected(db, p) for p in tune):
        return None
    rows = list(db.scalars(select(PtConversion).where(PtConversion.partner_id.in_([p.id for p in tune]))))

    def money(status: str) -> float | None:
        vals = [r.payout for r in rows if r.status == status and r.payout is not None]
        return round(sum(vals), 2) if vals else (0.0 if not [r for r in rows if r.status == status] else None)

    def sales(span: timedelta) -> int:
        return len([r for r in rows if r.status in ("pending", "approved") and _when(r) >= now - span])

    clicks = int(db.scalar(select(func.count(PtClick.id)).where(PtClick.at >= now - timedelta(days=1))) or 0)
    return {"approved": money("approved"), "pending": money("pending"), "sales_24h": sales(timedelta(days=1)),
            "sales_7d": sales(timedelta(days=7)), "clicks_24h": clicks,
            "currency": next((r.currency for r in rows if r.currency), None)}

