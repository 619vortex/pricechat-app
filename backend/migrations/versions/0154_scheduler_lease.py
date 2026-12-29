"""Ops hygiene (2026-12-17): the single-scheduler lease (scheduler_leases). Additive only: one small table, one row per scheduler role.

Revision ID: 0154_scheduler_lease
Revises: 0153_kiwi_jobs
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0154_scheduler_lease'
down_revision: str | None = '0153_kiwi_jobs'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "scheduler_leases",
        sa.Column("name", sa.String(32), primary_key=True),
        sa.Column("holder", sa.String(128), nullable=False),
        sa.Column("acquired_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("renewed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("scheduler_leases")
