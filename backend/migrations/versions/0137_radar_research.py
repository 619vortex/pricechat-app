"""Research Desk (2026-12-01, app/radar/research.py). Additive only: one new table, rd_research.

Revision ID: 0137_radar_research
Revises: 0136_radar_catalysts
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0137_radar_research'
down_revision: str | None = '0136_radar_catalysts'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "rd_research",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(length=160), nullable=False, unique=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("question", sa.String(length=300), nullable=False),
        sa.Column("claim", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("subject", sa.JSON(), nullable=False),
        sa.Column("origin", sa.String(length=60), nullable=False, server_default=""),
        sa.Column("value", sa.Float(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=14), nullable=False, server_default="investigating"),
        sa.Column("verdict", sa.String(length=14), nullable=False, server_default=""),
        sa.Column("confidence", sa.String(length=8), nullable=False, server_default=""),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("history", sa.JSON(), nullable=False),
        sa.Column("log", sa.JSON(), nullable=False),
        sa.Column("report", sa.JSON(), nullable=False),
        sa.Column("gap", sa.JSON(), nullable=False),
        sa.Column("pc_job", sa.Integer(), nullable=True),
        sa.Column("finding_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_rd_research_status", "rd_research", ["status", "opened_at"])


def downgrade() -> None:
    op.drop_index("ix_rd_research_status", table_name="rd_research")
    op.drop_table("rd_research")
