"""The AI editor in shadow (2026-11-29, app/terminal/editor.py): one row per story with the editor's decision, the verification floor's
verdict, when it would have been published, and what happened afterwards. Additive: one new table.

Revision ID: 0128_ai_editor
Revises: 0127_terminal_benchmark
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0128_ai_editor'
down_revision: str | None = '0127_terminal_benchmark'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ed_decisions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(length=120), nullable=False, unique=True),
        sa.Column("lane", sa.String(length=10), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sources", sa.JSON(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("decision", sa.String(length=8), nullable=True),
        sa.Column("urgency", sa.String(length=8), nullable=True),
        sa.Column("priority", sa.Integer(), nullable=True),
        sa.Column("beat", sa.String(length=12), nullable=True),
        sa.Column("why", sa.Text(), nullable=True),
        sa.Column("angle", sa.String(length=160), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("model", sa.String(length=60), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("floor", sa.String(length=8), nullable=True),
        sa.Column("floor_reason", sa.String(length=300), nullable=True),
        sa.Column("would_publish_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("facts", sa.JSON(), nullable=False),
        sa.Column("outcome", sa.JSON(), nullable=False),
        sa.Column("label", sa.Boolean(), nullable=True),
        sa.Column("correct", sa.Boolean(), nullable=True),
        sa.Column("label_final", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_ed_decisions_seen", "ed_decisions", ["first_seen"])
    op.create_index("ix_ed_decisions_status", "ed_decisions", ["status"])


def downgrade() -> None:
    op.drop_index("ix_ed_decisions_status", table_name="ed_decisions")
    op.drop_index("ix_ed_decisions_seen", table_name="ed_decisions")
    op.drop_table("ed_decisions")
