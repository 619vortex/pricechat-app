"""Intelligence Radar R8: the Catalyst Radar (2026-12-01, app/radar/catalysts.py). Additive only: one new table, rd_catalysts.

Revision ID: 0136_radar_catalysts
Revises: 0135_radar_graph
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0136_radar_catalysts'
down_revision: str | None = '0135_radar_graph'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "rd_catalysts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(length=160), nullable=False, unique=True),
        sa.Column("kind", sa.String(length=16), nullable=False, server_default="economic"),
        sa.Column("title", sa.String(length=240), nullable=False, server_default=""),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("source_url", sa.String(length=500), nullable=True),
        sa.Column("official", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("entities", sa.JSON(), nullable=False),
        sa.Column("narrative_ids", sa.JSON(), nullable=False),
        sa.Column("expectation", sa.JSON(), nullable=False),
        sa.Column("outcome", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False, server_default="upcoming"),
        sa.Column("claim_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_rd_catalysts_at", "rd_catalysts", ["at"])


def downgrade() -> None:
    op.drop_index("ix_rd_catalysts_at", table_name="rd_catalysts")
    op.drop_table("rd_catalysts")
