"""Kiwi Services, step 1: the shared usage ledger, genuine-use days, Notify me subscriptions and the menu's funnel events; and an
audience on Vortex committee jobs ("owner" = the owner's own Admin ask, "public" = everything else) so a customer token can never
claim an owner job. Additive only; nothing changes until KIWI_SERVICES_MODE / VORTEX_CUSTOMER_TOKEN are set.

Revision ID: 0152_kiwi_services
Revises: 0151_vpn_telegram
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0152_kiwi_services'
down_revision: str | None = '0151_vpn_telegram'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _id() -> sa.Column:
    return sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True)


def upgrade() -> None:
    op.create_table(
        "kiwi_usage", _id(),
        sa.Column("member_id", sa.Integer(), sa.ForeignKey("members.id", ondelete="SET NULL"), nullable=True),
        sa.Column("tg_user_id", sa.BigInteger(), nullable=True),
        sa.Column("service", sa.String(16), nullable=False),
        sa.Column("units", sa.Float(), nullable=False),
        sa.Column("unit_kind", sa.String(16), nullable=False),
        sa.Column("cost_usd", sa.Float(), nullable=True),
        sa.Column("gpu_seconds", sa.Float(), nullable=False),
        sa.Column("outcome", sa.String(8), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("meta", sa.JSON(), nullable=True),
    )
    op.create_index("ix_kiwi_usage_member_service_at", "kiwi_usage", ["member_id", "service", "created_at"])
    op.create_index("ix_kiwi_usage_service_at", "kiwi_usage", ["service", "created_at"])
    op.create_table(
        "kiwi_active_days", _id(),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("member_id", sa.Integer(), sa.ForeignKey("members.id", ondelete="CASCADE"), nullable=False),
        sa.Column("service", sa.String(16), nullable=False),
        sa.UniqueConstraint("day", "member_id", "service", name="uq_kiwi_active_days"),
    )
    op.create_index("ix_kiwi_active_days_day", "kiwi_active_days", ["day"])
    op.create_index("ix_kiwi_active_days_member_id", "kiwi_active_days", ["member_id"])
    op.create_table(
        "kiwi_notify", _id(),
        sa.Column("tg_user_id", sa.BigInteger(), nullable=False),
        sa.Column("service", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("tg_user_id", "service", name="uq_kiwi_notify_user_service"),
    )
    op.create_index("ix_kiwi_notify_service", "kiwi_notify", ["service"])
    op.create_table(
        "kiwi_events", _id(),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("tg_user_id", sa.BigInteger(), nullable=True),
        sa.Column("member_id", sa.Integer(), nullable=True),
        sa.Column("service", sa.String(16), nullable=False, server_default=""),
        sa.Column("src", sa.String(24), nullable=False, server_default=""),
    )
    op.create_index("ix_kiwi_events_kind_at", "kiwi_events", ["kind", "at"])
    op.create_index("ix_kiwi_events_user_kind", "kiwi_events", ["tg_user_id", "kind"])
    with op.batch_alter_table("cm_llm_jobs") as batch:
        batch.add_column(sa.Column("audience", sa.String(8), nullable=False, server_default="public"))
    op.execute("UPDATE cm_llm_jobs SET audience = 'owner' WHERE role = 'owner'")  # the owner's Admin asks so far


def downgrade() -> None:
    with op.batch_alter_table("cm_llm_jobs") as batch:
        batch.drop_column("audience")
    op.drop_index("ix_kiwi_events_user_kind", table_name="kiwi_events")
    op.drop_index("ix_kiwi_events_kind_at", table_name="kiwi_events")
    op.drop_table("kiwi_events")
    op.drop_index("ix_kiwi_notify_service", table_name="kiwi_notify")
    op.drop_table("kiwi_notify")
    op.drop_index("ix_kiwi_active_days_member_id", table_name="kiwi_active_days")
    op.drop_index("ix_kiwi_active_days_day", table_name="kiwi_active_days")
    op.drop_table("kiwi_active_days")
    op.drop_index("ix_kiwi_usage_service_at", table_name="kiwi_usage")
    op.drop_index("ix_kiwi_usage_member_service_at", table_name="kiwi_usage")
    op.drop_table("kiwi_usage")
