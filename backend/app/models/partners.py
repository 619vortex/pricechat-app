"""Affiliate partners (owner, 2026-12-27: Surfshark as Price Chat's first official partner, built to take more later).

pt_partners / pt_offers: who we promote and the links we send people to (seeded by migration 0161; the owner edits them in Admin ›
Partners). pt_clicks: one row per counted click on /api/go/{offer} (placement, time, coarse source; never an IP, user agent or member).
pt_conversions: what the partner's own affiliate API reports, one row per provider conversion id, with its status history.
pt_announcements: one row per conversion thanked (unique per mode: never announced twice).
pt_promo_posts: each promotional post in the community group (variant, message id, pin state).
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, false, true
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin, UTCDateTime


class PtPartner(IdMixin, TimestampMixin, Base):
    __tablename__ = "pt_partners"

    slug: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)  # surfshark / hyperliquid
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)  # tune / hyperliquid / none: where conversions come from
    # the hosts an offer of this partner may redirect to (comma list): /api/go never sends anyone anywhere else
    allowed_hosts: Mapped[str] = mapped_column(String(255), default="", server_default="", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true(), nullable=False)
    sort: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)


class PtOffer(IdMixin, TimestampMixin, Base):
    __tablename__ = "pt_offers"

    partner_id: Mapped[int] = mapped_column(ForeignKey("pt_partners.id", ondelete="CASCADE"), nullable=False)
    slug: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)  # surfshark-vpn / surfshark-antiscam / hyperliquid
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    blurb: Mapped[str] = mapped_column(String(255), default="", server_default="", nullable=False)  # one modest line for the website
    # the affiliate link. Empty + use_referral_setting: Hyperliquid's link from Admin › Trading Bot Access (TbSettings.referral_url)
    url: Mapped[str] = mapped_column(String(500), default="", server_default="", nullable=False)
    use_referral_setting: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    # tracking parameters added to the link: "none" (the short link, unknown whether it passes them) or "tune" (aff_sub / aff_sub2 /
    # aff_click_id on a TUNE aff_c link)
    tracking: Mapped[str] = mapped_column(String(16), default="none", server_default="none", nullable=False)
    provider_offer_id: Mapped[str | None] = mapped_column(String(32))  # the TUNE offer id, to map reported conversions to this offer
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true(), nullable=False)
    sort: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)


class PtClick(IdMixin, Base):
    """One counted click on /api/go/{offer}: no IP, user agent or member id. `token` is set only when a member who opted in to being
    thanked by name opened their own link (it is their opaque partner token, never a name)."""

    __tablename__ = "pt_clicks"
    __table_args__ = (Index("ix_pt_clicks_at", "at"), Index("ix_pt_clicks_offer_at", "offer_id", "at"))

    at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    offer_id: Mapped[int] = mapped_column(ForeignKey("pt_offers.id", ondelete="CASCADE"), nullable=False)
    placement: Mapped[str] = mapped_column(String(32), nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    click_id: Mapped[str] = mapped_column(String(24), unique=True, nullable=False)  # our aff_click_id
    token: Mapped[str | None] = mapped_column(String(24))


class PtConversion(IdMixin, Base):
    """A conversion as the partner's API reports it. Money fields are None when the API doesn't report them (never 0)."""

    __tablename__ = "pt_conversions"
    __table_args__ = (UniqueConstraint("partner_id", "provider_id", name="uq_pt_conversions_partner_provider"),
                      Index("ix_pt_conversions_at", "converted_at"))

    partner_id: Mapped[int] = mapped_column(ForeignKey("pt_partners.id", ondelete="CASCADE"), nullable=False)
    offer_id: Mapped[int | None] = mapped_column(ForeignKey("pt_offers.id", ondelete="SET NULL"))
    provider_id: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_offer_id: Mapped[str | None] = mapped_column(String(32))
    offer_name: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # pending / approved / rejected / reversed / unknown
    payout: Mapped[float | None] = mapped_column(Float)
    sale_amount: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str | None] = mapped_column(String(8))
    placement: Mapped[str | None] = mapped_column(String(32))  # aff_sub (ours)
    token: Mapped[str | None] = mapped_column(String(24))  # aff_sub2 (ours: an opted-in member's partner token)
    click_id: Mapped[str | None] = mapped_column(String(64))
    converted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    status_changed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    history: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # [{"status", "at"}]


class PtAnnouncement(IdMixin, Base):
    """A conversion thanked in Telegram: at most once per mode (a preview to the owner doesn't use up the group's thank-you)."""

    __tablename__ = "pt_announcements"
    __table_args__ = (UniqueConstraint("conversion_id", "mode", name="uq_pt_announcements_conversion_mode"),)

    conversion_id: Mapped[int] = mapped_column(ForeignKey("pt_conversions.id", ondelete="CASCADE"), nullable=False)
    at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    mode: Mapped[str] = mapped_column(String(8), nullable=False)  # preview / live
    named: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    message_id: Mapped[int | None] = mapped_column(BigInteger)


class PtPromoPost(IdMixin, Base):
    __tablename__ = "pt_promo_posts"
    __table_args__ = (Index("ix_pt_promo_posts_sent", "sent_at"),)

    variant: Mapped[str] = mapped_column(String(32), nullable=False)
    mode: Mapped[str] = mapped_column(String(8), nullable=False)  # preview / live
    chat_id: Mapped[str] = mapped_column(String(64), nullable=False)
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    sent_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    pinned: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    unpinned_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    text: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
