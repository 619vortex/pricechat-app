"""Terminal benchmark (migration 0127, owner 2026-11-29: "make Price Chat Terminal an independent intelligence source").

tb_posts: one post another news desk published, read from its public Telegram channel preview (t.me/s/<channel>, the page Telegram
          serves to anyone without an account). The post's own time is Telegram's, so how often we read doesn't change any delay we
          measure. `outcome` is how our coverage compared (see app/terminal/benchmark.py); `removed_at`: the post was no longer on the
          page when we read that range again (deleted: a correction signal). Nothing here is ever republished.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, Float, Index, Integer, String, Text, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin, UTCDateTime


class TbPost(IdMixin, TimestampMixin, Base):
    __tablename__ = "tb_posts"
    __table_args__ = (UniqueConstraint("source", "message_id", name="uq_tb_posts_source_message"), Index("ix_tb_posts_posted", "posted_at"))

    source: Mapped[str] = mapped_column(String(40), nullable=False)  # the channel's handle (app/terminal/benchmark.COMPETITORS)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    headline: Mapped[str] = mapped_column(String(300), nullable=False)  # the text without "JUST IN:" and emoji, for matching
    posted_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    removed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    features: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # style: prefix, length, emoji, cashtags, links, media
    # in_scope / out_of_scope, then: we_first | we_later | seen_not_posted | not_seen | pending (too new to judge)
    outcome: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    match: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # what of ours it matched, delays, the reason we held it


class EdDecision(IdMixin, TimestampMixin, Base):
    """The AI editor's decision on one story (migration 0128, app/terminal/editor.py). A story is a cluster of feed items (or a benchmark
    lead); `sources` grows as outlets report it, `confirmed_at` is when it became independently confirmed. Shadow: `would_publish_at` is
    when the editor's "publish" would have gone out, nothing is posted. `label` / `correct` come later from what happened."""

    __tablename__ = "ed_decisions"
    __table_args__ = (Index("ix_ed_decisions_seen", "first_seen"), Index("ix_ed_decisions_status", "status"))

    key: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)  # story:<first nd_stories id> | lead:<channel>:<message id>
    lane: Mapped[str] = mapped_column(String(10), nullable=False)  # news | lead
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    first_seen: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    sources: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # [{name, tier, at, title, link, kind?}]
    confirmed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # new -> asked (job queued) -> decided | no_ai (no model could answer) ; redecide (it developed) ; expired
    status: Mapped[str] = mapped_column(String(10), default="new", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    job_id: Mapped[int | None] = mapped_column(Integer)
    decision: Mapped[str | None] = mapped_column(String(8))  # publish | watch | skip
    urgency: Mapped[str | None] = mapped_column(String(8))
    priority: Mapped[int | None] = mapped_column(Integer)
    beat: Mapped[str | None] = mapped_column(String(12))
    why: Mapped[str | None] = mapped_column(Text)
    angle: Mapped[str | None] = mapped_column(String(160))
    confidence: Mapped[float | None] = mapped_column(Float)
    model: Mapped[str | None] = mapped_column(String(60))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    floor: Mapped[str | None] = mapped_column(String(8))  # release | wait | block (verification and safety only)
    floor_reason: Mapped[str | None] = mapped_column(String(300))
    would_publish_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    facts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # confirmed_by, families, official, the pack's signals
    outcome: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # desks, market, ours_at, owner verdict, summary
    label: Mapped[bool | None] = mapped_column(Boolean)  # relevant (worth publishing), from what happened
    correct: Mapped[bool | None] = mapped_column(Boolean)
    label_final: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    vec: Mapped[str | None] = mapped_column(Text)  # migration 0129: the title's embedding (nomic-embed-text on the PC), int8 base64


class EdSignal(IdMixin, TimestampMixin, Base):
    """A primary signal the AI editor reads directly (migration 0129, app/terminal/signals.py): an SEC filing, an exchange announcement or
    listing, a market move, an anomaly, a historical record or a cross-asset pattern. `facts` holds the numbers it was built from."""

    __tablename__ = "ed_signals"
    __table_args__ = (Index("ix_ed_signals_at", "at"),)

    key: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(12), nullable=False)  # filing | exchange | market | anomaly | record | cross
    source: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    url: Mapped[str | None] = mapped_column(String(500))
    at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    tier: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    facts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    decision_id: Mapped[int | None] = mapped_column(Integer)  # the editor story it started or confirmed


class EdLesson(IdMixin, TimestampMixin, Base):
    """One of the AI editor's lessons (migration 0129, app/terminal/edmemory.py): its evidence, confidence and measured effect."""

    __tablename__ = "ed_lessons"

    key: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)  # kind:scope
    kind: Mapped[str] = mapped_column(String(12), nullable=False)  # missed | noise | original
    scope: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # {"beat": ...} or {"lane": ...}
    text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(10), default="candidate", nullable=False)  # candidate | active | retired
    evidence_n: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    errors_n: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    shown: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # prompts it appeared in
    stats: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # before / after error rates, effect
    activated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    retired_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    retire_reason: Mapped[str | None] = mapped_column(String(200))
