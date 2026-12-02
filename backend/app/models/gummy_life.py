"""GUMMY Life Support (2026-12-02): one caretaker per Telegram account. The shared GUMMY himself is one JSON document in ex_settings
("gummy_life"). See app/gummy_game."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, UTCDateTime, utcnow


class GgPlayer(IdMixin, Base):
    """A caretaker: points (all time, today, this week), action counts, cooldowns, achievements (engine.new_player's fields in
    `data`). member_id: their Kiwi Passport, when the Telegram account is linked (achievements show there)."""

    __tablename__ = "gg_players"

    tg_user_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    member_id: Mapped[int | None] = mapped_column(Integer, index=True)
    points: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)


class BkPlayer(IdMixin, Base):
    """A caretaker of BAKED: the same fields as GgPlayer, his own records (0142)."""

    __tablename__ = "bk_players"

    tg_user_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    member_id: Mapped[int | None] = mapped_column(Integer, index=True)
    points: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
