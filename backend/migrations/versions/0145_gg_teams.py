"""One team per person in the GUMMY VS BAKED League (2026-12-02, app/gummy_game/teams.py). Additive.

Revision ID: 0145_gg_teams
Revises: 0144_gg_league
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0145_gg_teams'
down_revision: str | None = '0144_gg_league'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "gg_teams",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tg_user_id", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("team", sa.String(length=8), nullable=False),
        sa.Column("week", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("gg_teams")
