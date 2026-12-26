"""Intelligence Radar R5: Early Signals (2026-12-01, app/radar/early.py). Additive only: one new table, rd_early.

Revision ID: 0133_radar_early
Revises: 0132_radar_claims
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0133_radar_early'
down_revision: str | None = '0132_radar_claims'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "rd_early",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(length=200), nullable=False, unique=True),
        sa.Column("kind", sa.String(length=12), nullable=False),
        sa.Column("subject", sa.JSON(), nullable=False),
        sa.Column("subject_key", sa.String(length=160), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("why", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("first_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("strength", sa.Float(), nullable=False, server_default="0"),
        sa.Column("metrics", sa.JSON(), nullable=False),
        sa.Column("coverage", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False, server_default="watching"),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome", sa.JSON(), nullable=False),
        sa.Column("narrative_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_rd_early_status", "rd_early", ["status", "detected_at"])
    op.create_index("ix_rd_early_subject", "rd_early", ["kind", "subject_key", "detected_at"])


def downgrade() -> None:
    op.drop_index("ix_rd_early_subject", table_name="rd_early")
    op.drop_index("ix_rd_early_status", table_name="rd_early")
    op.drop_table("rd_early")
