"""/api/go/{offer}: count one click on a partner link, then 302 to the offer's affiliate link with our tracking parameters.

Stored per click: the offer, placement, time, a coarse source (telegram / web / a referer host / direct) and our random click id.
Never an IP, user agent or member id. A member's opaque partner token is kept only when that member opted in to being thanked by
name (Passport) and it was their own link: it is what lets a confirmed sign-up be credited to them, and nothing else.

Tracking ("tune" offers only, i.e. a TUNE aff_c link): aff_sub=<placement>, aff_sub2=<token of an opted-in member>, aff_click_id=<our
click id>. Never personal data in any of them. The short Surfshark link (tracking "none") gets nothing appended: it is unknown whether
it passes parameters on, and the owner can paste the long aff_c form in Admin › Partners later.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.members import Member
from app.models.partners import PtClick, PtOffer
from app.partners import registry
from app.tradingbot.clicks import is_bot, source_of  # the same bot filter and source rule as /api/r/

WINDOWS = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}
TUNE_KEYS = ("aff_sub", "aff_sub2", "aff_click_id")

__all__ = ["is_bot", "source_of", "member_token", "with_tracking", "record", "counts"]


def member_token(db: Session, token: str | None) -> str | None:
    """The token, only if it belongs to an active member who opted in to being thanked by name; else None (and it is dropped)."""
    if not token or not registry.TOKEN.match(token):
        return None
    m = db.scalar(select(Member).where(Member.partner_token == token))
    return token if m is not None and m.partner_thanks and m.status == "active" else None


def with_tracking(url: str, tracking: str, placement: str, click_id: str | None, token: str | None) -> str:
    if tracking != "tune":
        return url
    u = urlparse(url)
    q = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if k not in TUNE_KEYS]
    q.append(("aff_sub", placement))
    if token:
        q.append(("aff_sub2", token))
    if click_id:
        q.append(("aff_click_id", click_id))
    return urlunparse(u._replace(query=urlencode(q)))


def record(db: Session, o: PtOffer, placement: str, source: str, token: str | None, now: datetime | None = None) -> str:
    cid = secrets.token_hex(8)
    db.add(PtClick(at=now or utcnow(), offer_id=o.id, placement=registry.placement_of(placement), source=source[:64], click_id=cid,
                   token=token))
    db.commit()
    return cid


def counts(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """Clicks per offer and per placement for 24h / 7d / 30d."""
    now = now or utcnow()
    by_offer: dict[int, dict[str, int]] = {}
    by_place: dict[str, dict[str, int]] = {}
    for key, span in WINDOWS.items():
        for oid, n in db.execute(select(PtClick.offer_id, func.count()).where(PtClick.at >= now - span).group_by(PtClick.offer_id)):
            by_offer.setdefault(int(oid), {k: 0 for k in WINDOWS})[key] = int(n)
        for p, n in db.execute(select(PtClick.placement, func.count()).where(PtClick.at >= now - span).group_by(PtClick.placement)):
            by_place.setdefault(str(p), {k: 0 for k in WINDOWS})[key] = int(n)
    offers = {o.id: o for o in registry.offers(db, enabled_only=False)}
    return {
        "offers": [{"offer": offers[i].slug if i in offers else str(i), "name": offers[i].name if i in offers else "?", **v}
                   for i, v in sorted(by_offer.items(), key=lambda kv: -kv[1]["30d"])],
        "placements": sorted(({"placement": p, **v} for p, v in by_place.items()), key=lambda r: (-r["30d"], r["placement"])),
        "totals": {k: sum(v[k] for v in by_offer.values()) for k in WINDOWS},
    }
