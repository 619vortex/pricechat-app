"""The GUMMY VS BAKED Tamagotchi League's permanent results (2026-12-02, app/gummy_game/league.py). Additive.

Revision ID: 0144_gg_league
Revises: 0143_gg_rewards
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0144_gg_league'
down_revision: str | None = '0143_gg_rewards'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "gg_league",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("ref", sa.Integer(), nullable=False),
        sa.Column("winner", sa.String(length=12)),
        sa.Column("data", sa.JSON(), nullable=False),
    )
    op.create_index("ux_gg_league", "gg_league", ["kind", "ref"], unique=True)


def downgrade() -> None:
    op.drop_table("gg_league")
