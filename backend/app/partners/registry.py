"""Partners and offers, the owner's partner settings, and tracked links.

A link shown anywhere (Telegram, the website) is /api/go/{offer}?p=<placement>[&s=<src>][&t=<token>]: clicks.py counts it and 302s
to the offer's own affiliate link. Hyperliquid's offer has no URL of its own: it is the referral link from Admin › Trading Bot Access
(TbSettings.referral_url), so there is one place to change it.
"""

from __future__ import annotations

import copy
import re
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.db.base import utcnow
from app.models.partners import PtOffer, PtPartner

API = "https://api.pricechat.live"  # Telegram links (the website uses its own same-origin /api)
PLACEMENT = re.compile(r"^[a-z0-9_]{1,32}$")
TOKEN = re.compile(r"^[A-Za-z0-9_-]{8,24}$")
MODES = ("off", "preview", "live")


def telegram_mode() -> str:
    m = str(getattr(get_settings(), "partners_telegram_mode", "off") or "off").lower()
    return m if m in MODES else "off"


def welcome_mode() -> str:
    m = str(getattr(get_settings(), "partners_welcome_mode", "off") or "off").lower()
    return m if m in MODES else "off"


def placement_of(raw: str | None) -> str:
    p = (raw or "").strip().lower()
    return p if PLACEMENT.match(p) else "other"


def partners(db: Session) -> list[PtPartner]:
    return list(db.scalars(select(PtPartner).order_by(PtPartner.sort, PtPartner.id)))


def offers(db: Session, enabled_only: bool = True) -> list[PtOffer]:
    q = select(PtOffer).join(PtPartner, PtPartner.id == PtOffer.partner_id).order_by(PtPartner.sort, PtOffer.sort, PtOffer.id)
    if enabled_only:
        q = q.where(PtOffer.enabled.is_(True), PtPartner.enabled.is_(True))
    return list(db.scalars(q))


def offer(db: Session, slug: str) -> PtOffer | None:
    return db.scalar(select(PtOffer).where(PtOffer.slug == (slug or "").strip().lower()))


def partner_of(db: Session, o: PtOffer) -> PtPartner:
    return db.get(PtPartner, o.partner_id)  # type: ignore[return-value]


def host_allowed(partner: PtPartner, url: str) -> bool:
    """https only, and the host is one of the partner's allowed hosts (or a subdomain of one)."""
    try:
        u = urlparse(url)
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not host or u.username or u.password:
        return False
    allowed = [h.strip().lower() for h in (partner.allowed_hosts or "").split(",") if h.strip()]
    return any(host == h or host.endswith("." + h) for h in allowed)


def target(db: Session, o: PtOffer) -> str | None:
    """The offer's affiliate link, or None when it has none or it points outside the partner's allowed hosts."""
    url = (o.url or "").strip()
    if o.use_referral_setting:
        from app.tradingos.bot import referral_url

        url = referral_url(db) or ""
    if not url:
        return None
    return url if host_allowed(partner_of(db, o), url) else None


def link(db: Session, o: PtOffer, placement: str, src: str = "tg", token: str | None = None, absolute: bool = True) -> str:
    """The tracked link to show (never the raw affiliate link)."""
    q = f"p={placement_of(placement)}" + (f"&s={src}" if src else "") + (f"&t={token}" if token and TOKEN.match(token) else "")
    return f"{API if absolute else ''}/api/go/{o.slug}?{q}"


def links(db: Session, placement: str, src: str = "tg", token: str | None = None, absolute: bool = True) -> dict[str, str]:
    """slug -> tracked link, for every enabled offer that has a working target."""
    return {o.slug: link(db, o, placement, src, token, absolute) for o in offers(db) if target(db, o)}


# --- the owner's settings (Admin › Partners), one ex_settings row each ---------------------------------------------------------------
DEFAULTS: dict[str, dict[str, Any]] = {
    "partners.promo": {"enabled": True, "interval_hours": 12, "blocked_utc": ["07:00", "19:00"], "blocked_margin_min": 30,
                       "pin": True, "disabled_variants": [], "custom_variants": {}},
    "partners.welcome": {"enabled": True, "text": "", "delete_after_min": 30, "gap_seconds": 60},
    "partners.announce": {"enabled": True, "trigger": "approved", "max_per_day": 5},
}


def config(db: Session, key: str) -> dict[str, Any]:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, key)
    out = copy.deepcopy(DEFAULTS.get(key, {}))
    if row is not None and isinstance(row.value, dict):
        out.update(row.value)
    return out


def state(db: Session, key: str) -> Any:
    """The ex_settings row itself (created empty if missing), for state that the jobs update."""
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, key)
    if row is None:
        row = ExSetting(key=key, value={}, updated_at=utcnow())
        db.add(row)
        db.flush()
    return row


def save_config(db: Session, key: str, changes: dict[str, Any]) -> dict[str, Any]:
    row = state(db, key)
    row.value = {**(row.value or {}), **changes}
    row.updated_at = utcnow()
    db.commit()
    return config(db, key)
