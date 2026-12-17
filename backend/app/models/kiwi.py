"""Kiwi Services (owner, 2026-12-17): one Telegram account for every Kiwi service, a shared usage ledger, genuine-use days, Notify me
subscriptions and the menu's funnel events. No prompt or message text is ever stored in any of these tables.
"""

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Date, Float, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint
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


class KiwiJob(Base):
    """One customer job for the Spark's customer worker (docs/kiwi/WORKER_CONTRACT.md): queued -> leased -> done | failed, or
    expired (nobody took it in time). input / output / file are wiped within minutes of delivery (wiped_at); the row then keeps only
    numbers (timings, GPU seconds, tokens, model, error code) for Admin › Kiwi Services. Customer jobs only: the owner's personal
    Vortex channel (cm_llm_jobs / ts_assist_jobs, /api/vortex/*) never reads this table and the customer worker never reads those."""

    __tablename__ = "kiwi_jobs"
    __table_args__ = (Index("ix_kiwi_jobs_status_kind_created", "status", "kind", "created_at"),
                      Index("ix_kiwi_jobs_user_kind_status", "tg_user_id", "kind", "status"),
                      Index("ix_kiwi_jobs_created", "created_at"))

    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # uuid4
    kind: Mapped[str] = mapped_column(String(24), nullable=False)  # ai.chat | sec.research | image.generate | audio.tts
    service: Mapped[str] = mapped_column(String(16), nullable=False)  # the registry key: ai | sec | images | audio
    member_id: Mapped[int | None] = mapped_column(ForeignKey("members.id", ondelete="SET NULL"))
    tg_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(8), nullable=False)  # queued | leased | done | failed | expired
    input: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    output: Mapped[str | None] = mapped_column(Text)
    file: Mapped[bytes | None] = mapped_column(LargeBinary)
    file_mime: Mapped[str] = mapped_column(String(32), default="", server_default="", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    worker_id: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)
    lease_until: Mapped[datetime | None] = mapped_column(UTCDateTime())
    status_msg_id: Mapped[int | None] = mapped_column(BigInteger)  # the "working on it" message the result replaces
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    leased_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    delivered_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    wiped_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    queue_ms: Mapped[int | None] = mapped_column(Integer)  # created -> first lease
    run_ms: Mapped[int | None] = mapped_column(Integer)  # the worker's wall time for the job
    total_ms: Mapped[int | None] = mapped_column(Integer)  # created -> result received
    gpu_seconds: Mapped[float] = mapped_column(Float, default=0.0, server_default="0", nullable=False)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    model: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)
    error: Mapped[str] = mapped_column(String(32), default="", server_default="", nullable=False)
    cost_usd: Mapped[float | None] = mapped_column(Float)  # from Admin's prices; None = no price set (never guessed)
