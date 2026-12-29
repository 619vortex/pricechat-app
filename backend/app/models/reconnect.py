"""Kiwi Reconnect (owner, 2026-12-01): twice a day, one member of @thepricechat who took part before but has been quiet for 14+ days is
tagged once in the group with a friendly question. See app/community/reconnect.py and docs/kiwi-reconnect/README.md."""

from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin, UTCDateTime


class KrSettings(Base):
    """One row: what the owner can tune in Admin › Community › Kiwi Reconnect. Whether anything is posted at all is the Railway variable
    KIWI_RECONNECT_MODE (off | shadow | live); `paused` stops it from the admin panel."""

    __tablename__ = "kr_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    paused: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Dubai", server_default="Asia/Dubai", nullable=False)
    windows: Mapped[str] = mapped_column(String(64), default="11:00-14:00,18:00-22:00", server_default="11:00-14:00,18:00-22:00", nullable=False)
    min_messages: Mapped[int] = mapped_column(Integer, default=3, server_default="3", nullable=False)  # earlier public messages needed
    inactive_days: Mapped[int] = mapped_column(Integer, default=14, server_default="14", nullable=False)
    max_inactive_days: Mapped[int] = mapped_column(Integer, default=180, server_default="180", nullable=False)  # older: probably gone
    cooldown_days: Mapped[int] = mapped_column(Integer, default=60, server_default="60", nullable=False)
    return_messages: Mapped[int] = mapped_column(Integer, default=3, server_default="3", nullable=False)  # "returned": this many in 7 days
    state: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)  # the day's randomised slot times


class KrOptOut(IdMixin, TimestampMixin, Base):
    """A member who never wants to be tagged. Permanent until they (/reconnect_on) or an admin undo it."""

    __tablename__ = "kr_optouts"

    user_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    user_name: Mapped[str | None] = mapped_column(String(128))
    via: Mapped[str] = mapped_column(String(16), nullable=False)  # command | button | admin
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)


class KrMemberStatus(IdMixin, TimestampMixin, Base):
    """The last membership change seen for a person in the community group (from Telegram's chat_member updates and live checks)."""

    __tablename__ = "kr_member_status"
    __table_args__ = (UniqueConstraint("chat_id", "user_id"),)

    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # member | restricted | left | kicked | administrator | creator
    seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class KrTag(IdMixin, TimestampMixin, Base):
    """One pick: a tag posted (live) or only drafted (shadow), and what happened in the 7 days after it."""

    __tablename__ = "kr_tags"
    __table_args__ = (Index("ix_kr_tags_user", "user_id", "picked_at"),)

    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    user_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    slot: Mapped[str] = mapped_column(String(32), nullable=False)  # "2026-12-01#1": the day (owner timezone) and slot
    mode: Mapped[str] = mapped_column(String(8), nullable=False)  # shadow | live
    status: Mapped[str] = mapped_column(String(12), nullable=False)  # drafted (shadow) | posted | failed
    picked_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    topic: Mapped[str] = mapped_column(String(64), default="", nullable=False)  # what the question was about (e.g. "SOL", "markets")
    template: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    detail: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)  # eligible count, last message date, earlier messages, error
    last_message_at: Mapped[datetime | None] = mapped_column(UTCDateTime())  # their last message before the pick
    replied_at: Mapped[datetime | None] = mapped_column(UTCDateTime())  # first message after the pick
    replied_to_tag: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # a reply to the tag itself
    messages_7d: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    returned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    opted_out: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # opted out after this tag
    settled_at: Mapped[datetime | None] = mapped_column(UTCDateTime())  # 7 days on: final
