"""partners.sync (hourly): read each partner's conversions from its provider into pt_conversions, then thank new ones (announce.py).

Status history per conversion: pending -> approved -> (refunded) reversed. TUNE reports a refunded sale as "rejected"; a conversion
that was approved and is now rejected is recorded as "reversed" (a cancellation), one that never was approved as "rejected".
Not connected (no secrets saved): nothing is called and the dashboard says "not connected".
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.partners import PtConversion, PtOffer, PtPartner
from app.partners import registry
from app.partners.providers import ConversionIn, SyncResult

log = logging.getLogger(__name__)
STATE = "partners.sync"


def next_status(prev: str | None, new: str) -> str:
    if prev is None:
        return new
    if new == "unknown":
        return prev
    if new == "rejected" and prev in ("approved", "reversed"):
        return "reversed"
    return new


def connected(db: Session, partner: PtPartner) -> bool:
    if partner.provider == "tune":
        from app.partners.providers import tune

        return tune.credentials(f"{partner.slug}_tune") is not None
    if partner.provider == "hyperliquid":
        return True  # read from the existing snapshots
    return False


def fetch(db: Session, partner: PtPartner, now: datetime) -> SyncResult:
    if partner.provider == "tune":
        from app.partners.providers import tune

        creds = tune.credentials(f"{partner.slug}_tune")
        if creds is None:
            return SyncResult(connected=False)
        return tune.fetch(creds[0], creds[1], now)
    return SyncResult(connected=partner.provider == "hyperliquid")  # Hyperliquid: no conversions model (snapshots only)


def store(db: Session, partner: PtPartner, items: list[ConversionIn], now: datetime) -> dict[str, int]:
    """Insert or update each reported conversion. Returns counts of new rows and status changes."""
    offer_ids = {o.provider_offer_id: o.id for o in db.scalars(select(PtOffer).where(PtOffer.partner_id == partner.id))
                 if o.provider_offer_id}
    new = changed = 0
    for c in items:
        row = db.scalar(select(PtConversion).where(PtConversion.partner_id == partner.id, PtConversion.provider_id == c.provider_id))
        placement = registry.placement_of(c.placement) if c.placement else None
        if row is None:
            row = PtConversion(partner_id=partner.id, provider_id=c.provider_id, offer_id=offer_ids.get(c.provider_offer_id or ""),
                               provider_offer_id=c.provider_offer_id, offer_name=c.offer_name, status=c.status, payout=c.payout,
                               sale_amount=c.sale_amount, currency=c.currency, placement=placement, token=c.token, click_id=c.click_id,
                               converted_at=c.converted_at, first_seen_at=now, status_changed_at=now,
                               history=[{"status": c.status, "at": now.isoformat()}])
            db.add(row)
            new += 1
            continue
        status = next_status(row.status, c.status)
        if status != row.status:
            row.status, row.status_changed_at = status, now
            row.history = [*(row.history or []), {"status": status, "at": now.isoformat()}]
            changed += 1
        for attr in ("payout", "sale_amount", "currency", "offer_name", "converted_at"):
            v = getattr(c, attr)
            if v is not None:
                setattr(row, attr, v)
        if row.offer_id is None and c.provider_offer_id in offer_ids:
            row.offer_id = offer_ids[c.provider_offer_id]
    db.commit()
    return {"new": new, "changed": changed}


async def run(db: Session, client: Any, now: datetime) -> dict[str, Any]:
    st = registry.state(db, STATE)
    status = dict(st.value or {})
    out: dict[str, Any] = {}
    for p in registry.partners(db):
        if not p.enabled or p.provider not in ("tune",):
            continue
        import asyncio

        res = await asyncio.to_thread(fetch, db, p, now)
        entry = dict(status.get(p.slug) or {})
        entry.update({"connected": res.connected, "last_try": now.isoformat(), "calls": res.calls})
        if not res.connected:
            entry["error"] = None
            out[p.slug] = "not connected"
        else:
            counts = store(db, p, res.conversions, now)
            entry["error"] = res.error
            if res.error is None:
                entry["last_ok"] = now.isoformat()
                # the first full read is the baseline: conversions already there are never thanked (no 60-day backlog in the group)
                entry.setdefault("first_ok", now.isoformat())
            out[p.slug] = {**counts, "error": res.error}
        status[p.slug] = entry
    st = registry.state(db, STATE)
    st.value, st.updated_at = status, now
    db.commit()
    from app.partners import announce

    out["announce"] = await announce.run(db, client, now)
    return out
