"""The AI editor's intelligence and memory (2026-11-30, app/terminal/signals.py, app/terminal/edmemory.py). Additive only.

ed_signals: one primary signal the editor reads directly: an SEC filing, an exchange announcement or listing, a market move, an anomaly, a
            historical record, a cross-asset pattern. Never republished as such; the editor decides on the story it starts or confirms.
ed_lessons: the editor's lessons with their evidence, confidence and measured effect (shown to it, before/after error rates, retired when
            they don't help).
ed_decisions.vec: the story's embedding (the PC's nomic-embed-text, int8, base64) for semantic memory.

Revision ID: 0129_editor_intelligence
Revises: 0128_ai_editor
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0129_editor_intelligence'
down_revision: str | None = '0128_ai_editor'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ed_decisions", sa.Column("vec", sa.Text(), nullable=True))
    op.create_table(
        "ed_signals",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(length=160), nullable=False, unique=True),
        sa.Column("kind", sa.String(length=12), nullable=False),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("url", sa.String(length=500), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tier", sa.Integer(), nullable=False),
        sa.Column("facts", sa.JSON(), nullable=False),
        sa.Column("decision_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_ed_signals_at", "ed_signals", ["at"])
    op.create_table(
        "ed_lessons",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(length=120), nullable=False, unique=True),
        sa.Column("kind", sa.String(length=12), nullable=False),
        sa.Column("scope", sa.JSON(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("evidence_n", sa.Integer(), nullable=False),
        sa.Column("errors_n", sa.Integer(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("shown", sa.Integer(), nullable=False),
        sa.Column("stats", sa.JSON(), nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retire_reason", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("ed_lessons")
    op.drop_index("ix_ed_signals_at", table_name="ed_signals")
    op.drop_table("ed_signals")
    op.drop_column("ed_decisions", "vec")
