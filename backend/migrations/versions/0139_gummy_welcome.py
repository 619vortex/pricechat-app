"""GUMMY Welcome (2026-12-01, app/members/gummy_welcome.py). Additive: gw_events, gw_optouts, sol_wallets, sol_wallet_challenges;
reward_claims.wallet widened to 64 (a Solana address is up to 44 characters) and one GUMMY welcome claim per wallet.

Revision ID: 0139_gummy_welcome
Revises: 0138_kiwi_reconnect
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0139_gummy_welcome'
down_revision: str | None = '0138_kiwi_reconnect'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WHERE = sa.text("reward_key = 'gummy_welcome'")


def upgrade() -> None:
    op.create_table(
        "gw_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("tg_user_id", sa.BigInteger()),
        sa.Column("member_id", sa.Integer()),
        sa.Column("chat_id", sa.BigInteger()),
        sa.Column("source", sa.String(length=24), nullable=False, server_default=""),
        sa.Column("details", sa.JSON(), nullable=False),
    )
    op.create_index("ix_gw_events_kind_at", "gw_events", ["kind", "at"])
    op.create_index("ix_gw_events_tg_kind", "gw_events", ["tg_user_id", "kind"])
    op.create_index("ix_gw_events_chat_kind_at", "gw_events", ["chat_id", "kind", "at"])
    op.create_index("ix_gw_events_member_id", "gw_events", ["member_id"])
    op.create_table(
        "gw_optouts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tg_user_id", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "sol_wallets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("member_id", sa.Integer(), sa.ForeignKey("members.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("address", sa.String(length=64), nullable=False, unique=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "sol_wallet_challenges",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("member_id", sa.Integer(), sa.ForeignKey("members.id", ondelete="CASCADE"), nullable=False),
        sa.Column("address", sa.String(length=64), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_sol_wallet_challenges_member_id", "sol_wallet_challenges", ["member_id"])
    with op.batch_alter_table("reward_claims") as b:
        b.alter_column("wallet", existing_type=sa.String(length=42), type_=sa.String(length=64), existing_nullable=True)
    op.create_index("ux_reward_claims_gw_wallet", "reward_claims", ["wallet"], unique=True,
                    postgresql_where=WHERE, sqlite_where=WHERE)


def downgrade() -> None:
    op.drop_index("ux_reward_claims_gw_wallet", table_name="reward_claims")
    op.drop_table("sol_wallet_challenges")
    op.drop_table("sol_wallets")
    op.drop_table("gw_optouts")
    op.drop_table("gw_events")
