"""GUMMY Life Support (2026-12-02, app/gummy_game). Additive: gg_players. The shared GUMMY lives in ex_settings ("gummy_life").

Revision ID: 0140_gummy_life
Revises: 0139_gummy_welcome
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0140_gummy_life'
down_revision: str | None = '0139_gummy_welcome'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "gg_players",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tg_user_id", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("name", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("member_id", sa.Integer()),
        sa.Column("points", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_gg_players_member_id", "gg_players", ["member_id"])


def downgrade() -> None:
    op.drop_table("gg_players")
