"""Price Chat Growth Center (migration 0128): first-party growth measurement and its small, capped Telegram actions.

gc_links:    named Telegram invite links for @thepricechat, one per acquisition source (the bot creates them).
gc_joins:    every join and leave of the community group the bot saw, with the invite link Telegram named.
gc_visits:   website visits per day, page and source (counts only).
gc_visitors: today's and yesterday's visitor keys (a salted hash per device per day, never an IP), deleted after a day.
gc_salts:    the random salt for each day's visitor keys; deleted with them, so old keys can't be recomputed.
gc_signups:  the first source of a website visit that ended in a new Passport.
gc_nudges:   the bot's one-time Passport nudges and welcomes: to whom, when, deleted when, clicked and converted.
gc_daily:    the dashboard's daily numbers (recomputed from the tables above and existing ones).
gc_digests:  weekly community digests: draft, then sent (or skipped) by the owner or on schedule.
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


class GcNudge(IdMixin, TimestampMixin, Base):
    __tablename__ = "gc_nudges"
    __table_args__ = (UniqueConstraint("kind", "tg_user_id"), Index("ix_gc_nudges_sent", "sent_at"), UniqueConstraint("token"))

    kind: Mapped[str] = mapped_column(String(10), nullable=False)  # passport | welcome
    tg_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    first_name: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reply_to: Mapped[int | None] = mapped_column(Integer)
    message_id: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), nullable=False)  # dry | sent | failed
    sent_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    token: Mapped[str] = mapped_column(String(24), nullable=False)  # the button's first-party link: /api/members/g/<token>
    clicked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    converted_member_id: Mapped[int | None] = mapped_column(Integer)
    converted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # active days, pending Predictor XP ...
    error: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)


class GcDaily(IdMixin, Base):
    __tablename__ = "gc_daily"
    __table_args__ = (UniqueConstraint("day", "metric", "key"),)

    day: Mapped[str] = mapped_column(String(10), nullable=False)
    metric: Mapped[str] = mapped_column(String(32), nullable=False)
    key: Mapped[str] = mapped_column(String(32), default="", server_default="", nullable=False)
    value: Mapped[float] = mapped_column(Float, default=0, nullable=False)


class GcDigest(IdMixin, TimestampMixin, Base):
    __tablename__ = "gc_digests"
    __table_args__ = (UniqueConstraint("week"),)

    week: Mapped[str] = mapped_column(String(10), nullable=False)  # the Monday it covers up to
    status: Mapped[str] = mapped_column(String(10), nullable=False)  # draft | sent | skipped | failed
    text: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    chat: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)
    message_id: Mapped[int | None] = mapped_column(Integer)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    sent_by: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
