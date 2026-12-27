"""Affiliate partners (app/partners): the public redirect, the website's partner list, the member's own opt-in, and Admin › Partners.

  GET  /api/go/{offer}                public: count a click, 302 to the offer's affiliate link (allow-listed hosts only)
  GET  /api/partners/public           public: offers, names, one-line descriptions, tracked links. No numbers.
  GET  /api/members/partners          the signed-in member: links (with their token only while opted in) and the opt-in
  PUT  /api/members/partners/thanks   the signed-in member: be thanked by name for a confirmed sign-up, or not (default not)
  /api/partners/admin/*               owner session only (admin_auth: private by default)
"""

from __future__ import annotations

import secrets
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import Field

from app.api.deps import DbSession
from app.api.routes.members import SessionToken, _require
from app.api.schemas import StrictInput
from app.db.base import utcnow
from app.partners import clicks, promo, registry, stats, welcome

router = APIRouter(tags=["partners"])
NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


# ---------------------------------------------------------------- public redirect
@router.get("/go/{offer_slug}", include_in_schema=False)
def go(offer_slug: str, request: Request, db: DbSession, p: str | None = None, s: str | None = None, t: str | None = None) -> Response:
    """Unknown or disabled offer, or a link outside the partner's allowed hosts: 404 (never an open redirect). Bots and clicks over the
    rate limit are still redirected but not counted."""
    from app.security import rate_limit

    o = registry.offer(db, offer_slug)
    if o is None or not o.enabled or not registry.partner_of(db, o).enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown link")
    url = registry.target(db, o)
    if not url:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown link")
    placement = registry.placement_of(p)
    token = clicks.member_token(db, t)
    click_id = None
    if not clicks.is_bot(request.headers.get("user-agent")) and rate_limit.retry_after("partner", request) is None:
        try:
            click_id = clicks.record(db, o, placement, clicks.source_of(s, request.headers.get("referer")), token)
        except Exception:  # noqa: BLE001 - counting never blocks the redirect
            db.rollback()
    return RedirectResponse(clicks.with_tracking(url, o.tracking, placement, click_id, token), status_code=302, headers=NO_STORE)


# ---------------------------------------------------------------- website
def _public(db: Any, placement: str, token: str | None) -> list[dict[str, Any]]:
    out = []
    for o in registry.offers(db):
        if not registry.target(db, o):
            continue
        part = registry.partner_of(db, o)
        out.append({"slug": o.slug, "name": o.name, "partner": part.name, "partner_slug": part.slug, "blurb": o.blurb,
                    "link": registry.link(db, o, placement, "web", token, absolute=False)})
    return out


@router.get("/partners/public")
def public(db: DbSession, p: str = "site_partners") -> dict[str, Any]:
    pl = registry.placement_of(p)
    return {"offers": _public(db, pl if pl.startswith("site_") else "site_partners", None),
            "disclosure": "Affiliate links: Price Chat earns a commission at no extra cost to you."}


@router.get("/members/partners")
def my_partners(db: DbSession, pc_session: SessionToken = None) -> dict[str, Any]:
    m = _require(db, pc_session)
    token = m.partner_token if m.partner_thanks else None
    return {"thanks_by_name": m.partner_thanks, "offers": _public(db, "site_passport", token)}


class Thanks(StrictInput):
    on: bool


@router.put("/members/partners/thanks")
def set_thanks(payload: Thanks, db: DbSession, pc_session: SessionToken = None) -> dict[str, Any]:
    m = _require(db, pc_session)
    m.partner_thanks = payload.on
    if payload.on and not m.partner_token:
        m.partner_token = secrets.token_urlsafe(12)[:16]
    from app.members import xp as ledger

    ledger.audit(db, m.id, "member", "partner_thanks", {"on": payload.on})
    db.commit()
    return my_partners(db, pc_session)


# ---------------------------------------------------------------- Admin › Partners (owner)
@router.get("/partners/admin/overview")
def admin_overview(db: DbSession) -> dict[str, Any]:
    return stats.overview(db, utcnow())


@router.get("/partners/admin/settings")
def admin_settings(db: DbSession) -> dict[str, Any]:
    now = utcnow()
    mode = registry.telegram_mode()
    vs = promo.variants(db)
    cfg = registry.config(db, "partners.promo")
    builtin = [{"id": k, "builtin": True, "enabled": k not in set(cfg.get("disabled_variants") or []), "text": v}
               for k, v in promo.VARIANTS.items()]
    custom = [{"id": f"custom_{k}"[:32], "key": k, "builtin": False, "enabled": f"custom_{k}"[:32] in vs, "text": v}
              for k, v in (cfg.get("custom_variants") or {}).items()]
    nd = promo.next_due(db, mode, now) if mode != "off" else None
    return {"modes": {"telegram": mode, "welcome": registry.welcome_mode()},
            "promo": cfg, "welcome": {**registry.config(db, "partners.welcome"), "default_text": welcome.DEFAULT_TEXT},
            "announce": registry.config(db, "partners.announce"), "variants": builtin + custom,
            "next_promo_after": nd.isoformat() if nd else None,
            "recent_posts": _posts(db)}


def _posts(db: Any) -> list[dict[str, Any]]:
    from sqlalchemy import select

    from app.models.partners import PtPromoPost

    rows = db.scalars(select(PtPromoPost).order_by(PtPromoPost.sent_at.desc()).limit(20))
    return [{"id": r.id, "variant": r.variant, "mode": r.mode, "sent_at": r.sent_at.isoformat(), "pinned": r.pinned,
             "unpinned_at": r.unpinned_at.isoformat() if r.unpinned_at else None} for r in rows]


HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"


class PromoSettings(StrictInput):
    enabled: bool | None = None
    interval_hours: float | None = Field(None, ge=6, le=168)
    blocked_utc: list[str] | None = Field(None, max_length=8)
    blocked_margin_min: int | None = Field(None, ge=0, le=180)
    pin: bool | None = None
    disabled_variants: list[str] | None = Field(None, max_length=50)
    custom_variants: dict[str, str] | None = None


class WelcomeSettings(StrictInput):
    enabled: bool | None = None
    text: str | None = Field(None, max_length=1500)
    delete_after_min: int | None = Field(None, ge=0, le=1440)
    gap_seconds: int | None = Field(None, ge=10, le=3600)


class AnnounceSettings(StrictInput):
    enabled: bool | None = None
    trigger: Literal["approved", "pending"] | None = None
    max_per_day: int | None = Field(None, ge=0, le=50)


class SettingsIn(StrictInput):
    promo: PromoSettings | None = None
    welcome: WelcomeSettings | None = None
    announce: AnnounceSettings | None = None


@router.put("/partners/admin/settings")
def admin_save_settings(payload: SettingsIn, db: DbSession) -> dict[str, Any]:
    import re

    if payload.promo is not None:
        ch = payload.promo.model_dump(exclude_none=True)
        for t in ch.get("blocked_utc") or []:
            if not re.match(HHMM, t):
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "Blocked times are HH:MM (UTC)")
        cv = ch.get("custom_variants")
        if cv is not None:
            if len(cv) > 20:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "At most 20 custom variants")
            for k, v in cv.items():
                if not re.match(r"^[a-z0-9_]{1,24}$", k) or len(v) > 1500:
                    raise HTTPException(status.HTTP_400_BAD_REQUEST, "Variant ids: a-z, 0-9, _ (24 max); text up to 1500 characters")
                if v.strip() and promo.render(db, v, "promo_test") is None:
                    raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Variant {k}: use only {{vpn}}, {{antiscam}}, {{hl}} and {{hl_line}}")
                if v.strip() and "affiliate" not in v.lower():
                    raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Variant {k}: keep an affiliate disclosure line")
        registry.save_config(db, "partners.promo", ch)
    if payload.welcome is not None:
        registry.save_config(db, "partners.welcome", payload.welcome.model_dump(exclude_none=True))
    if payload.announce is not None:
        registry.save_config(db, "partners.announce", payload.announce.model_dump(exclude_none=True))
    return admin_settings(db)


class PreviewIn(StrictInput):
    kind: Literal["promo", "welcome", "announce"]
    variant: str | None = Field(None, max_length=40)
    text: str | None = Field(None, max_length=1500)


@router.post("/partners/admin/preview")
def admin_preview(payload: PreviewIn, db: DbSession) -> dict[str, Any]:
    """The rendered text, exactly as it would be sent. Nothing is sent to Telegram."""
    if payload.kind == "promo":
        tpl = payload.text or promo.variants(db).get(payload.variant or "") or promo.VARIANTS.get(payload.variant or "")
        if not tpl:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown variant")
        text = promo.render(db, tpl, "promo_preview")
        if text is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "This text can't be rendered (unknown placeholder, or a Surfshark link is missing)")
        return {"html": text}
    if payload.kind == "welcome":
        if payload.text is not None:
            return {"html": welcome.text(db, "Ann", payload.text), "batch_html": welcome.text(db, None, payload.text)}
        return {"html": welcome.text(db, "Ann"), "batch_html": welcome.text(db, None)}
    from app.partners import announce

    return {"anonymous": announce.ANON, "named": announce.NAMED, "batch": announce.BATCH}


class OfferIn(StrictInput):
    url: str | None = Field(None, max_length=500)
    tracking: Literal["none", "tune"] | None = None
    provider_offer_id: str | None = Field(None, max_length=32, pattern=r"^[0-9]{0,32}$")
    enabled: bool | None = None
    blurb: str | None = Field(None, max_length=255)


@router.put("/partners/admin/offers/{slug}")
def admin_offer(slug: str, payload: OfferIn, db: DbSession) -> dict[str, Any]:
    o = registry.offer(db, slug)
    if o is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown offer")
    ch = payload.model_dump(exclude_none=True)
    if "url" in ch:
        if o.use_referral_setting:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "This link is set in Admin › Trading Bot Access (the referral link)")
        if not registry.host_allowed(registry.partner_of(db, o), ch["url"].strip()):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "The link must be https on the partner's own domain")
        o.url = ch["url"].strip()
    if "tracking" in ch:
        o.tracking = ch["tracking"]
    if "provider_offer_id" in ch:
        o.provider_offer_id = ch["provider_offer_id"] or None
    if "enabled" in ch:
        o.enabled = ch["enabled"]
    if "blurb" in ch:
        o.blurb = ch["blurb"].strip()
    o.updated_at = utcnow()
    db.commit()
    return stats.overview(db, utcnow())


@router.post("/partners/admin/sync")
async def admin_sync(db: DbSession) -> dict[str, Any]:
    """Read conversions now (no Telegram message: thank-yous go out from the hourly job only)."""
    import asyncio

    from app.partners import sync

    now = utcnow()
    out: dict[str, Any] = {}
    st = dict(registry.state(db, sync.STATE).value or {})
    for p in registry.partners(db):
        if p.provider != "tune" or not p.enabled:
            continue
        res = await asyncio.to_thread(sync.fetch, db, p, now)
        if not res.connected:
            out[p.slug] = "not connected"
            continue
        out[p.slug] = {**sync.store(db, p, res.conversions, now), "error": res.error}
        e = dict(st.get(p.slug) or {})
        e.update({"connected": True, "last_try": now.isoformat(), "calls": res.calls, "error": res.error})
        if res.error is None:
            e["last_ok"] = now.isoformat()
            e.setdefault("first_ok", now.isoformat())
        st[p.slug] = e
    row = registry.state(db, sync.STATE)
    row.value, row.updated_at = st, now
    db.commit()
    return out

