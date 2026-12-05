"""Telegram Pulse (owner, 2026-12-03; app/pulse): own-channel measurement and shadow / approval candidates for the announcement channel.

- pl_state: one row, the job's own state (last runs, problems such as "the account is not a member of the channel").
- pl_subscribers: the channel's subscriber count, about once an hour (Bot API getChatMemberCount).
- pl_posts: one of OUR channel's posts (chat + message id), linked to nd_telegram_posts for its lane: the latest reaction totals (Bot API
  message_reaction_count updates), views / forwards when PULSE_OWN_VIEWS is on, and snapshots at about 1 h, 6 h, 24 h and 72 h.
- pl_candidates: a story Pulse is following (Trending Topics, Radar early themes, News Desk events the Terminal's relevance filters skipped,
  manual "seen in Telegram News" submissions): scope decision, verification, draft, publication decision and coverage.
- pl_decisions: every decision with its reason (scope, verification, the adaptive limit, approval, sending).
Nothing here reads other channels' engagement: that needs the owner's terms check first.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, Float, Index, Integer, LargeBinary, String, Text, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin, UTCDateTime


class PlState(Base):
    __tablename__ = "pl_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    state: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class PlSubscriber(IdMixin, Base):
    __tablename__ = "pl_subscribers"
    __table_args__ = (Index("ix_pl_subscribers_at", "at"),)

    chat: Mapped[str] = mapped_column(String(64), nullable=False)
    chat_id: Mapped[int | None] = mapped_column(BigInteger)
    count: Mapped[int] = mapped_column(Integer, nullable=False)
    at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class PlPost(IdMixin, TimestampMixin, Base):
    __tablename__ = "pl_posts"
    __table_args__ = (UniqueConstraint("chat_id", "message_id", name="uq_pl_posts_chat_message"), Index("ix_pl_posts_published", "published_at"))

    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    tg_post_id: Mapped[int | None] = mapped_column(Integer)  # nd_telegram_posts.id
    lane: Mapped[str] = mapped_column(String(16), default="", nullable=False)  # market | levels | desk_slot | breaking | desk_news | pulse ...
    headline: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    reactions: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # {emoji: count}, the latest totals
    reactions_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reactions_at: Mapped[datetime | None] = mapped_column(UTCDateTime())  # Telegram's time of that update
    views: Mapped[int | None] = mapped_column(Integer)
    forwards: Mapped[int | None] = mapped_column(Integer)
    views_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    snapshots: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # {"1h": {at, reactions, views, forwards}, ...}


class PlCandidate(IdMixin, TimestampMixin, Base):
    __tablename__ = "pl_candidates"
    __table_args__ = (Index("ix_pl_candidates_status", "status", "last_seen"), Index("ix_pl_candidates_first_seen", "first_seen"))

    key: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)  # tt:<topic key> | rd:<early id> | nd:<event id> | manual:<hash>
    origin: Mapped[str] = mapped_column(String(12), nullable=False)  # trending | radar | desk | manual
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    link: Mapped[str | None] = mapped_column(String(500))  # a manual submission's link
    note: Mapped[str | None] = mapped_column(Text)  # a manual submission's note
    category: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    scope_ok: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    scope_reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    origins: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # [{origin, key, momentum, at}]: every input that tells this story
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)  # the unified ranking (app/pulse/ranking), 0-100
    stage: Mapped[str] = mapped_column(String(14), default="", nullable=False)  # emerging | accelerating | mainstream | steady
    why: Mapped[str] = mapped_column(String(400), default="", nullable=False)  # why it's trending, in one plain sentence
    independent: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # independent reliable sources (owners)
    investigation: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # a manual submission's own investigation
    momentum: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)  # the strongest input's own score, 0-100
    peak: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    growth: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # [[iso, momentum, independent sources], ...] newest last
    sources: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # [{name, url, kind: outlet|primary|signal, title, summary, at}]
    first_seen: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    last_seen: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    verified_by: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    verify_reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    # watching | out_of_scope | held | waiting | would_publish | awaiting_approval | published | rejected | skipped
    status: Mapped[str] = mapped_column(String(18), default="watching", nullable=False)
    draft: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # {text, html, writer, checks, ok, reason, image}
    image_png: Mapped[bytes | None] = mapped_column(LargeBinary)  # the licensed photo, framed for Telegram (approval mode only)
    hold_reason: Mapped[str | None] = mapped_column(Text)
    decision: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # the latest adaptive-limit decision
    would_publish_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    queued_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    tg_post_id: Mapped[int | None] = mapped_column(Integer)
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    coverage: Mapped[str] = mapped_column(String(10), default="open", nullable=False)  # open | covered | missed | skipped
    coverage_reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    covered_by: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # {lane, at, headline, post}
    lead_minutes: Mapped[float | None] = mapped_column(Float)  # detection to (would-)publication


class PlDecision(IdMixin, Base):
    __tablename__ = "pl_decisions"
    __table_args__ = (Index("ix_pl_decisions_at", "at"), Index("ix_pl_decisions_candidate", "candidate_id"))

    candidate_id: Mapped[int | None] = mapped_column(Integer)
    at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    kind: Mapped[str] = mapped_column(String(12), nullable=False)  # scope | verify | draft | limit | approve | reject | send | submit
    ok: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    inputs: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
