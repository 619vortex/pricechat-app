"""Intelligence Radar R4: the Claim & Outcome Tracker (2026-12-01, app/radar/claims.py). Additive only: one new table, rd_claims.

Revision ID: 0132_radar_claims
Revises: 0131_intel_radar
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0132_radar_claims'
down_revision: str | None = '0131_intel_radar'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "rd_claims",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(length=120), nullable=False, unique=True),
        sa.Column("kind", sa.String(length=12), nullable=False),
        sa.Column("speaker", sa.String(length=120), nullable=False),
        sa.Column("speaker_key", sa.String(length=80), nullable=False),
        sa.Column("claim", sa.String(length=300), nullable=False),
        sa.Column("subject", sa.JSON(), nullable=False),
        sa.Column("asset", sa.String(length=16), nullable=True),
        sa.Column("comparator", sa.String(length=10), nullable=False, server_default="happens"),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("unit", sa.String(length=12), nullable=False, server_default=""),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deadline_text", sa.String(length=60), nullable=False, server_default=""),
        sa.Column("made_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.JSON(), nullable=False),
        sa.Column("hedged", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("extracted_by", sa.String(length=8), nullable=False, server_default="rules"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="open"),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("baseline", sa.Float(), nullable=True),
        sa.Column("judge_job", sa.Integer(), nullable=True),
        sa.Column("finding_id", sa.Integer(), nullable=True),
        sa.Column("significant", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_rd_claims_status", "rd_claims", ["status", "deadline"])
    op.create_index("ix_rd_claims_speaker", "rd_claims", ["speaker_key", "made_at"])


def downgrade() -> None:
    op.drop_index("ix_rd_claims_speaker", table_name="rd_claims")
    op.drop_index("ix_rd_claims_status", table_name="rd_claims")
    op.drop_table("rd_claims")
