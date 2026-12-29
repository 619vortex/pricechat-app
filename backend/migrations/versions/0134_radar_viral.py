"""Intelligence Radar R6: the Viral Radar (2026-12-01, app/radar/viral.py). Additive only: one new table, rd_viral.

Revision ID: 0134_radar_viral
Revises: 0133_radar_early
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0134_radar_viral'
down_revision: str | None = '0133_radar_early'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "rd_viral",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("post_id", sa.String(length=32), nullable=False, unique=True),
        sa.Column("handle", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("author_id", sa.String(length=32), nullable=True),
        sa.Column("followers", sa.Integer(), nullable=True),
        sa.Column("text", sa.String(length=300), nullable=False),
        sa.Column("url", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(length=12), nullable=False, server_default="watchlist"),
        sa.Column("tier", sa.String(length=2), nullable=False, server_default=""),
        sa.Column("sector", sa.String(length=12), nullable=False, server_default="other"),
        sa.Column("entities", sa.JSON(), nullable=False),
        sa.Column("cashtags", sa.JSON(), nullable=False),
        sa.Column("quoted_id", sa.String(length=32), nullable=True),
        sa.Column("snapshots", sa.JSON(), nullable=False),
        sa.Column("scores", sa.JSON(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("kind", sa.String(length=12), nullable=False, server_default="unclassified"),
        sa.Column("story", sa.String(length=300), nullable=True),
        sa.Column("claims", sa.JSON(), nullable=False),
        sa.Column("verification", sa.JSON(), nullable=False),
        sa.Column("narrative_id", sa.Integer(), nullable=True),
        sa.Column("thread_id", sa.Integer(), nullable=True),
        sa.Column("draft", sa.JSON(), nullable=False),
        sa.Column("pc_job", sa.Integer(), nullable=True),
        sa.Column("read_by", sa.String(length=8), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_rd_viral_seen", "rd_viral", ["last_seen"])
    op.create_index("ix_rd_viral_score", "rd_viral", ["score"])


def downgrade() -> None:
    op.drop_index("ix_rd_viral_score", table_name="rd_viral")
    op.drop_index("ix_rd_viral_seen", table_name="rd_viral")
    op.drop_table("rd_viral")
