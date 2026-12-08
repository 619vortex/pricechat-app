"""Terminal Intelligence Radar (2026-12-01, app/radar/). Additive only: six new tables for Terminal's persistent memory (items, entities,
mentions, threads, narratives, contradictions). Compact metadata only, no article text. Nothing existing changes.

Revision ID: 0131_intel_radar
Revises: 0130_terminal_findings
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0131_intel_radar'
down_revision: str | None = '0130_terminal_findings'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _stamps() -> list[sa.Column]:
    return [sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)]


def upgrade() -> None:
    op.create_table(
        "rd_items",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(length=80), nullable=False, unique=True),
        sa.Column("kind", sa.String(length=12), nullable=False),
        sa.Column("lane", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("source", sa.String(length=60), nullable=False, server_default=""),
        sa.Column("tier", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("url", sa.String(length=500), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sector", sa.String(length=12), nullable=False, server_default="other"),
        sa.Column("entities", sa.JSON(), nullable=False),
        sa.Column("facts", sa.JSON(), nullable=False),
        sa.Column("vec", sa.Text(), nullable=True),
        sa.Column("vec_job", sa.Integer(), nullable=True),
        sa.Column("thread_id", sa.Integer(), nullable=True),
        *_stamps(),
    )
    op.create_index("ix_rd_items_at", "rd_items", ["at"])
    op.create_index("ix_rd_items_thread", "rd_items", ["thread_id", "at"])
    op.create_table(
        "rd_entities",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(length=80), nullable=False, unique=True),
        sa.Column("type", sa.String(length=12), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("first_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("mentions", sa.Integer(), nullable=False, server_default="0"),
        *_stamps(),
    )
    op.create_table(
        "rd_mentions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("item_id", "entity_id", name="uq_rd_mentions_item_entity"),
    )
    op.create_index("ix_rd_mentions_entity", "rd_mentions", ["entity_id", "at"])
    op.create_table(
        "rd_threads",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("state", sa.String(length=12), nullable=False, server_default="emerging"),
        sa.Column("sector", sa.String(length=12), nullable=False, server_default="other"),
        sa.Column("entities", sa.JSON(), nullable=False),
        sa.Column("centroid", sa.Text(), nullable=True),
        sa.Column("first_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("items_n", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sources_n", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lead", sa.JSON(), nullable=False),
        sa.Column("changes", sa.JSON(), nullable=False),
        sa.Column("narrative_id", sa.Integer(), nullable=True),
        *_stamps(),
    )
    op.create_index("ix_rd_threads_last", "rd_threads", ["last_at"])
    op.create_table(
        "rd_narratives",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(length=120), nullable=False, unique=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("thesis", sa.Text(), nullable=False, server_default=""),
        sa.Column("named_by", sa.String(length=10), nullable=False, server_default="rules"),
        sa.Column("state", sa.String(length=12), nullable=False, server_default="emerging"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("level", sa.String(length=8), nullable=False, server_default="low"),
        sa.Column("entities", sa.JSON(), nullable=False),
        sa.Column("thread_ids", sa.JSON(), nullable=False),
        sa.Column("first_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("discovered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("latest_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("latest", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("stats", sa.JSON(), nullable=False),
        sa.Column("competitor", sa.JSON(), nullable=False),
        sa.Column("name_job", sa.Integer(), nullable=True),
        *_stamps(),
    )
    op.create_index("ix_rd_narratives_latest", "rd_narratives", ["latest_at"])
    op.create_table(
        "rd_contradictions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(length=80), nullable=False, unique=True),
        sa.Column("thread_id", sa.Integer(), nullable=True),
        sa.Column("a_item", sa.Integer(), nullable=False),
        sa.Column("b_item", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=12), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False, server_default="pending"),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.Column("judge_job", sa.Integer(), nullable=True),
        sa.Column("decided_by", sa.String(length=12), nullable=False, server_default=""),
        *_stamps(),
    )
    op.create_index("ix_rd_contradictions_status", "rd_contradictions", ["status", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_rd_contradictions_status", table_name="rd_contradictions")
    op.drop_table("rd_contradictions")
    op.drop_index("ix_rd_narratives_latest", table_name="rd_narratives")
    op.drop_table("rd_narratives")
    op.drop_index("ix_rd_threads_last", table_name="rd_threads")
    op.drop_table("rd_threads")
    op.drop_index("ix_rd_mentions_entity", table_name="rd_mentions")
    op.drop_table("rd_mentions")
    op.drop_table("rd_entities")
    op.drop_index("ix_rd_items_thread", table_name="rd_items")
    op.drop_index("ix_rd_items_at", table_name="rd_items")
    op.drop_table("rd_items")
