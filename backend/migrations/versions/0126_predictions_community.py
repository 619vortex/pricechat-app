"""Predictions community game (2026-11-29): a Telegram player's anonymity preference and each vote's announcement mark.

pred_tg_users.anonymous: never named in the group (entries, player list, winners, streaks, boards). pred_votes.announced_at: the
entry was handled by the group announcement (named, or counted silently). Votes that exist now are marked as handled, so nothing is
announced retroactively.

Revision ID: 0126_predictions_community
Revises: 0125_predictions
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0126_predictions_community'
down_revision: str | None = '0125_predictions'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("pred_tg_users") as b:
        b.add_column(sa.Column("anonymous", sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table("pred_votes") as b:
        b.add_column(sa.Column("announced_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE pred_votes SET announced_at = CURRENT_TIMESTAMP WHERE announced_at IS NULL")


def downgrade() -> None:
    with op.batch_alter_table("pred_votes") as b:
        b.drop_column("announced_at")
    with op.batch_alter_table("pred_tg_users") as b:
        b.drop_column("anonymous")
