"""Kiwi Services (owner, 2026-12-17): one Telegram account for every Kiwi service, a shared usage ledger, genuine-use days, Notify me
subscriptions and the menu's funnel events. No prompt or message text is ever stored in any of these tables.
"""

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Date, Float, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, UTCDateTime


class KiwiUsage(IdMixin, Base):
    """One finished (or refused) unit of work for a member: service, units, cost and outcome. meta never holds the request's text."""

    __tablename__ = "kiwi_usage"
    __table_args__ = (Index("ix_kiwi_usage_member_service_at", "member_id", "service", "created_at"),
                      Index("ix_kiwi_usage_service_at", "service", "created_at"))

    member_id: Mapped[int | None] = mapped_column(ForeignKey("members.id", ondelete="SET NULL"))
    tg_user_id: Mapped[int | None] = mapped_column(BigInteger)
    service: Mapped[str] = mapped_column(String(16), nullable=False)
    units: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    unit_kind: Mapped[str] = mapped_column(String(16), default="", nullable=False)  # message | report | picture | clip | gb ...
    cost_usd: Mapped[float | None] = mapped_column(Float)  # None = no price set in Admin yet (never guessed)
    gpu_seconds: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    outcome: Mapped[str] = mapped_column(String(8), nullable=False)  # ok | limited | blocked | failed
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    meta: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class KiwiActiveDay(IdMixin, Base):
    """A member who genuinely used a Kiwi service on a UTC day (a finished job; opening a menu never counts). Kiwi VPN's days stay in
    vpn_active_days and are joined in at query time (app/kiwi/ledger.py), so the 5-minute VPN sync writes one table only."""

    __tablename__ = "kiwi_active_days"
    __table_args__ = (UniqueConstraint("day", "member_id", "service", name="uq_kiwi_active_days"),)

    day: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id", ondelete="CASCADE"), index=True, nullable=False)
    service: Mapped[str] = mapped_column(String(16), nullable=False)


class KiwiNotify(IdMixin, Base):
    """Notify me: one row per Telegram user per service. notified_at = the one message was sent (never a second)."""

    __tablename__ = "kiwi_notify"
    __table_args__ = (UniqueConstraint("tg_user_id", "service", name="uq_kiwi_notify_user_service"),)

    tg_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    service: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    notified_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class KiwiEvent(IdMixin, Base):
    """The Kiwi Services funnel: click (src), view, registered, notify_on, notify_off, notify_sent, limit, plus_interest, promo_post.
    service = which service or promo slot; never any message text."""

    __tablename__ = "kiwi_events"
    __table_args__ = (Index("ix_kiwi_events_kind_at", "kind", "at"), Index("ix_kiwi_events_user_kind", "tg_user_id", "kind"))

    at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    tg_user_id: Mapped[int | None] = mapped_column(BigInteger)
    member_id: Mapped[int | None] = mapped_column(Integer)
    service: Mapped[str] = mapped_column(String(16), default="", server_default="", nullable=False)
    src: Mapped[str] = mapped_column(String(24), default="", server_default="", nullable=False)
