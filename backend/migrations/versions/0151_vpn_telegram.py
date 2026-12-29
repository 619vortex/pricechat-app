"""Kiwi VPN in the Telegram bot: one-time setup links (only their hash), the accounts that really used the VPN each UTC day, the
launch funnel's events, and the location a member picked in the bot. Additive only; nothing changes until VPN_TELEGRAM_MODE is
switched on (the setup links also replace the old /vpn add, which sent the config with its private key in Telegram).

Revision ID: 0151_vpn_telegram
Revises: 0150_growth_center
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0151_vpn_telegram'
down_revision: str | None = '0150_growth_center'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _id() -> sa.Column:
    return sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True)


def upgrade() -> None:
    op.add_column("vpn_accounts", sa.Column("preferred_server_id", sa.Integer(), nullable=True))
    op.create_table(
        "vpn_setup_tokens", _id(),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("vpn_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("member_id", sa.Integer(), sa.ForeignKey("members.id", ondelete="CASCADE"), nullable=True),
        sa.Column("server_id", sa.Integer(), sa.ForeignKey("vpn_servers.id", ondelete="SET NULL"), nullable=True),
        sa.Column("platform", sa.String(12), nullable=False),
        sa.Column("device_name", sa.String(32), nullable=False),
        sa.Column("preview", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("device_id", sa.Integer(), nullable=True),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_vpn_setup_tokens_account", "vpn_setup_tokens", ["account_id", "used_at"])
    op.create_table(
        "vpn_active_days", _id(),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("vpn_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.UniqueConstraint("day", "account_id", name="uq_vpn_active_days_day_account"),
    )
    op.create_index("ix_vpn_active_days_day", "vpn_active_days", ["day"])
    op.create_index("ix_vpn_active_days_account_id", "vpn_active_days", ["account_id"])
    op.create_table(
        "vpn_tg_events", _id(),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("tg_user_id", sa.BigInteger(), nullable=True),
        sa.Column("member_id", sa.Integer(), nullable=True),
        sa.Column("account_id", sa.Integer(), nullable=True),
        sa.Column("src", sa.String(24), nullable=False, server_default=""),
    )
    op.create_index("ix_vpn_tg_events_kind_at", "vpn_tg_events", ["kind", "at"])
    op.create_index("ix_vpn_tg_events_user_kind", "vpn_tg_events", ["tg_user_id", "kind"])
    op.create_index("ix_vpn_tg_events_account_id", "vpn_tg_events", ["account_id"])


def downgrade() -> None:
    op.drop_index("ix_vpn_tg_events_account_id", table_name="vpn_tg_events")
    op.drop_index("ix_vpn_tg_events_user_kind", table_name="vpn_tg_events")
    op.drop_index("ix_vpn_tg_events_kind_at", table_name="vpn_tg_events")
    op.drop_table("vpn_tg_events")
    op.drop_index("ix_vpn_active_days_account_id", table_name="vpn_active_days")
    op.drop_index("ix_vpn_active_days_day", table_name="vpn_active_days")
    op.drop_table("vpn_active_days")
    op.drop_index("ix_vpn_setup_tokens_account", table_name="vpn_setup_tokens")
    op.drop_table("vpn_setup_tokens")
    with op.batch_alter_table("vpn_accounts") as batch:
        batch.drop_column("preferred_server_id")
