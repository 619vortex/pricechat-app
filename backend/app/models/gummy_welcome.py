"""GUMMY Welcome (2026-12-01): a one-time 100 GUMMY welcome reward for creating a Kiwi Passport, and the same one-time claim for
existing members. See app/members/gummy_welcome.py. Claims themselves are reward_claims rows (reward_key "gummy_welcome")."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin, UTCDateTime, utcnow


class GwEvent(IdMixin, Base):
    """Append-only campaign tracking: prompts (group / dm / shadow), cards shown, clicks, opt-outs, registrations, wallets,
    claims and decisions. Telegram user id and/or member id; never message text."""

    __tablename__ = "gw_events"
    __table_args__ = (Index("ix_gw_events_kind_at", "kind", "at"), Index("ix_gw_events_tg_kind", "tg_user_id", "kind"),
                      Index("ix_gw_events_chat_kind_at", "chat_id", "kind", "at"))

    at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    tg_user_id: Mapped[int | None] = mapped_column(BigInteger)
    member_id: Mapped[int | None] = mapped_column(Integer, index=True)
    chat_id: Mapped[int | None] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(24), default="", nullable=False)  # group | dm | command | start | kiwi | join | earn ...
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class GwOptOut(IdMixin, Base):
    """A Telegram user who tapped "Not interested" (or sent /gummy_off): never prompted again. Permanent."""

    __tablename__ = "gw_optouts"

    tg_user_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)


class SolWallet(IdMixin, TimestampMixin, Base):
    """A Solana wallet a member PROVED is theirs by signing a one-time message (ed25519). Only the public address is stored.
    One wallet per member, one member per wallet."""

    __tablename__ = "sol_wallets"

    member_id: Mapped[int] = mapped_column(ForeignKey("members.id", ondelete="CASCADE"), unique=True, nullable=False)
    address: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)  # base58 public key
    verified_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class SolWalletChallenge(IdMixin, Base):
    """The one-time message a member signs to prove a Solana wallet. Single use, expires after a few minutes."""

    __tablename__ = "sol_wallet_challenges"

    member_id: Mapped[int] = mapped_column(ForeignKey("members.id", ondelete="CASCADE"), index=True, nullable=False)
    address: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
