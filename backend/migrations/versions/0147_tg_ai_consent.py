"""Community AI consent (2026-12-03, app/community/ai_consent.py). Additive only: tg_ai_consents, tg_ai_consent_events.

Revision ID: 0147_tg_ai_consent
Revises: 0146_telegram_pulse
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0147_tg_ai_consent'
down_revision: str | None = '0146_telegram_pulse'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tg_ai_consents",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("user_name", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("version", sa.String(length=16), nullable=False),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("via", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("chat_id", "user_id"),
    )
    op.create_table(
        "tg_ai_consent_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("version", sa.String(length=16), nullable=False),
        sa.Column("wording", sa.Text(), nullable=False),
        sa.Column("via", sa.String(length=16), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_tg_ai_consent_events_chat_user", "tg_ai_consent_events", ["chat_id", "user_id"])


def downgrade() -> None:
    op.drop_index("ix_tg_ai_consent_events_chat_user", table_name="tg_ai_consent_events")
    op.drop_table("tg_ai_consent_events")
    op.drop_table("tg_ai_consents")
