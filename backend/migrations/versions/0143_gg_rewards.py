"""Daily care goals (2026-12-02, app/gummy_game/goals.py). Additive: gg_rewards, the reward ledger; tg_ad_users,
the Telegram Ads onboarding funnel (app/gummy_game/ads.py).

Revision ID: 0143_gg_rewards
Revises: 0142_baked_life
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0143_gg_rewards'
down_revision: str | None = '0142_baked_life'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "gg_rewards",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("character", sa.String(length=12), nullable=False),
        sa.Column("kind", sa.String(length=12), nullable=False),
        sa.Column("member_id", sa.Integer()),
        sa.Column("tg_user_id", sa.BigInteger(), nullable=False),
        sa.Column("ref", sa.String(length=24), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("sig", sa.String(length=100)),
        sa.Column("details", sa.JSON(), nullable=False),
    )
    op.create_index("ix_gg_rewards_member_id", "gg_rewards", ["member_id"])
    op.create_index("ux_gg_rewards_member", "gg_rewards", ["character", "kind", "member_id", "ref"], unique=True)
    op.create_index("ux_gg_rewards_tg", "gg_rewards", ["character", "kind", "tg_user_id", "ref"], unique=True)
    op.create_table(
        "tg_ad_users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tg_user_id", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("campaign", sa.String(length=24), nullable=False),
        sa.Column("link_who", sa.String(length=8), nullable=False),
        sa.Column("who", sa.String(length=8)),
        sa.Column("existing", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("picked_at", sa.DateTime(timezone=True)),
        sa.Column("acted_at", sa.DateTime(timezone=True)),
        sa.Column("joined_at", sa.DateTime(timezone=True)),
        sa.Column("group_acted_at", sa.DateTime(timezone=True)),
        sa.Column("data", sa.JSON(), nullable=False),
    )
    op.create_index("ix_tg_ad_users_campaign", "tg_ad_users", ["campaign"])


def downgrade() -> None:
    op.drop_table("tg_ad_users")
    op.drop_table("gg_rewards")
