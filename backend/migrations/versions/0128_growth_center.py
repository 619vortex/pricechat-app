"""Growth Center: named invite links, group joins, first-party website visits, the one-time nudges, daily numbers and weekly
digests. Additive only; nothing runs until GROWTH_CENTER_MODE is on.


Revision ID: 0128_growth_center
Revises: 0127_community_intel
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0128_growth_center'
down_revision: str | None = '0127_community_intel'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ts() -> list[sa.Column]:
    return [sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)]


def _id() -> sa.Column:
    return sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True)


def upgrade() -> None:
    op.create_table(
        "gc_links", _id(),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("label", sa.String(64), nullable=False),
        sa.Column("name", sa.String(32), nullable=False),
        sa.Column("url", sa.String(120), nullable=False),
        sa.Column("chat", sa.String(64), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False, server_default=""),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        *_ts(),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "gc_joins", _id(),
        sa.Column("event_key", sa.String(80), nullable=False),
        sa.Column("tg_user_id", sa.BigInteger(), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("link_name", sa.String(32), nullable=True),
        sa.Column("source", sa.String(16), nullable=False, server_default="unattributed"),
        sa.Column("is_bot", sa.Boolean(), nullable=False, server_default="0"),
        *_ts(),
        sa.UniqueConstraint("event_key"),
    )
    op.create_index("ix_gc_joins_user", "gc_joins", ["tg_user_id"])
    op.create_index("ix_gc_joins_at", "gc_joins", ["joined_at"])
    op.create_table(
        "gc_visits", _id(),
        sa.Column("day", sa.String(10), nullable=False),
        sa.Column("path", sa.String(80), nullable=False),
        sa.Column("source", sa.String(24), nullable=False),
        sa.Column("campaign", sa.String(40), nullable=False, server_default=""),
        sa.Column("views", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("visitors", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint("day", "path", "source", "campaign"),
    )
    op.create_table(
        "gc_visitors", _id(),
        sa.Column("day", sa.String(10), nullable=False),
        sa.Column("vkey", sa.String(24), nullable=False),
        sa.Column("source", sa.String(24), nullable=False),
        sa.UniqueConstraint("day", "vkey"),
    )
    op.create_table(
        "gc_salts", _id(),
        sa.Column("day", sa.String(10), nullable=False),
        sa.Column("salt", sa.String(64), nullable=False),
        sa.UniqueConstraint("day"),
    )
    op.create_table(
        "gc_signups", _id(),
        sa.Column("member_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(24), nullable=False),
        sa.Column("campaign", sa.String(40), nullable=False, server_default=""),
        *_ts(),
        sa.UniqueConstraint("member_id"),
    )
    op.create_table(
        "gc_nudges", _id(),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("tg_user_id", sa.BigInteger(), nullable=False),
        sa.Column("first_name", sa.String(64), nullable=False, server_default=""),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("reply_to", sa.Integer(), nullable=True),
        sa.Column("message_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("token", sa.String(24), nullable=False),
        sa.Column("clicked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("converted_member_id", sa.Integer(), nullable=True),
        sa.Column("converted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        *_ts(),
        sa.UniqueConstraint("kind", "tg_user_id"),
        sa.UniqueConstraint("token"),
    )
    op.create_index("ix_gc_nudges_sent", "gc_nudges", ["sent_at"])
    op.create_table(
        "gc_daily", _id(),
        sa.Column("day", sa.String(10), nullable=False),
        sa.Column("metric", sa.String(32), nullable=False),
        sa.Column("key", sa.String(32), nullable=False, server_default=""),
        sa.Column("value", sa.Float(), nullable=False),
        sa.UniqueConstraint("day", "metric", "key"),
    )
    op.create_table(
        "gc_digests", _id(),
        sa.Column("week", sa.String(10), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("chat", sa.String(64), nullable=False, server_default=""),
        sa.Column("message_id", sa.Integer(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_by", sa.String(64), nullable=False, server_default=""),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        *_ts(),
        sa.UniqueConstraint("week"),
    )


def downgrade() -> None:
    for t in ("gc_digests", "gc_daily", "gc_nudges", "gc_signups", "gc_salts", "gc_visitors", "gc_visits"):
        op.drop_table(t)
    op.drop_index("ix_gc_joins_at", table_name="gc_joins")
    op.drop_index("ix_gc_joins_user", table_name="gc_joins")
    op.drop_table("gc_joins")
    op.drop_table("gc_links")
