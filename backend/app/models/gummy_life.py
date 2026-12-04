"""GUMMY Life Support (2026-12-02): one caretaker per Telegram account. The shared GUMMY himself is one JSON document in ex_settings
("gummy_life"). See app/gummy_game."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, Index, Integer, String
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


class GgReward(IdMixin, Base):
    """Daily care goals (app/gummy_game/goals.py): the ledger. complete = a day's goals done (amount 0); claim = +1 to the Passport's reward
    balance; withdraw = the balance on its way to the member's wallet (negative). One of each per Passport, and per Telegram account, per ref
    (the goal day). Amounts are whole tokens."""

    __tablename__ = "gg_rewards"
    __table_args__ = (Index("ux_gg_rewards_member", "character", "kind", "member_id", "ref", unique=True),
                      Index("ux_gg_rewards_tg", "character", "kind", "tg_user_id", "ref", unique=True))

    at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
    character: Mapped[str] = mapped_column(String(12), nullable=False)
    kind: Mapped[str] = mapped_column(String(12), nullable=False)  # complete | claim | withdraw
    member_id: Mapped[int | None] = mapped_column(Integer, index=True)
    tg_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    ref: Mapped[str] = mapped_column(String(24), nullable=False)
    amount: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)  # done | credited | requested | sent | paid | cancelled
    sig: Mapped[str | None] = mapped_column(String(100))
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class GgLeague(IdMixin, Base):
    """The Tamagotchi League's results, kept for good (app/gummy_game/league.py): kind day (ref = the Dubai day) or season (ref = the week).
    Rows are only ever added."""

    __tablename__ = "gg_league"
    __table_args__ = (Index("ux_gg_league", "kind", "ref", unique=True),)

    at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    ref: Mapped[int] = mapped_column(Integer, nullable=False)
    winner: Mapped[str | None] = mapped_column(String(12))  # gummy | baked | none: a draw
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class GgTeam(IdMixin, Base):
    """The side a person is on (app/gummy_game/teams.py): gummy or baked, settled for the season of `week`."""

    __tablename__ = "gg_teams"

    tg_user_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    team: Mapped[str] = mapped_column(String(8), nullable=False)
    week: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)


class TgAdUser(IdMixin, Base):
    """Telegram Ads onboarding (app/gummy_game/ads.py): one row per Telegram account that pressed Start from a campaign link (the first one
    counts). Times only; never message text."""

    __tablename__ = "tg_ad_users"

    tg_user_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    campaign: Mapped[str] = mapped_column(String(24), index=True, nullable=False)
    link_who: Mapped[str] = mapped_column(String(8), nullable=False)  # gummy | baked | both
    who: Mapped[str | None] = mapped_column(String(8))  # the bear they chose first
    existing: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # already played or had a Passport
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
    picked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    acted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    joined_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    group_acted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class GgActivity(IdMixin, Base):
    """The game's activity log, privacy-conscious (2026-12-04, app/gummy_game/activity.py): one row per tap that counted. `who` is a salted
    hash of the Telegram id (never the id, never a name). Rows older than 90 days are deleted by the minute job (once a day)."""

    __tablename__ = "gg_activity"
    __table_args__ = (Index("ix_gg_activity_game_at", "game", "at"),)

    at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
    game: Mapped[str] = mapped_column(String(8), nullable=False)  # gummy | baked
    who: Mapped[str] = mapped_column(String(32), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # feed, slap, wash, clean, water, fix, full, heal...
    private: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # tapped in the private chat (menu, goals) or the group
