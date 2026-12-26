"""Group captcha (owner, 2026-12-26): someone who joins the community group is muted until they tap "I'm human".

One row per person still to tap. The row goes when they tap (unmuted) or when the time runs out (removed from the group: a ban
followed at once by an unban, so they can join again).
"""

from datetime import datetime

from sqlalchemy import BigInteger, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UTCDateTime


class GroupCaptcha(Base):
    __tablename__ = "group_captchas"
    __table_args__ = (UniqueConstraint("chat_id", "user_id", name="uq_group_captchas_chat_user"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    name: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)
    message_id: Mapped[int | None] = mapped_column(BigInteger)  # the captcha message with the button
    join_message_id: Mapped[int | None] = mapped_column(BigInteger)  # Telegram's "X joined the group" line, removed on a kick
    deadline: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)


class GroupLock(Base):
    """/underattack (owner, 2026-12-26): while a row exists for a group, everyone who joins it is removed at once (ban + unban)."""

    __tablename__ = "group_locks"

    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    by_user: Mapped[int | None] = mapped_column(BigInteger)
    since: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)


class GroupCaptchaOff(Base):
    """/captcha (owner, 2026-12-26): while a row exists for a group, people who join it are not asked the captcha."""

    __tablename__ = "group_captcha_off"

    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    by_user: Mapped[int | None] = mapped_column(BigInteger)
    since: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
