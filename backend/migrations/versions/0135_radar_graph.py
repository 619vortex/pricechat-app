"""Intelligence Radar R7: the Financial Knowledge Graph (2026-12-01, app/radar/graph.py). Additive only: one new table, rd_edges.

Revision ID: 0135_radar_graph
Revises: 0134_radar_viral
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0135_radar_graph'
down_revision: str | None = '0134_radar_viral'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "rd_edges",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("a", sa.String(length=80), nullable=False),
        sa.Column("b", sa.String(length=80), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False, server_default="0"),
        sa.Column("count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("kinds", sa.JSON(), nullable=False),
        sa.Column("first_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("examples", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("a", "b", name="uq_rd_edges_pair"),
    )
    op.create_index("ix_rd_edges_a", "rd_edges", ["a", "weight"])
    op.create_index("ix_rd_edges_b", "rd_edges", ["b", "weight"])


def downgrade() -> None:
    op.drop_index("ix_rd_edges_b", table_name="rd_edges")
    op.drop_index("ix_rd_edges_a", table_name="rd_edges")
    op.drop_table("rd_edges")
