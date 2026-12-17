"""The unified data-source registry (migration 0155_data_sources): one row per source, built-in or added in Admin › Data Sources.

Built-in rows are seeded from the code registries (app/datasources/registry.py: growth.sources.SOURCES, the News Desk feed lists and
FEED_LICENCE, the primary collectors). For a built-in row the CODE stays authoritative for its terms, attribution and endpoints; the row
holds what the owner decides (enabled, owner_confirmed + who/when) and what the layer measures (health). A source added in Admin is
entirely described by its row (a declarative REST/JSON/CSV source, app/datasources/spec.py).

Secrets are never stored here: auth_secret is the NAME of a credential-store entry (app/security/credentials, "ds.<source>.<field>").
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin, UTCDateTime


class DataSource(IdMixin, TimestampMixin, Base):
    __tablename__ = "data_sources"

    key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)  # registry key (= mm_series.source), "rss:<outlet>" for feeds
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # official | market | news | discovery
    builtin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    base_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    terms_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    auth_type: Mapped[str] = mapped_column(String(16), default="none", nullable=False)  # none | header | query
    auth_param: Mapped[str] = mapped_column(String(64), default="", nullable=False)  # header name or query parameter name
    auth_secret: Mapped[str] = mapped_column(String(96), default="", nullable=False)  # credential-store key NAME, never the value
    endpoints: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    schedule_seconds: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # 0 = on demand only
    rate_limit_per_min: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    terms: Mapped[str] = mapped_column(String(24), default="unknown", nullable=False)  # commercial_ok | non_commercial | licence_needed | unknown
    licence_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    attribution: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    internal_use: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # may be read for internal analysis / investigation
    owner_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    confirmed_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    health: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # used_by, tier, category, feed urls, collectors
