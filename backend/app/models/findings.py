"""Terminal original findings (owner, 2026-11-30: "an original financial intelligence source, not another news aggregator"; migration 0130,
app/terminal/findings.py). One approval queue for everything Price Chat measured itself: unexplained moves, records, anomalies, cross-asset
divergences, flow intelligence, narratives from clusters of primary announcements, and the Growth Engine's original findings. Internal radar
items (Community Radar) live here too, never publishable."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Float, Index, Integer, String, Text, false
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin, UTCDateTime


class TmFinding(IdMixin, TimestampMixin, Base):
    """status: pending (waiting for the owner) | published | rejected | expired (stale or explained before it was approved) | internal
    (radar: shown, never published). cleared: every data source behind it is licensed for publication (app/growth/sources registry)."""

    __tablename__ = "tm_findings"
    __table_args__ = (Index("ix_tm_findings_status", "status", "found_at"),)

    key: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)  # dedupe: kind:subject:window:hour
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # unexplained | record | anomaly | divergence | flow | narrative | original | radar
    subject: Mapped[str] = mapped_column(String(80), default="", nullable=False)  # asset / theme
    headline: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, default="", nullable=False)  # the post text as drafted (the owner may edit before approving)
    facts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # every figure in the text, with how it was computed
    sources: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # data sources (registry names) behind it
    origin: Mapped[str] = mapped_column(String(60), default="", nullable=False)  # ed_signal:<id> | gr_draft:<id> | growth:<detector> | liquidations | community
    cleared: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="pending", nullable=False)
    found_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    decided_by: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    note: Mapped[str] = mapped_column(String(500), default="", nullable=False)  # why expired / rejected / the re-check result
    message_id: Mapped[int | None] = mapped_column(Integer)  # the channel post, once published
    exclusive: Mapped[bool | None] = mapped_column(Boolean)  # originality score: no benchmark desk carried it within 24 h (settled later)
