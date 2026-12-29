"""Unified data-source and licensing layer: the data_sources registry (app/models/datasources.py). Additive only. Rows are seeded by the
application from the code registries on first use (app/datasources/registry.seed), so nothing here changes any licence decision: the
gate's decisions for every existing source come from the same code registries and CONFIRMED_DATA_SOURCES as before.

Revision ID: 0155_data_sources
Revises: 0154_scheduler_lease
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0155_data_sources'
down_revision: str | None = '0154_scheduler_lease'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "data_sources",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("builtin", sa.Boolean(), nullable=False),
        sa.Column("base_url", sa.String(500), nullable=False),
        sa.Column("terms_url", sa.String(500), nullable=False),
        sa.Column("auth_type", sa.String(16), nullable=False),
        sa.Column("auth_param", sa.String(64), nullable=False),
        sa.Column("auth_secret", sa.String(96), nullable=False),
        sa.Column("endpoints", sa.JSON(), nullable=False),
        sa.Column("schedule_seconds", sa.Integer(), nullable=False),
        sa.Column("rate_limit_per_min", sa.Integer(), nullable=False),
        sa.Column("terms", sa.String(24), nullable=False),
        sa.Column("licence_note", sa.Text(), nullable=False),
        sa.Column("attribution", sa.String(200), nullable=False),
        sa.Column("internal_use", sa.Boolean(), nullable=False),
        sa.Column("owner_confirmed", sa.Boolean(), nullable=False),
        sa.Column("confirmed_by", sa.String(64), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("health", sa.JSON(), nullable=False),
        sa.Column("meta", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("key", name="uq_data_sources_key"),
    )


def downgrade() -> None:
    op.drop_table("data_sources")
