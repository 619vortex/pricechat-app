"""Admin › Finance (2026-12-02, app/finance). Additive: fin_costs (what Price Chat pays for) and fin_wallets (tracked public addresses).

Revision ID: 0140_finance
Revises: 0139_gummy_welcome
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0140_finance'
down_revision: str | None = '0139_gummy_welcome'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "fin_costs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("vendor", sa.String(length=80), nullable=False),
        sa.Column("category", sa.String(length=24), nullable=False),
        sa.Column("project", sa.String(length=24), nullable=False),
        sa.Column("amount", sa.Float()),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("cadence", sa.String(length=12), nullable=False),
        sa.Column("next_renewal", sa.Date()),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("billing_url", sa.String(length=300), nullable=False),
        sa.Column("reading", sa.String(length=24), nullable=False),
        sa.Column("seed_key", sa.String(length=40), unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "fin_wallets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("label", sa.String(length=80), nullable=False),
        sa.Column("chain", sa.String(length=12), nullable=False),
        sa.Column("address", sa.String(length=64), nullable=False, unique=True),
        sa.Column("purpose", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("fin_wallets")
    op.drop_table("fin_costs")
