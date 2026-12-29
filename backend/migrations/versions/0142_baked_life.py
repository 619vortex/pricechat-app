"""BAKED (2026-12-02, app/gummy_game/characters.py). Additive: bk_players, his own caretakers. BAKED lives in ex_settings ("baked_life").

Revision ID: 0142_baked_life
Revises: 0141_gummy_life
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0142_baked_life'
down_revision: str | None = '0141_gummy_life'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "bk_players",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tg_user_id", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("name", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("member_id", sa.Integer()),
        sa.Column("points", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_bk_players_member_id", "bk_players", ["member_id"])


def downgrade() -> None:
    op.drop_table("bk_players")
