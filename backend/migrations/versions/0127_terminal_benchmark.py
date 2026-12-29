"""Terminal benchmark (2026-11-29): other news desks' public Telegram posts and how our coverage compared (app/terminal/benchmark.py).

Additive: one new table, nothing existing changes. A build without this migration still starts on a database that has it (Alembic only
refuses a revision it doesn't know, so roll back with a build that includes this file, or drop the table first).

Revision ID: 0127_terminal_benchmark
Revises: 0126_predictions_community
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0127_terminal_benchmark'
down_revision: str | None = '0126_predictions_community'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tb_posts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("headline", sa.String(length=300), nullable=False),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("features", sa.JSON(), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("match", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("source", "message_id", name="uq_tb_posts_source_message"),
    )
    op.create_index("ix_tb_posts_posted", "tb_posts", ["posted_at"])


def downgrade() -> None:
    op.drop_index("ix_tb_posts_posted", table_name="tb_posts")
    op.drop_table("tb_posts")
