"""Telegram Pulse, first stage (owner, 2026-12-03; app/pulse): own-channel measurement and shadow / approval candidates. Additive only:
five new tables (pl_state, pl_subscribers, pl_posts, pl_candidates, pl_decisions); nothing existing changes.

Revision ID: 0146_telegram_pulse
Revises: 0145_gg_teams
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0146_telegram_pulse'
down_revision: str | None = '0145_gg_teams'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "pl_state",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("state", sa.JSON(), nullable=False),
    )
    op.create_table(
        "pl_subscribers",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("chat", sa.String(length=64), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=True),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_pl_subscribers_at", "pl_subscribers", ["at"])
    op.create_table(
        "pl_posts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("tg_post_id", sa.Integer(), nullable=True),
        sa.Column("lane", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("headline", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reactions", sa.JSON(), nullable=False),
        sa.Column("reactions_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reactions_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("views", sa.Integer(), nullable=True),
        sa.Column("forwards", sa.Integer(), nullable=True),
        sa.Column("views_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("snapshots", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("chat_id", "message_id", name="uq_pl_posts_chat_message"),
    )
    op.create_index("ix_pl_posts_published", "pl_posts", ["published_at"])
    op.create_table(
        "pl_candidates",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(length=200), nullable=False, unique=True),
        sa.Column("origin", sa.String(length=12), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("link", sa.String(length=500), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("category", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("scope_ok", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("scope_reason", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("origins", sa.JSON(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("stage", sa.String(length=14), nullable=False, server_default=""),
        sa.Column("why", sa.String(length=400), nullable=False, server_default=""),
        sa.Column("independent", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("investigation", sa.JSON(), nullable=False),
        sa.Column("momentum", sa.Float(), nullable=False, server_default="0"),
        sa.Column("peak", sa.Float(), nullable=False, server_default="0"),
        sa.Column("growth", sa.JSON(), nullable=False),
        sa.Column("sources", sa.JSON(), nullable=False),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_by", sa.JSON(), nullable=False),
        sa.Column("verify_reason", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=18), nullable=False, server_default="watching"),
        sa.Column("draft", sa.JSON(), nullable=False),
        sa.Column("image_png", sa.LargeBinary(), nullable=True),
        sa.Column("hold_reason", sa.Text(), nullable=True),
        sa.Column("decision", sa.JSON(), nullable=False),
        sa.Column("would_publish_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tg_post_id", sa.Integer(), nullable=True),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("coverage", sa.String(length=10), nullable=False, server_default="open"),
        sa.Column("coverage_reason", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("covered_by", sa.JSON(), nullable=False),
        sa.Column("lead_minutes", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_pl_candidates_status", "pl_candidates", ["status", "last_seen"])
    op.create_index("ix_pl_candidates_first_seen", "pl_candidates", ["first_seen"])
    op.create_table(
        "pl_decisions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("candidate_id", sa.Integer(), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(length=12), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("inputs", sa.JSON(), nullable=False),
    )
    op.create_index("ix_pl_decisions_at", "pl_decisions", ["at"])
    op.create_index("ix_pl_decisions_candidate", "pl_decisions", ["candidate_id"])


def downgrade() -> None:
    op.drop_index("ix_pl_decisions_candidate", table_name="pl_decisions")
    op.drop_index("ix_pl_decisions_at", table_name="pl_decisions")
    op.drop_table("pl_decisions")
    op.drop_index("ix_pl_candidates_first_seen", table_name="pl_candidates")
    op.drop_index("ix_pl_candidates_status", table_name="pl_candidates")
    op.drop_table("pl_candidates")
    op.drop_index("ix_pl_posts_published", table_name="pl_posts")
    op.drop_table("pl_posts")
    op.drop_index("ix_pl_subscribers_at", table_name="pl_subscribers")
    op.drop_table("pl_subscribers")
    op.drop_table("pl_state")
