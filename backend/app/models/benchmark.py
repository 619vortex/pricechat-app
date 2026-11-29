"""Terminal benchmark (migration 0127, owner 2026-11-29: "make Price Chat Terminal an independent intelligence source").

tb_posts: one post another news desk published, read from its public Telegram channel preview (t.me/s/<channel>, the page Telegram
          serves to anyone without an account). The post's own time is Telegram's, so how often we read doesn't change any delay we
          measure. `outcome` is how our coverage compared (see app/terminal/benchmark.py); `removed_at`: the post was no longer on the
          page when we read that range again (deleted: a correction signal). Nothing here is ever republished.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Index, String, Text, UniqueConstraint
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
