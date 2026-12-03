"""Community AI consent (2026-12-03): a Telegram member's explicit, per-chat permission for Price Chat's AI to read their messages in
that group. Telegram's terms (telegram.org/tos/content-licensing, core.telegram.org/api/terms 1.5, bot-developers 4.3) allow AI
processing of other people's messages only with each person's explicit, informed, affirmative and continued consent, limited to the
chat it was given in. See app/community/ai_consent.py."""

from datetime import datetime

from sqlalchemy import BigInteger, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin, UTCDateTime


class TgAiConsent(IdMixin, TimestampMixin, Base):
    """The current answer of one person in one chat. No row = no consent (the default for everyone)."""

    __tablename__ = "tg_ai_consents"
    __table_args__ = (UniqueConstraint("chat_id", "user_id"),)

    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    user_name: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # granted | withdrawn
    version: Mapped[str] = mapped_column(String(16), nullable=False)  # the consent text's version the person agreed to
    granted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())  # only messages sent from this moment on are covered
    withdrawn_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    via: Mapped[str] = mapped_column(String(16), nullable=False)  # button | command | admin


class TgAiConsentEvent(IdMixin, Base):
    """Every grant and withdrawal, append-only, with the exact wording the person was shown (the audit trail)."""

    __tablename__ = "tg_ai_consent_events"
    __table_args__ = (Index("ix_tg_ai_consent_events_chat_user", "chat_id", "user_id"),)

    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)  # 0 = every chat (a withdrawal sent in a private chat)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)  # granted | withdrawn
    version: Mapped[str] = mapped_column(String(16), nullable=False)
    wording: Mapped[str] = mapped_column(Text, nullable=False)  # exactly what was on screen when they tapped / sent the command
    via: Mapped[str] = mapped_column(String(16), nullable=False)
    at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
