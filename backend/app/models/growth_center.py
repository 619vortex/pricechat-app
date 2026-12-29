"""Price Chat Growth Center, measurement only (migration 0150): first-party growth measurement. Nothing here is ever sent anywhere.

gc_links:    named Telegram invite links for @thepricechat, one per acquisition source (created only when an admin clicks Create links).
gc_joins:    every join and leave of the community group the bot saw, with the invite link Telegram named, and when that Telegram
             account was later linked to a Passport.
gc_visits:   website visits per day, page and source (counts only).
gc_visitors: today's and yesterday's visitor keys (a salted hash per device per day, never an IP), deleted after a day.
gc_salts:    the random salt for each day's visitor keys; deleted with them, so old keys can't be recomputed.
gc_signups:  the first source of a website visit that ended in a new Passport.
gc_lessons:  lessons drawn from first-party numbers (no AI), each with its evidence, and its before/after verdict once applied.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, Float, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin, UTCDateTime


class GcLink(IdMixin, TimestampMixin, Base):
    __tablename__ = "gc_links"
    __table_args__ = (UniqueConstraint("name"),)

    source: Mapped[str] = mapped_column(String(16), nullable=False)
    label: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(32), nullable=False)  # the name Telegram reports on each join
    url: Mapped[str] = mapped_column(String(120), nullable=False)
    chat: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class GcJoin(IdMixin, TimestampMixin, Base):
    __tablename__ = "gc_joins"
    __table_args__ = (UniqueConstraint("event_key"), Index("ix_gc_joins_user", "tg_user_id"), Index("ix_gc_joins_at", "joined_at"))

    event_key: Mapped[str] = mapped_column(String(80), nullable=False)
    tg_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)  # join | leave
    joined_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)  # when it happened (join or leave)
    link_name: Mapped[str | None] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(16), default="unattributed", server_default="unattributed", nullable=False)
    is_bot: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    linked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())  # the Telegram account was linked to a Passport (first time)
    linked_member_id: Mapped[int | None] = mapped_column(Integer)


class GcVisit(IdMixin, Base):
    __tablename__ = "gc_visits"
    __table_args__ = (UniqueConstraint("day", "path", "source", "campaign"),)

    day: Mapped[str] = mapped_column(String(10), nullable=False)
    path: Mapped[str] = mapped_column(String(80), nullable=False)
    source: Mapped[str] = mapped_column(String(24), nullable=False)
    campaign: Mapped[str] = mapped_column(String(40), default="", server_default="", nullable=False)
    views: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    visitors: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)  # new visitor keys that day


class GcVisitor(IdMixin, Base):
    __tablename__ = "gc_visitors"
    __table_args__ = (UniqueConstraint("day", "vkey"),)

    day: Mapped[str] = mapped_column(String(10), nullable=False)
    vkey: Mapped[str] = mapped_column(String(24), nullable=False)
    source: Mapped[str] = mapped_column(String(24), nullable=False)  # the visitor's first source that day


class GcSalt(IdMixin, Base):
    __tablename__ = "gc_salts"
    __table_args__ = (UniqueConstraint("day"),)

    day: Mapped[str] = mapped_column(String(10), nullable=False)
    salt: Mapped[str] = mapped_column(String(64), nullable=False)


class GcSignup(IdMixin, TimestampMixin, Base):
    __tablename__ = "gc_signups"
    __table_args__ = (UniqueConstraint("member_id"),)

    member_id: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(String(24), nullable=False)
    campaign: Mapped[str] = mapped_column(String(40), default="", server_default="", nullable=False)


class GcLesson(IdMixin, TimestampMixin, Base):
    __tablename__ = "gc_lessons"
    __table_args__ = (Index("ix_gc_lessons_key", "key"),)

    key: Mapped[str] = mapped_column(String(64), nullable=False)  # generator:segment, so the same finding is updated, not repeated
    generator: Mapped[str] = mapped_column(String(32), nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False)  # one plain sentence, with its numbers and sample sizes
    action: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)  # what to try
    metric: Mapped[str] = mapped_column(String(32), nullable=False)  # rules.METRICS: what the verdict measures
    segment: Mapped[str] = mapped_column(String(32), default="all", server_default="all", nullable=False)  # a source key, or "all"
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # numbers, sample sizes, period
    status: Mapped[str] = mapped_column(String(20), default="proposed", server_default="proposed", nullable=False)
    applied_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    applied_by: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)
    baseline_value: Mapped[float | None] = mapped_column(Float)  # percent, the period before applied_at
    baseline_n: Mapped[int | None] = mapped_column(Integer)
    after_value: Mapped[float | None] = mapped_column(Float)  # percent, the same-length period after applied_at
    after_n: Mapped[int | None] = mapped_column(Integer)
    verdict_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    dismissed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
