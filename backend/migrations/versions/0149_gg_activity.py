"""The GUMMY / BAKED activity log (2026-12-04, app/gummy_game/activity.py). Additive only: gg_activity, one row per tap that counted, with a
salted hash of the Telegram id (never the id or a name). Kept 90 days.

Revision ID: 0149_gg_activity
Revises: 0148_reader_readings
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0149_gg_activity'
down_revision: str | None = '0148_reader_readings'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "gg_activity",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("game", sa.String(length=8), nullable=False),
        sa.Column("who", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("private", sa.Boolean(), nullable=False),
    )
    op.create_index("ix_gg_activity_game_at", "gg_activity", ["game", "at"])


def downgrade() -> None:
    op.drop_index("ix_gg_activity_game_at", table_name="gg_activity")
    op.drop_table("gg_activity")
